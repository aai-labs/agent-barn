"""Safe, structured diagnostics for Communication provider failures."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import httpx
from pydantic import ValidationError

from api.domains.communications.models import CommunicationErrorCategory, CommunicationErrorDetails

AGENT_INTERRUPTED = "AGENT_INTERRUPTED"
AGENT_DOWN = "AGENT_DOWN"
_SAFE_IDENTIFIER = re.compile(r"^[A-Za-z0-9_.:-]{1,100}$")
_SAFE_OPERATION = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
_SENSITIVE_PARTS = (
    "api_key",
    "apikey",
    "authorization",
    "bearer",
    "client_secret",
    "credential",
    "password",
    "private_key",
    "refresh_token",
    "secret",
    "token",
)
_REDACTED_ERROR_CODE = "REDACTED"
_REDACTED_ERROR_SUMMARY = "Provider error details were redacted"
_SAFE_ERROR_SUMMARIES = {
    "agent was not running when the message arrived": "Agent was not running when the message arrived",
    "communication connection is unavailable": "Communication Connection is unavailable",
    "communication connection was retired": "Communication Connection was retired",
    "native chat gateway work was retired without replay.": "Native chat gateway work was retired without replay.",
    _REDACTED_ERROR_SUMMARY.casefold(): _REDACTED_ERROR_SUMMARY,
}
_ERROR_CODES = {
    CommunicationErrorCategory.AUTHENTICATION: "AUTHENTICATION_FAILED",
    CommunicationErrorCategory.AUTHORIZATION: "AUTHORIZATION_FAILED",
    CommunicationErrorCategory.CONFIGURATION: "CONFIGURATION_ERROR",
    CommunicationErrorCategory.NETWORK: "NETWORK_ERROR",
    CommunicationErrorCategory.PROVIDER_REJECTED: "PROVIDER_REJECTED",
    CommunicationErrorCategory.PROVIDER_UNAVAILABLE: "PROVIDER_UNAVAILABLE",
    CommunicationErrorCategory.RATE_LIMITED: "RATE_LIMITED",
    CommunicationErrorCategory.TIMEOUT: "TIMEOUT",
    CommunicationErrorCategory.UNKNOWN: "PROVIDER_ERROR",
}
_SUMMARY_BY_CATEGORY = {
    CommunicationErrorCategory.AUTHENTICATION: "Provider rejected the connection credential",
    CommunicationErrorCategory.AUTHORIZATION: "Provider denied the requested operation",
    CommunicationErrorCategory.CONFIGURATION: "The connection configuration is invalid",
    CommunicationErrorCategory.NETWORK: "The connection to the provider could not be established",
    CommunicationErrorCategory.PROVIDER_REJECTED: "The provider rejected the request",
    CommunicationErrorCategory.PROVIDER_UNAVAILABLE: "The provider is temporarily unavailable",
    CommunicationErrorCategory.RATE_LIMITED: "The provider rate-limited the request",
    CommunicationErrorCategory.TIMEOUT: "The provider did not respond before the request timed out",
    CommunicationErrorCategory.UNKNOWN: "The provider reported an error",
}
_SUMMARY_BY_PROVIDER_CODE = {
    "4004": "Discord rejected the bot token; update this Connection with a valid bot token, then reconnect",
    "4013": "Discord rejected the gateway intent selection; review the configured Discord intents, then reconnect",
    "4014": (
        "Discord rejected a privileged gateway intent; enable Message Content Intent "
        "in the Discord Developer Portal, then reconnect"
    ),
}
# Codes the Agent's own pod reports when it knows exactly why a turn stopped, and the
# notice shown for each. They are read by the person chatting, so they are said
# plainly: no "(HTTP ...)" qualifiers, and nothing about how it is enforced.
_RUNTIME_CODES = {
    "SPEND_LIMIT_REACHED": (
        "A model spend limit has been reached, so this agent cannot reply right now. "
        "Contact your administrator to raise it or wait for the limit to renew."
    ),
    "CREDIT_EXHAUSTED": (
        "This organization has used all its credit, so this agent cannot reply right now. "
        "Ask the organization's owner to add more credit."
    ),
    "MODEL_KEY_REJECTED": (
        "The model service rejected this agent's access key, so it cannot reply right now. "
        "Ask your administrator to check the agent's model setup."
    ),
    "MODEL_ACCESS_DENIED": (
        "The model service denied this agent access to its model, so it cannot reply right now. "
        "Ask your administrator to check which models the agent may use."
    ),
    "MODEL_UNAVAILABLE": (
        "The model service is not responding, so this agent could not reply. Try again in a few minutes."
    ),
    "MODEL_CREDIT_EXHAUSTED": (
        "The model provider's account has run out of credit. Ask a Platform Administrator to add credit."
    ),
    "MODEL_NOT_FOUND": (
        "The model this agent uses isn't available, so it cannot reply right now. "
        "Ask your administrator to check the agent's model setup."
    ),
    "MODEL_BUSY": ("The model service is busy right now, so this agent could not reply. Try again in a few minutes."),
    AGENT_INTERRUPTED: (
        "The agent stopped while working on this. Check what it finished, then send your message again."
    ),
    AGENT_DOWN: "The agent isn't running, so it can't reply. Send your message again once it's back.",
    "EMPTY_REPLY": (
        "The agent finished without a reply. It may have done the work, so check before you send your message again."
    ),
}
_RUNTIME_CODE_CATEGORIES = {
    "MODEL_KEY_REJECTED": CommunicationErrorCategory.AUTHENTICATION,
    "MODEL_ACCESS_DENIED": CommunicationErrorCategory.AUTHORIZATION,
    "MODEL_UNAVAILABLE": CommunicationErrorCategory.PROVIDER_UNAVAILABLE,
    "MODEL_NOT_FOUND": CommunicationErrorCategory.CONFIGURATION,
    "MODEL_BUSY": CommunicationErrorCategory.RATE_LIMITED,
    AGENT_INTERRUPTED: CommunicationErrorCategory.PROVIDER_UNAVAILABLE,
    AGENT_DOWN: CommunicationErrorCategory.PROVIDER_UNAVAILABLE,
}
_RETRYABLE_RUNTIME_CODES = frozenset({"MODEL_UNAVAILABLE", "MODEL_BUSY", AGENT_INTERRUPTED})
_SUMMARY_BY_HTTP_STATUS = {
    402: "The provider reports exhausted credits or billing; add credits to the provider account, then retry",
}
_HTTP_PROVIDER_CODE_KEYS = ("error", "code", "error_code", "type")
_REQUEST_ID_HEADERS = ("x-request-id", "x-correlation-id", "request-id", "x-slack-req-id", "cf-ray")
_CODE_SUFFIX = re.compile(
    r"(?:error|failed|code|reason)\s*[:=]\s*([A-Za-z0-9][A-Za-z0-9_.:-]{0,99})\s*$",
    re.IGNORECASE,
)
# Runtime-reported failures arrive as a string, not an httpx exception, so the
# status the Agent's model provider returned is only recoverable from the text.
_HTTP_STATUS_IN_MESSAGE = re.compile(
    r"(?:\bhttp|error\s+code|status(?:\s+code)?)\s*[:=]?\s*([45]\d{2})\b",
    re.IGNORECASE,
)
_COMMON_EXCEPTION_NAMES = {
    "ConnectError",
    "HTTPStatusError",
    "KeyError",
    "RuntimeError",
    "TimeoutError",
    "TimeoutException",
    "ValueError",
}


@dataclass(frozen=True)
class NormalizedCommunicationError:
    """The only error representation allowed to cross into persistence."""

    code: str | None
    summary: str | None
    details: CommunicationErrorDetails | None


def normalize_communication_error(
    error: BaseException | None = None,
    *,
    error_code: str | None = None,
    error_message: str | None = None,
    operation: str | None = None,
) -> NormalizedCommunicationError:
    """Extract useful bounded diagnostics without retaining exception text.

    The exception and its message are inspected only in memory. Provider
    response bodies are used solely to extract a validated error identifier;
    free-form provider text never enters the returned object.
    """
    if error is None and error_code is None and error_message is None:
        return NormalizedCommunicationError(code=None, summary=None, details=None)

    if error_code is not None and _contains_sensitive(error_code):
        return NormalizedCommunicationError(
            code=_REDACTED_ERROR_CODE,
            summary=_REDACTED_ERROR_SUMMARY,
            details=None,
        )

    if error_code in _RUNTIME_CODES:
        # The pod already knows the reason; the runtime's free text (which may name
        # a billing account the person chatting cannot see) is never consulted.
        details = CommunicationErrorDetails(
            category=_RUNTIME_CODE_CATEGORIES.get(error_code, CommunicationErrorCategory.PROVIDER_REJECTED),
            operation=_safe_operation(operation),
            provider_code=error_code,
            retryable=error_code in _RETRYABLE_RUNTIME_CODES,
        )
        return NormalizedCommunicationError(
            code=error_code, summary=error_summary_from_details(details), details=details
        )

    raw_code = error_code or (type(error).__name__ if error is not None else None)
    raw_message = error_message if error_message is not None else (str(error) if error is not None else "")
    http_status, provider_code, retry_after_seconds, request_id = _http_metadata(error)
    if http_status is None:
        http_status = _http_status_from_message(raw_message)
    if provider_code is None:
        provider_code = _safe_identifier(_provider_code_from_message(raw_message))

    category = _classify_error(
        error,
        code=raw_code,
        message=raw_message,
        http_status=http_status,
        provider_code=provider_code,
    )
    details = CommunicationErrorDetails(
        category=category,
        operation=_safe_operation(operation),
        http_status=http_status,
        provider_code=provider_code,
        retryable=_is_retryable(category, http_status),
        retry_after_seconds=retry_after_seconds,
        request_id=request_id,
    )
    code = _error_code_for(raw_code, error=error, category=category)
    return NormalizedCommunicationError(
        code=code,
        summary=error_summary_from_details(details),
        details=details,
    )


def safe_error_code(value: str | None) -> str | None:
    if not value:
        return None
    if _contains_sensitive(value) or _SAFE_IDENTIFIER.fullmatch(value) is None:
        return _REDACTED_ERROR_CODE
    return value


def safe_error_details(value: CommunicationErrorDetails | Mapping[str, Any] | None) -> CommunicationErrorDetails | None:
    if value is None:
        return None
    try:
        return (
            value if isinstance(value, CommunicationErrorDetails) else CommunicationErrorDetails.model_validate(value)
        )
    except TypeError, ValueError, ValidationError:
        return None


def error_code_from_details(details: CommunicationErrorDetails | Mapping[str, Any] | None) -> str | None:
    safe_details = safe_error_details(details)
    return _ERROR_CODES[safe_details.category] if safe_details is not None else None


def error_summary_from_details(details: CommunicationErrorDetails | Mapping[str, Any]) -> str:
    safe_details = safe_error_details(details)
    if safe_details is None:
        return _REDACTED_ERROR_SUMMARY
    if safe_details.provider_code in _RUNTIME_CODES:
        return _RUNTIME_CODES[safe_details.provider_code]
    summary = _SUMMARY_BY_PROVIDER_CODE.get(
        safe_details.provider_code or "",
        _SUMMARY_BY_HTTP_STATUS.get(
            safe_details.http_status or 0,
            _SUMMARY_BY_CATEGORY[safe_details.category],
        ),
    )
    qualifiers: list[str] = []
    if safe_details.http_status is not None:
        qualifiers.append(f"HTTP {safe_details.http_status}")
    if safe_details.provider_code is not None:
        qualifiers.append(safe_details.provider_code)
    return f"{summary} ({', '.join(qualifiers)})" if qualifiers else summary


def safe_error_summary(
    value: str | None,
    *,
    details: CommunicationErrorDetails | Mapping[str, Any] | None = None,
) -> str | None:
    safe_details = safe_error_details(details)
    if safe_details is not None:
        return error_summary_from_details(safe_details)
    if not value:
        return None
    normalized = " ".join(value.split())
    return _SAFE_ERROR_SUMMARIES.get(normalized.casefold(), _REDACTED_ERROR_SUMMARY)


def _http_metadata(
    error: BaseException | None,
) -> tuple[int | None, str | None, int | None, str | None]:
    if not isinstance(error, httpx.HTTPStatusError):
        return None, None, None, None
    response = error.response
    provider_code = None
    try:
        body = response.json()
    except TypeError, ValueError:
        body = None
    if isinstance(body, dict):
        for key in _HTTP_PROVIDER_CODE_KEYS:
            candidate = body.get(key)
            if isinstance(candidate, (str, int)):
                provider_code = _safe_identifier(str(candidate))
                if provider_code is not None:
                    break
    retry_after = _bounded_integer(response.headers.get("retry-after"))
    request_id = next(
        (
            candidate
            for header in _REQUEST_ID_HEADERS
            if (candidate := _safe_request_id(response.headers.get(header))) is not None
        ),
        None,
    )
    return response.status_code, provider_code, retry_after, request_id


def _classify_error(
    error: BaseException | None,
    *,
    code: str | None,
    message: str,
    http_status: int | None,
    provider_code: str | None,
) -> CommunicationErrorCategory:
    if http_status == 401:
        return CommunicationErrorCategory.AUTHENTICATION
    if http_status == 403:
        return CommunicationErrorCategory.AUTHORIZATION
    if http_status == 408:
        return CommunicationErrorCategory.TIMEOUT
    if http_status == 429:
        return CommunicationErrorCategory.RATE_LIMITED
    if http_status is not None and http_status >= 500:
        return CommunicationErrorCategory.PROVIDER_UNAVAILABLE
    if http_status is not None and 400 <= http_status < 500:
        return CommunicationErrorCategory.PROVIDER_REJECTED

    normalized = f"{code or ''} {message} {provider_code or ''}".casefold()
    if provider_code in {"4013", "4014"}:
        return CommunicationErrorCategory.CONFIGURATION
    if provider_code == "4004":
        return CommunicationErrorCategory.AUTHENTICATION
    if isinstance(error, (httpx.TimeoutException, TimeoutError)) or _contains_any(
        normalized, "timeout", "timed out", "deadline exceeded"
    ):
        return CommunicationErrorCategory.TIMEOUT
    # The bare identifiers here are provider error codes (Slack's `missing_scope`,
    # `not_authed`, `ratelimited`, …) that carry no matching English text of their own.
    if isinstance(error, PermissionError) or _contains_any(
        normalized,
        "forbidden",
        "permission denied",
        "access denied",
        "not authorized",
        "missing_scope",
        "missing scope",
    ):
        return CommunicationErrorCategory.AUTHORIZATION
    if _contains_any(
        normalized,
        "invalid_auth",
        "unauthorized",
        "invalid credential",
        "credential rejected",
        "not_authed",
        "token_revoked",
        "token_expired",
        "account_inactive",
    ):
        return CommunicationErrorCategory.AUTHENTICATION
    if _contains_any(normalized, "rate_limit", "ratelimited", "rate limited", "too many requests", "throttl"):
        return CommunicationErrorCategory.RATE_LIMITED
    if isinstance(error, (httpx.TransportError, ConnectionError)) or _contains_any(
        normalized, "network", "connecterror", "connection refused", "dns", "socket", "transport"
    ):
        return CommunicationErrorCategory.NETWORK
    if isinstance(error, (KeyError, NotImplementedError)) or _contains_any(
        normalized, "configuration", "unsupported", "not supervised", "missing setting"
    ):
        return CommunicationErrorCategory.CONFIGURATION
    if _contains_any(normalized, "unavailable", "server error", "bad gateway", "service unavailable"):
        return CommunicationErrorCategory.PROVIDER_UNAVAILABLE
    return CommunicationErrorCategory.UNKNOWN


def _error_code_for(
    raw_code: str | None,
    *,
    error: BaseException | None,
    category: CommunicationErrorCategory,
) -> str:
    safe_code = safe_error_code(raw_code)
    if safe_code not in (None, _REDACTED_ERROR_CODE) and (error is None or raw_code != type(error).__name__):
        return safe_code
    return _ERROR_CODES[category]


def _is_retryable(category: CommunicationErrorCategory, http_status: int | None) -> bool:
    if http_status in {401, 403}:
        return False
    return category in {
        CommunicationErrorCategory.NETWORK,
        CommunicationErrorCategory.PROVIDER_UNAVAILABLE,
        CommunicationErrorCategory.RATE_LIMITED,
        CommunicationErrorCategory.TIMEOUT,
    }


def _provider_code_from_message(value: str) -> str | None:
    match = _CODE_SUFFIX.search(value)
    if match is None:
        return None
    return match.group(1)


def _http_status_from_message(value: str) -> int | None:
    # ponytail: 402 covers OpenRouter/Anthropic billing. OpenAI signals an
    # exhausted quota as 429 + `insufficient_quota`, which still reads as
    # "rate-limited" — key that off the provider code if it shows up.
    match = _HTTP_STATUS_IN_MESSAGE.search(value)
    return int(match.group(1)) if match is not None else None


def _safe_identifier(value: str | None) -> str | None:
    if value is None or _contains_sensitive(value) or _SAFE_IDENTIFIER.fullmatch(value) is None:
        return None
    return value


def _safe_request_id(value: str | None) -> str | None:
    if value is None or len(value) > 128 or _contains_sensitive(value):
        return None
    return value if re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", value) else None


def _safe_operation(value: str | None) -> str:
    return value if value is not None and _SAFE_OPERATION.fullmatch(value) is not None else "unknown"


def _bounded_integer(value: str | None) -> int | None:
    if value is None:
        return None
    try:
        parsed = int(value)
    except ValueError:
        return None
    return parsed if 0 <= parsed <= 86_400 else None


def _contains_sensitive(value: str) -> bool:
    normalized = value.casefold().replace("-", "_")
    return any(part in normalized for part in _SENSITIVE_PARTS)


def _contains_any(value: str, *needles: str) -> bool:
    return any(needle in value for needle in needles)
