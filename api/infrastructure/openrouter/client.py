import enum
import hashlib
import logging
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass

import httpx
from injector import inject, singleton

from api.core.config import Config, get_config

logger = logging.getLogger(__name__)

DECISION_MODELS_PARAMS = {"output_modalities": "decisions"}

# Process-local TTL cache for the OpenRouter model catalogue. The catalogue is
# global to the account (not per-agent) and changes rarely, so we sweep it once
# per TTL and serve everyone from memory. Fragmented per pod; swap for a shared
# store (Redis) keyed the same way if needed.
_cache: dict[str, tuple[float, list[dict]]] = {}
_cache_lock = threading.Lock()
_key_locks: dict[str, threading.Lock] = {}
# How long a failed fetch is remembered, so the lookups that follow it (an Agent start makes
# several) don't each wait for OpenRouter to time out again.
_FAILURE_TTL_SECONDS = 60
_failures: dict[str, tuple[float, str]] = {}


class CreditsStatus(str, enum.Enum):
    OK = "ok"
    NO_LIMIT = "no_limit"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class OpenRouterCredits:
    """What the key reports about its credit limit.

    The three statuses are kept apart because they call for different answers:
    OK has numbers, NO_LIMIT means the key can spend without a ceiling, and
    UNAVAILABLE means the poll failed and we know nothing. The monitoring rules
    draw the same distinction — OpenRouterCreditsLow gates on a healthy probe so
    that an unknown can never read as low.
    """

    status: CreditsStatus
    limit: float | None = None
    remaining: float | None = None


# Remaining credit, cached separately from the catalogue: it changes constantly,
# whereas the catalogue barely moves, so they cannot share a TTL.
_credits_cache: tuple[float, str, OpenRouterCredits] | None = None
_credits_lock = threading.Lock()


class OpenRouterError(Exception):
    pass


def _optional_number(value: object) -> float | None:
    """A number, or None for a value that is not one. Bools are not numbers here."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _modalities(architecture: object, name: str) -> list[str]:
    """The modalities a catalogue entry lists under name, none when it doesn't say."""
    listed = architecture.get(name) if isinstance(architecture, dict) else None
    return [str(modality) for modality in listed] if isinstance(listed, list) else []


def _classify(data: object) -> OpenRouterCredits:
    """Turn a /key payload into one of the three states.

    An absent `limit_remaining` is not the same as an explicit null. Null is
    OpenRouter saying "this key has no limit"; absent means we did not get the
    answer, and treating the two alike would cache a healthy-looking state from a
    malformed response and silence the unavailable warning.
    """
    if not isinstance(data, Mapping):
        return OpenRouterCredits(status=CreditsStatus.UNAVAILABLE)

    payload = {str(key): value for key, value in data.items()}
    if "limit_remaining" not in payload:
        return OpenRouterCredits(status=CreditsStatus.UNAVAILABLE)

    raw_remaining = payload["limit_remaining"]
    if raw_remaining is None:
        return OpenRouterCredits(status=CreditsStatus.NO_LIMIT)

    remaining = _optional_number(raw_remaining)
    if remaining is None:
        return OpenRouterCredits(status=CreditsStatus.UNAVAILABLE)

    return OpenRouterCredits(
        status=CreditsStatus.OK,
        limit=_optional_number(payload.get("limit")),
        remaining=remaining,
    )


def clear_models_cache() -> None:
    """Drops the cached catalogue and credit reading. Intended for tests."""
    global _credits_cache
    with _cache_lock:
        _cache.clear()
        _failures.clear()
        _key_locks.clear()
    with _credits_lock:
        _credits_cache = None


def _key_lock(key: str) -> threading.Lock:
    with _cache_lock:
        lock = _key_locks.get(key)
        if lock is None:
            lock = threading.Lock()
            _key_locks[key] = lock
        return lock


def _cached(key: str, fetch: Callable[[], list[dict]]) -> list[dict]:
    """Returns the cached catalogue for key, refreshing via fetch on miss/expiry.
    Per-key locking ensures a miss triggers exactly one OpenRouter fetch.
    When a refresh fails, the last good catalogue is served, or the failure is raised if
    there is none, and OpenRouter isn't asked again for _FAILURE_TTL_SECONDS.
    """
    ttl = get_config().openrouter_models_cache_ttl_seconds
    now = time.monotonic()
    with _cache_lock:
        entry = _cache.get(key)
        if entry and now - entry[0] < ttl:
            return entry[1]
    with _key_lock(key):
        # Re-check: another thread may have refreshed while we waited.
        now = time.monotonic()
        with _cache_lock:
            entry = _cache.get(key)
            if entry and now - entry[0] < ttl:
                return entry[1]
            failure = _failures.get(key)
        if failure is None or now - failure[0] >= _FAILURE_TTL_SECONDS:
            try:
                data = fetch()
            except OpenRouterError as error:
                failure = (time.monotonic(), str(error))
                with _cache_lock:
                    _failures[key] = failure
                logger.warning("Could not refresh the OpenRouter catalogue: %s", error)
            else:
                with _cache_lock:
                    _cache[key] = (time.monotonic(), data)
                    _failures.pop(key, None)
                return data
        if entry:
            return entry[1]
        raise OpenRouterError(failure[1])


@inject
@dataclass
@singleton
class OpenRouterClient:
    config: Config

    def list_models(self) -> list[dict]:
        """Returns the OpenRouter catalogue as {id, name, context_length, pricing}."""
        return _cached(self.config.openrouter_base_url, self._fetch_models)

    def list_decision_models(self) -> list[dict]:
        """The models OpenRouter lists as answering decisions, as `list_models` returns them."""
        return _cached(
            f"{self.config.openrouter_base_url}/models?output_modalities=decisions",
            lambda: self._fetch_models(DECISION_MODELS_PARAMS),
        )

    def get_credits(self, api_key: str) -> OpenRouterCredits:
        """The key's credit limit and what is left of it.

        Reads GET /key rather than the account-wide /credits endpoint, which needs a
        management key that can also mint and delete keys — too much privilege for a
        read. Cached for the same TTL as the credits metric.
        """
        global _credits_cache
        ttl = self.config.openrouter_credits_cache_ttl_seconds
        fingerprint = hashlib.sha256(api_key.encode()).hexdigest()
        now = time.monotonic()
        with _credits_lock:
            if _credits_cache is not None and _credits_cache[1] == fingerprint and now - _credits_cache[0] < ttl:
                return _credits_cache[2]

        credits = OpenRouterCredits(status=CreditsStatus.UNAVAILABLE)
        if api_key:
            try:
                resp = httpx.get(
                    f"{self.config.openrouter_base_url.rstrip('/')}/key",
                    headers={"Authorization": f"Bearer {api_key}"},
                    timeout=10,
                )
                resp.raise_for_status()
                credits = _classify(resp.json()["data"])
            except Exception:
                # Never let a credit poll fail a cost page. The caller reports that
                # the balance is unavailable and the rest of the page still works.
                logger.warning("Failed to read OpenRouter credit balance", exc_info=True)

        with _credits_lock:
            _credits_cache = (time.monotonic(), fingerprint, credits)
        return credits

    def check_key(self, api_key: str) -> bool:
        """Whether OpenRouter accepts the key. Raises OpenRouterError when it cannot tell."""
        try:
            resp = httpx.get(
                f"{self.config.openrouter_base_url.rstrip('/')}/key",
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=10,
            )
        except httpx.HTTPError:
            raise OpenRouterError("OpenRouter could not be reached to check the key") from None
        if resp.status_code in (httpx.codes.UNAUTHORIZED, httpx.codes.FORBIDDEN):
            return False
        if resp.status_code != httpx.codes.OK:
            raise OpenRouterError(f"OpenRouter key check failed with {resp.status_code}")
        try:
            data = resp.json().get("data")
        except ValueError, AttributeError:
            data = None
        if not isinstance(data, dict):
            raise OpenRouterError("Unexpected OpenRouter key check response")
        return True

    def get_generation(self, generation_id: str, api_key: str) -> dict | None:
        """Return the true cost and token counts OpenRouter recorded for one call.

        Used to recover spend that LiteLLM dropped on streamed responses. Reading
        generation metadata does not consume credits — a 260-request benchmark moved
        the account total by $0.00000000.

        Returns None when OpenRouter has no such generation (HTTP 404). The caller
        decides what that means; the cost sync treats it as retryable and leaves the
        row alone, because writing a zero would claim "this call was free" when the
        truth is "we could not find out". Every other failure raises, for the same
        reason.
        """
        url = f"{self.config.openrouter_base_url}/generation"
        headers = {}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        try:
            resp = httpx.get(url, params={"id": generation_id}, headers=headers, timeout=30)
            if resp.status_code == httpx.codes.NOT_FOUND:
                return None
            resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise OpenRouterError(f"OpenRouter generation lookup failed with {exc.response.status_code}") from exc
        except httpx.HTTPError as exc:
            raise OpenRouterError(f"OpenRouter generation lookup failed: {exc}") from exc

        data = resp.json().get("data")
        if not isinstance(data, dict):
            raise OpenRouterError(f"Unexpected /generation response for {generation_id}")
        return data

    def _fetch_models(self, params: dict[str, str] | None = None) -> list[dict]:
        url = f"{self.config.openrouter_base_url}/models"
        try:
            resp = httpx.get(url, params=params, timeout=15)
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise OpenRouterError(f"Failed to fetch OpenRouter models: {exc}") from exc
        try:
            entries = resp.json().get("data")
        except ValueError, AttributeError:
            entries = None
        if not isinstance(entries, list):
            raise OpenRouterError("Unexpected OpenRouter models response")
        models: list[dict] = []
        for entry in entries:
            model_id = entry.get("id") if isinstance(entry, dict) else None
            if not model_id:
                continue
            models.append(
                {
                    "id": model_id,
                    "name": entry.get("name") or model_id,
                    "context_length": entry.get("context_length"),
                    "pricing": entry.get("pricing"),
                    **(
                        {"supported_parameters": entry["supported_parameters"]}
                        if "supported_parameters" in entry
                        else {}
                    ),
                    **(
                        {
                            "input_modalities": _modalities(entry["architecture"], "input_modalities"),
                            "output_modalities": _modalities(entry["architecture"], "output_modalities"),
                        }
                        if "architecture" in entry
                        else {}
                    ),
                }
            )
        return models
