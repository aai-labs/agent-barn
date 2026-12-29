import base64
import hashlib
import logging
from dataclasses import dataclass, field
from decimal import Decimal

import httpx
from injector import inject, singleton

from api.core.config import Config
from api.domains.llm_providers.models import ProviderType
from api.infrastructure.kubernetes.client import KubernetesClient

logger = logging.getLogger(__name__)


# A spend limit granted once, such as trial credit. LiteLLM has no name for it: a budget
# with no budget_duration simply never resets, so the window is sent as None.
ONE_OFF_BUDGET_WINDOW = "once"
PRICE_LIST_PATH = "/public/litellm_model_cost_map"
DECISIONS_ENDPOINT = "/v1/decisions"
BARE_PRICE_KEY_PROVIDERS = frozenset({ProviderType.OPENAI, ProviderType.ANTHROPIC})
PRICE_KEY_PREFIXES = {
    ProviderType.GEMINI: "gemini",
    ProviderType.XAI: "xai",
    ProviderType.DEEPSEEK: "deepseek",
    ProviderType.FIREWORKS: "fireworks_ai",
    ProviderType.NOVITA: "novita",
    ProviderType.AZURE: "azure",
}


def _budget_duration(window: str | None) -> str | None:
    return None if window == ONE_OFF_BUDGET_WINDOW else window


class LiteLLMError(Exception):
    pass


class LiteLLMKeyNotFound(LiteLLMError):
    """LiteLLM has no record of the key — not the same as a key with no team."""


def litellm_price_key(provider_type: ProviderType, model_id: str) -> str | None:
    if provider_type in BARE_PRICE_KEY_PROVIDERS:
        return model_id
    prefix = PRICE_KEY_PREFIXES.get(provider_type)
    return None if prefix is None else f"{prefix}/{model_id}"


@dataclass(frozen=True)
class LiteLLMModelPrice:
    key: str
    mode: str | None
    input_cost_per_token: Decimal
    output_cost_per_token: Decimal
    cache_read_input_token_cost: Decimal | None
    cache_creation_input_token_cost: Decimal | None
    supports_function_calling: bool = False
    supports_response_schema: bool = False
    supports_decisions: bool = False
    supports_vision: bool = False


def _price(value: object) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, int | Decimal):
        return None
    return Decimal(value)


def _non_negative_price(value: object) -> Decimal | None:
    price = _price(value)
    return price if price is not None and price >= 0 else None


def _route_id(route: object) -> str:
    model_info = route.get("model_info") if isinstance(route, dict) else None
    route_id = model_info.get("id") if isinstance(model_info, dict) else None
    return route_id if isinstance(route_id, str) else ""


def _model_price(key: str, entry: object) -> LiteLLMModelPrice | None:
    if not isinstance(entry, dict):
        return None
    input_price = _price(entry.get("input_cost_per_token"))
    output_price = _price(entry.get("output_cost_per_token"))
    if input_price is None or output_price is None or input_price <= 0 or output_price <= 0:
        return None
    mode = entry.get("mode")
    endpoints = entry.get("supported_endpoints")
    return LiteLLMModelPrice(
        key=key,
        mode=mode if isinstance(mode, str) else None,
        input_cost_per_token=input_price,
        output_cost_per_token=output_price,
        cache_read_input_token_cost=_non_negative_price(entry.get("cache_read_input_token_cost")),
        cache_creation_input_token_cost=_non_negative_price(entry.get("cache_creation_input_token_cost")),
        supports_function_calling=entry.get("supports_function_calling") is True,
        supports_response_schema=entry.get("supports_response_schema") is True,
        supports_decisions=isinstance(endpoints, list) and DECISIONS_ENDPOINT in endpoints,
        supports_vision=entry.get("supports_vision") is True,
    )


@inject
@dataclass
@singleton
class LiteLLMClient:
    k8s: KubernetesClient
    config: Config

    # init=False keeps it out of the constructor. Annotated without it, injector
    # treats it as a dependency and supplies "", which is not None — so the cache
    # hit on an empty key, the Kubernetes Secret was never read, and every call
    # went out as `Authorization: Bearer `, failing agent creation.
    _cached_master_key: str | None = field(default=None, init=False)

    def _master_key(self) -> str:
        """Resolved once per process. It used to be fetched from the Kubernetes API on
        every call, which a per-Agent sweep paid for on top of each proxy call. The
        client is a singleton, so a rotated Secret needs a restart — the same as every
        other value read at startup."""
        # Truthiness, not `is not None`: an empty string is never a usable key, so the
        # question is whether we have one, not whether the field was ever assigned.
        # Most values in this codebase are amounts, where falsy is meaningful and
        # `is not None` is right — a credential is the opposite case.
        if self._cached_master_key:
            return self._cached_master_key
        try:
            secret = self.k8s.get_secret(self.config.litellm_secret_name, self.config.k8s_namespace)
        except Exception as exc:
            # The Kubernetes client raises its own transport errors (urllib3, ssl,
            # kubernetes.client). Every caller here handles LiteLLMError and nothing
            # else, so letting those through turns a degraded proxy into a 500.
            raise LiteLLMError("Could not read the LiteLLM master key") from exc
        if not secret or not secret.data:
            raise LiteLLMError(f"Secret '{self.config.litellm_secret_name}' not found or empty")
        raw = secret.data.get("LITELLM_MASTER_KEY", "")
        if not raw:
            raise LiteLLMError("LITELLM_MASTER_KEY not found in litellm secret")
        self._cached_master_key = raw.decode() if isinstance(raw, bytes) else base64.b64decode(raw).decode()
        return self._cached_master_key

    def _headers(self, master_key: str) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {master_key}",
            "Content-Type": "application/json",
        }

    _TIMEOUT = 10

    def _team_info(self, org_id: str, headers: dict[str, str]) -> dict | None:
        """The Organization's team, or None when it does not exist yet."""
        url = f"{self.config.litellm_base_url}/team/info"
        response = httpx.get(url, params={"team_id": org_id}, headers=headers, timeout=self._TIMEOUT)
        if response.status_code == 404:
            return None
        response.raise_for_status()
        info = response.json()["team_info"]
        if info["team_id"] != org_id:
            raise ValueError("Unexpected team identity")
        return info

    def _create_team(self, org_id: str, headers: dict[str, str], policy: dict) -> dict:
        created = httpx.post(
            f"{self.config.litellm_base_url}/team/new",
            json={"team_id": org_id, "team_alias": f"agentbarn-{org_id}", **policy},
            headers=headers,
            timeout=self._TIMEOUT,
        )
        # A concurrent process may have created the team first. Verify by re-reading;
        # an arbitrary 400 response is not evidence of success.
        if created.status_code not in (400, 409):
            created.raise_for_status()
        info = self._team_info(org_id, headers)
        if info is None:
            raise ValueError("Team absent after creation")
        return info

    def ensure_team_exists(
        self, org_id: str, max_budget: float | None = None, budget_duration: str | None = None
    ) -> None:
        """Provision the Organization's team if it is missing, leaving an existing
        team's policy alone.

        An existing team is never written: this runs on the key-generation path, whose
        caller has no business re-asserting a spend policy over the stored one. A
        missing team is created with the policy passed in, so it is never uncapped
        between its creation and the next reconciliation.
        """
        policy = (
            {"max_budget": max_budget, "budget_duration": _budget_duration(budget_duration)}
            if max_budget is not None
            else {}
        )
        try:
            headers = self._headers(self._master_key())
            if self._team_info(org_id, headers) is None:
                self._create_team(org_id, headers, policy)
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            raise LiteLLMError("Failed to provision Organization LiteLLM team") from exc

    def apply_team_budget(self, org_id: str, max_budget: float | None, budget_duration: str | None) -> str | None:
        """Reconcile the team's spend policy, without disturbing spend or reset dates.

        Only changed fields are written: an update reschedules the renewal date, so
        re-sending an unchanged policy would silently move every Organization's window.

        Returns when the team's window renews (ISO-8601, or None if LiteLLM has not
        scheduled one), read from the team as it stands afterwards — the team is read
        here anyway, so callers get the date without waiting for the next refresh.
        """
        desired = {
            "max_budget": max_budget,
            "budget_duration": _budget_duration(budget_duration) if max_budget is not None else None,
        }
        try:
            headers = self._headers(self._master_key())
            current = self._team_info(org_id, headers)
            if current is None:
                return self._create_team(org_id, headers, desired).get("budget_reset_at")
            changed = {name: value for name, value in desired.items() if current.get(name) != value}
            if not changed:
                return current.get("budget_reset_at")
            response = httpx.post(
                f"{self.config.litellm_base_url}/team/update",
                json={"team_id": org_id, **changed},
                headers=headers,
                timeout=self._TIMEOUT,
            )
            response.raise_for_status()
            # Verified by re-reading, like team creation and key enrollment: some
            # versions accept an update and drop fields they do not recognise, and
            # a silently ignored clear would leave the cap enforced while the row
            # and the UI both report no limit.
            applied = self._team_info(org_id, headers) or {}
            unapplied = [name for name, value in changed.items() if applied.get(name) != value]
            if unapplied:
                raise ValueError(f"LiteLLM did not apply {', '.join(sorted(unapplied))}")
            return applied.get("budget_reset_at")
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            raise LiteLLMError("Failed to reconcile Organization LiteLLM team budget") from exc

    def get_team_budget_status(self, org_id: str) -> dict | None:
        """Spend accrued against the team's limit, or None when there is no team.

        This is the figure LiteLLM enforces on — deliberately not `cost_record`,
        which carries corrections LiteLLM has never seen.
        """
        try:
            info = self._team_info(org_id, self._headers(self._master_key()))
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            raise LiteLLMError("Failed to read Organization team spend") from exc
        if info is None:
            return None
        return {"spend": info.get("spend"), "renews_at": info.get("budget_reset_at")}

    def _key_info(self, key: str, failure: str, *, hashed: bool = False) -> dict:
        """The key's /key/info record.

        Every failure path here deliberately drops the exception chain: the key
        travels in /key/info's query string, so an httpx error would carry it into
        any traceback or log line built from the cause.
        """
        try:
            response = httpx.get(
                f"{self.config.litellm_base_url}/key/info",
                # The hash, not the key: LiteLLM resolves either, and a query string
                # reaches its access log, any intermediate proxy and log aggregation.
                params={"key": key if hashed else hashlib.sha256(key.encode()).hexdigest()},
                headers=self._headers(self._master_key()),
                timeout=self._TIMEOUT,
            )
            if response.status_code == 404:
                raise LiteLLMKeyNotFound("LiteLLM does not recognise this Agent key")
            response.raise_for_status()
            info = response.json()["info"]
            if not isinstance(info, dict):
                raise TypeError("Unexpected key info shape")
            # Newer LiteLLM releases (v1.108.6; v1.96.2 returned 404) answer for a deleted
            # key from their deleted-key table. The key no longer works, so it is absent.
            if info.get("deleted_at") or info.get("status") == "deleted":
                raise LiteLLMKeyNotFound("LiteLLM does not recognise this Agent key")
            return info
        except LiteLLMKeyNotFound:
            raise
        except httpx.HTTPError, ValueError, KeyError, TypeError:
            raise LiteLLMError(failure) from None

    def get_memory_key_info(self, key: str) -> dict:
        return self._key_info(key, "Failed to validate memory processing credential")

    def revoke_memory_key(self, key_hash: str) -> bool:
        # LiteLLM accepts hashes for deletion and blocking; no plaintext is needed.
        if self.delete_key(key_hash):
            return True
        try:
            self._key_info(key_hash, "Failed to inspect cleanup credential", hashed=True)
        except LiteLLMKeyNotFound:
            return True  # Already absent: repeated cleanup is successful.
        except LiteLLMError:
            pass
        self.block_key(key_hash)
        return False

    def get_key_team(self, key: str) -> str | None:
        """The team this key belongs to, or None when it belongs to none."""
        return self._key_info(key, "Failed to read Agent key team membership").get("team_id") or None

    def apply_key_budget(self, key: str, max_budget: float, budget_duration: str) -> None:
        """Reconcile an Agent key's own spend policy, alongside its team's.

        Same rules as apply_team_budget: only changed fields are written, because
        re-sending budget_duration reschedules the key's renewal date, and the write
        is verified by re-reading. The key shares its Organization's window, and
        LiteLLM snaps 1d/7d/30d windows to calendar boundaries, so the key renews at
        the same moment as the team.
        """
        failure = "Failed to reconcile Agent key budget"
        desired = {"max_budget": max_budget, "budget_duration": _budget_duration(budget_duration)}
        current = self._key_info(key, failure)
        changed = {name: value for name, value in desired.items() if current.get(name) != value}
        if not changed:
            return
        # Only a key that never had a limit carries spend no cap ever counted. A one-off
        # key (trial credit) has a limit and no window: its spend is the credit already
        # used, and LiteLLM can't zero its team's to match, so it is kept.
        never_capped = current.get("max_budget") is None and current.get("budget_duration") is None
        if desired["budget_duration"] is not None and never_capped and current.get("spend"):
            self._reset_key_spend(key, failure)
        try:
            response = httpx.post(
                f"{self.config.litellm_base_url}/key/update",
                json={"key": key, **changed},
                headers=self._headers(self._master_key()),
                timeout=self._TIMEOUT,
            )
            response.raise_for_status()
        except httpx.HTTPError, ValueError, KeyError, TypeError:
            # The request body carries the plaintext key; keep it out of any chain.
            raise LiteLLMError(failure) from None
        applied = self._key_info(key, failure)
        unapplied = [name for name, value in changed.items() if applied.get(name) != value]
        if unapplied:
            raise LiteLLMError(f"LiteLLM did not apply {', '.join(sorted(unapplied))}")

    def _key_models(self, key: str, failure: str) -> list[str]:
        models = self._key_info(key, failure).get("models")
        if not isinstance(models, list) or not all(isinstance(model, str) for model in models):
            raise LiteLLMError(failure)
        return sorted(models)

    def set_key_models(self, key: str, models: list[str]) -> bool:
        failure = "Failed to set the Agent key's models"
        if self._key_models(key, failure) == sorted(models):
            return False
        try:
            response = httpx.post(
                f"{self.config.litellm_base_url}/key/update",
                json={"key": key, "models": models},
                headers=self._headers(self._master_key()),
                timeout=self._TIMEOUT,
            )
            response.raise_for_status()
        except httpx.HTTPError, ValueError, KeyError, TypeError:
            raise LiteLLMError(failure) from None
        if self._key_models(key, failure) != sorted(models):
            raise LiteLLMError("LiteLLM did not apply the Agent key's models")
        return True

    def _reset_key_spend(self, key: str, failure: str) -> None:
        """Zero a key's spend before its first window.

        LiteLLM only zeroes spend when a window renews, so a key that never had one
        carries everything it has ever spent — and its first cap would be measured
        against that until the first renewal. Keys created before AF-337 have none.
        Done before the cap is written, and only then: a key with a window keeps its
        spend, which is that window's. Spend logs, and so cost records, are untouched.
        """
        try:
            response = httpx.post(
                # The hash, not the key, as for /key/info: the path reaches access logs.
                f"{self.config.litellm_base_url}/key/{hashlib.sha256(key.encode()).hexdigest()}/reset_spend",
                json={"reset_to": 0},
                headers=self._headers(self._master_key()),
                timeout=self._TIMEOUT,
            )
            response.raise_for_status()
        except httpx.HTTPError, ValueError, KeyError, TypeError:
            raise LiteLLMError(failure) from None

    def get_key_budget_status(self, key: str) -> dict:
        """Spend accrued against the key's own limit in its current window."""
        info = self._key_info(key, "Failed to read Agent key spend")
        return {"spend": info.get("spend"), "renews_at": info.get("budget_reset_at")}

    _UNREAD = object()

    def attach_key_to_team(self, key: str, org_id: str, current_team: str | None | object = _UNREAD) -> None:
        """Enroll an existing Agent key into its Organization's team.

        Preserves key identity, spend and blocked state. A key already in a
        different team is refused rather than moved: someone may have arranged that
        deliberately, and reassigning it silently would be worse than leaving the
        Organization partially covered.

        `current_team` lets a caller that has just read the membership hand it over
        rather than pay for the same lookup twice; omitted, it is read here.
        """
        if current_team is self._UNREAD:
            current_team = self.get_key_team(key)
        if current_team == org_id:
            return
        if current_team:
            raise LiteLLMError("Agent key already belongs to a different LiteLLM team")
        try:
            response = httpx.post(
                f"{self.config.litellm_base_url}/key/update",
                json={"key": key, "team_id": org_id},
                headers=self._headers(self._master_key()),
                timeout=self._TIMEOUT,
            )
            response.raise_for_status()
        except httpx.HTTPError, ValueError, KeyError, TypeError:
            raise LiteLLMError("Failed to attach Agent key to Organization team") from None
        # Verified by re-reading rather than trusting the response: some LiteLLM
        # versions accept an update and drop fields they do not recognise, which
        # would otherwise report an unenrolled key as covered.
        if self.get_key_team(key) != org_id:
            raise LiteLLMError("LiteLLM did not apply the team assignment")

    def generate_memory_key(self, org_id: str, models: list[str]) -> str:
        """A backend-only key sharing the runtime team's combined spend limit."""
        key = None
        try:
            response = httpx.post(
                f"{self.config.litellm_base_url}/key/generate",
                headers=self._headers(self._master_key()),
                json={
                    "key_alias": f"agentbarn-memory-{org_id}",
                    "team_id": org_id,
                    "models": models,
                    "metadata": {"organization_id": org_id, "agentbarn_memory": True},
                },
                timeout=self._TIMEOUT,
            )
            response.raise_for_status()
            key = response.json()["key"]
            if not isinstance(key, str) or not key:
                raise ValueError()
            if self.get_key_team(key) != org_id:
                raise LiteLLMError("Memory key is not enrolled in its Organization team")
            return key
        except httpx.HTTPError, KeyError, ValueError, TypeError, LiteLLMError:
            if key and not self.delete_key(key):
                self.block_key(key)
            raise LiteLLMError("Could not provision memory processing key") from None

    def generate_service_key(
        self, alias: str, max_budget: float, budget_duration: str, models: list[str], team_id: str | None = None
    ) -> str:
        try:
            response = httpx.post(
                f"{self.config.litellm_base_url}/key/generate",
                headers=self._headers(self._master_key()),
                json={
                    "key_alias": alias,
                    "max_budget": max_budget,
                    "budget_duration": _budget_duration(budget_duration),
                    "models": models,
                    **({"team_id": team_id} if team_id is not None else {}),
                },
                timeout=self._TIMEOUT,
            )
            response.raise_for_status()
            key = response.json()["key"]
            if not isinstance(key, str) or not key:
                raise ValueError()
            return key
        except httpx.HTTPError, KeyError, ValueError, TypeError:
            raise LiteLLMError("Could not create the service key") from None

    def generate_key(
        self,
        agent_id: str,
        agent_name: str,
        org_id: str,
        max_budget: float | None = None,
        budget_duration: str | None = None,
        team_budget: float | None = None,
        models: list[str] | None = None,
    ) -> str:
        """Returns a new plaintext LiteLLM key for the agent.

        `max_budget` is the Agent's own limit, so it binds from the first call rather
        than from the next reconciliation pass. `team_budget` is used only if the
        Organization's team has to be created here.
        """
        self.ensure_team_exists(org_id, team_budget, budget_duration)
        master_key = self._master_key()
        url = f"{self.config.litellm_base_url}/key/generate"
        policy = (
            {"max_budget": max_budget, "budget_duration": _budget_duration(budget_duration)}
            if max_budget is not None
            else {}
        )
        try:
            resp = httpx.post(
                url,
                json={
                    "key_alias": f"{agent_name}-{agent_id}",
                    "team_id": org_id,
                    "metadata": {
                        "agent_id": agent_id,
                        "organization_id": org_id,
                    },
                    **policy,
                    **({"models": models} if models is not None else {}),
                },
                headers=self._headers(master_key),
                timeout=10,
            )
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise LiteLLMError(f"LiteLLM key generation failed: {exc}") from exc
        key = resp.json().get("key")
        if not key:
            raise LiteLLMError(f"LiteLLM returned no key: {resp.text}")
        return key

    def _has_model_deployment(self, model_id: str, headers: dict[str, str]) -> bool:
        try:
            response = httpx.get(
                f"{self.config.litellm_base_url}/model/info",
                params={"litellm_model_id": model_id},
                headers=headers,
                timeout=self._TIMEOUT,
            )
            if response.status_code == 400:
                return False
            response.raise_for_status()
        except httpx.HTTPError:
            raise LiteLLMError("Failed to look up the model route") from None
        return True

    def upsert_model_deployment(
        self, model_name: str, litellm_params: dict, model_info: dict, *, exists: bool | None = None
    ) -> None:
        """Write the route, updating it when LiteLLM has it. A caller that has just listed the routes
        passes `exists`, which saves looking the route up."""
        headers = self._headers(self._master_key())
        if exists is None:
            exists = self._has_model_deployment(model_info["id"], headers)
        endpoint = "update" if exists else "new"
        try:
            response = httpx.post(
                f"{self.config.litellm_base_url}/model/{endpoint}",
                json={"model_name": model_name, "litellm_params": litellm_params, "model_info": model_info},
                headers=headers,
                timeout=self._TIMEOUT,
            )
            response.raise_for_status()
        except httpx.HTTPError:
            raise LiteLLMError("Failed to write the model route") from None

    def delete_model_deployment(self, model_id: str) -> bool:
        try:
            response = httpx.post(
                f"{self.config.litellm_base_url}/model/delete",
                json={"id": model_id},
                headers=self._headers(self._master_key()),
                timeout=self._TIMEOUT,
            )
            if response.status_code == 400:
                return False
            response.raise_for_status()
        except httpx.HTTPError:
            raise LiteLLMError("Failed to delete the model route") from None
        return True

    def list_model_deployments(self, id_prefix: str) -> list[dict]:
        try:
            response = httpx.get(
                f"{self.config.litellm_base_url}/model/info",
                headers=self._headers(self._master_key()),
                timeout=self._TIMEOUT,
            )
            response.raise_for_status()
            routes = response.json()["data"]
            if not isinstance(routes, list):
                raise TypeError("Unexpected route list shape")
        except httpx.HTTPError, ValueError, KeyError, TypeError:
            raise LiteLLMError("Failed to list the model routes") from None
        return [route for route in routes if _route_id(route).startswith(id_prefix)]

    def get_model_prices(self) -> dict[str, LiteLLMModelPrice]:
        try:
            response = httpx.get(
                f"{self.config.litellm_base_url}{PRICE_LIST_PATH}",
                params={"catalog_only": "true"},
                timeout=self._TIMEOUT,
            )
            response.raise_for_status()
            price_list = response.json(parse_float=Decimal)
            if not isinstance(price_list, dict):
                raise TypeError("Unexpected price list shape")
        except httpx.HTTPError, ValueError, TypeError:
            raise LiteLLMError("Failed to read LiteLLM's price list") from None
        prices = (_model_price(key, entry) for key, entry in price_list.items())
        return {price.key: price for price in prices if price is not None}

    def delete_key(self, key: str) -> bool:
        """Deletes a LiteLLM virtual key outright. Returns True only for a
        successful LiteLLM response; callers should treat False as failure and
        fall back to block_key so the key can no longer be used even if it
        can't be removed. Never logs the plaintext key.
        """
        try:
            master_key = self._master_key()
            resp = httpx.post(
                f"{self.config.litellm_base_url}/key/delete",
                json={"keys": [key]},
                headers=self._headers(master_key),
                timeout=10,
            )
            resp.raise_for_status()
        except Exception as exc:
            # Do not include the exception text: some HTTP/client exceptions can
            # carry request details, and the request contains the plaintext key.
            logger.warning("Failed to delete LiteLLM key: %s", type(exc).__name__)
            return False
        return True

    def block_key(self, key: str) -> None:
        try:
            master_key = self._master_key()
            resp = httpx.post(
                f"{self.config.litellm_base_url}/key/block",
                json={"key": key},
                headers=self._headers(master_key),
                timeout=10,
            )
            resp.raise_for_status()
        except Exception as exc:
            # Keep this best-effort path secret-safe even for client exceptions
            # that may include request details.
            logger.warning("Failed to block LiteLLM key: %s", type(exc).__name__)

    def get_key_info(self, key: str) -> dict:
        """Return the full key info dict from LiteLLM (spend, token totals, etc)."""
        master_key = self._master_key()
        try:
            resp = httpx.get(
                f"{self.config.litellm_base_url}/key/info",
                params={"key": key},
                headers=self._headers(master_key),
                timeout=10,
            )
            resp.raise_for_status()
            data = resp.json()
            # LiteLLM returns {"info": {"spend": 0.001234, "total_tokens": 123, ...}}
            info = data.get("info", {})
            return info
        except Exception as exc:
            raise LiteLLMError(f"Failed to fetch key info: {exc}") from exc

    def allow_memory_models(self, key_hash: str, models: list[str]) -> None:
        """Expand only the memory key's model allowlist; preserve budgets and spend.

        Keeping previous models permits in-flight calls and startup fallback.
        Empty existing restrictions already permit every configured proxy model.
        """
        try:
            info = self.get_key_info(key_hash)
            if info.get("team_id"):
                raise LiteLLMError("Memory processing requires a dedicated platform key")
            allowed = info.get("models", [])
            if not isinstance(allowed, list) or not all(isinstance(item, str) for item in allowed):
                raise LiteLLMError("Unexpected memory key model restrictions")
            allowed = [str(item) for item in allowed]
            if not allowed or set(models).issubset(allowed):
                return
            response = httpx.post(
                f"{self.config.litellm_base_url}/key/update",
                headers=self._headers(self._master_key()),
                json={"key": key_hash, "models": sorted(set(allowed + models))},
                timeout=10,
            )
            response.raise_for_status()
        except Exception:
            raise LiteLLMError("Could not enable the memory model") from None

    def get_key_spend(self, key: str) -> float:
        """Return the total spend (USD) accumulated by this virtual key."""
        return float(self.get_key_info(key).get("spend", 0.0))

    def get_key_spend_details(self, key: str) -> dict:
        """
        Return spend + token totals for a virtual key using /spend/keys.
        Returns a dict with keys: spend, total_input_tokens, total_output_tokens.
        Falls back to /key/info spend if /spend/keys doesn't return matching data.
        """
        import hashlib

        key_hash = hashlib.sha256(key.encode()).hexdigest()

        master_key = self._master_key()
        try:
            resp = httpx.get(
                f"{self.config.litellm_base_url}/spend/keys",
                params={"key": key},
                headers=self._headers(master_key),
                timeout=10,
            )
            resp.raise_for_status()
            data = resp.json()
            entries = data if isinstance(data, list) else [data]
            for entry in entries:
                # LiteLLM stores the SHA256 hash of the raw key in the 'token' field.
                if entry.get("token") == key_hash:
                    return {
                        "spend": float(entry.get("spend", 0.0)),
                        "total_input_tokens": int(entry.get("total_input_tokens", 0) or 0),
                        "total_output_tokens": int(entry.get("total_output_tokens", 0) or 0),
                    }
            logger.warning("LiteLLM /spend/keys: no entry matched key hash %s...", key_hash[:8])
        except Exception as exc:
            logger.warning("Failed to fetch /spend/keys for token counts: %s", exc)

        # Fallback: use /key/info for spend, tokens unavailable
        info = self.get_key_info(key)
        return {
            "spend": float(info.get("spend", 0.0)),
            "total_input_tokens": 0,
            "total_output_tokens": 0,
        }

    def get_spend_logs(self, key: str, start_date: str, end_date: str, limit: int = 10) -> list[dict]:
        """Return per-request spend log rows for the given key and date range."""
        master_key = self._master_key()
        try:
            resp = httpx.get(
                f"{self.config.litellm_base_url}/spend/logs",
                params={
                    "api_key": key,
                    "start_date": start_date,
                    "end_date": end_date,
                    "limit": limit,
                },
                headers=self._headers(master_key),
                timeout=30,
            )
            resp.raise_for_status()
            data = resp.json()
            logs = data if isinstance(data, list) else data.get("logs", [])
            return logs
        except Exception as exc:
            raise LiteLLMError(f"Failed to fetch spend logs: {exc}") from exc

    def get_spend_logs_v2(
        self,
        start_date: str,
        end_date: str,
        page: int = 1,
        page_size: int = 1000,
    ) -> dict:
        """Return one page of per-request spend logs.

        This is LiteLLM's paginated public spend API. `/spend/logs` is deprecated and
        aggregates rather than listing rows; `/spend/logs/ui` is internal and absent
        from the OpenAPI schema, so neither is safe to depend on in client-deployed
        installs. `/spend/logs/v2` is present in v1.83, v1.96, v1.101 and v1.108 alike.

        Dates must be `YYYY-MM-DD HH:MM:SS` — a bare date returns HTTP 400.

        Rows come back oldest-first. That is deliberate and load-bearing: the sync
        watermark is `max(occurred_at)` of what we have stored, so ascending order
        makes the watermark double as a resume cursor. Under LiteLLM's default
        `desc`, a run that stopped partway would land only the newest rows, push the
        watermark to ~now, and skip everything older for good.

        Returns the raw envelope: {data, total, page, page_size, total_pages,
        total_is_capped}.
        """
        master_key = self._master_key()
        try:
            resp = httpx.get(
                f"{self.config.litellm_base_url}/spend/logs/v2",
                params={
                    "start_date": start_date,
                    "end_date": end_date,
                    "page": page,
                    "page_size": page_size,
                    "sort_by": "startTime",
                    "sort_order": "asc",
                },
                headers=self._headers(master_key),
                timeout=60,
            )
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise LiteLLMError(f"Failed to fetch spend logs page {page}: {exc}") from exc
        payload = resp.json()
        if not isinstance(payload, dict):
            raise LiteLLMError(f"Unexpected /spend/logs/v2 response type: {type(payload).__name__}")
        return payload
