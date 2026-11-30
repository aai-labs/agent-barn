import logging
import re
import time
from urllib.parse import urlsplit

import httpx

from api.domains.agents.models import ConfluenceContent, JiraContent

logger = logging.getLogger(__name__)

_TIMEOUT = 10
_FAILURE_TTL_SECONDS = 60
_cloud_id_cache: dict[str, str] = {}
# Sites whose lookup just failed, with when the failure stops being reused. Without it a
# credential that has no cloud ID would repeat a slow lookup on every gateway request.
_cloud_id_failures: dict[str, float] = {}

ATLASSIAN_CLOUD_ID = re.compile(r"^[A-Za-z0-9-]+$")

SCOPED_TOKEN_NOT_SELECTED_ERROR = 'This is a scoped API token. Select "Scoped token" and save again.'
SITE_URL_NOT_HTTPS_ERROR = "The Atlassian site URL must be an https:// address without a username or password."
CLOUD_ID_LOOKUP_FAILED_ERROR = (
    "Could not resolve the Atlassian Cloud ID for this site. Check the site URL and try again."
)


def clear_cloud_id_cache() -> None:
    """Forget every resolved cloud ID and every recent failure."""
    _cloud_id_cache.clear()
    _cloud_id_failures.clear()


def _is_https_origin(site_url: str) -> bool:
    try:
        parsed = urlsplit(site_url)
        return (
            parsed.scheme == "https" and bool(parsed.hostname) and parsed.username is None and parsed.password is None
        )
    except ValueError:
        return False


def get_atlassian_cloud_id(site_url: str) -> tuple[str | None, str | None]:
    """Resolve the Atlassian cloud ID for a given site URL.

    For Service Account tokens, accessible-resources returns 401. Instead, we
    fetch the cloudId from the unauthenticated _edge/tenant_info endpoint
    available on all Atlassian Cloud sites.

    The site URL is typed by a user, so the error returned is a fixed message: what
    the host answered is logged, never returned.
    """
    base = site_url.rstrip("/")
    if base in _cloud_id_cache:
        return _cloud_id_cache[base], None
    if not _is_https_origin(base):
        return None, SITE_URL_NOT_HTTPS_ERROR
    if _cloud_id_failures.get(base, 0) > time.monotonic():
        return None, CLOUD_ID_LOOKUP_FAILED_ERROR
    _cloud_id_failures.pop(base, None)

    cloud_id = _fetch_cloud_id(base)
    if cloud_id is None:
        _cloud_id_failures[base] = time.monotonic() + _FAILURE_TTL_SECONDS
        return None, CLOUD_ID_LOOKUP_FAILED_ERROR
    _cloud_id_cache[base] = cloud_id
    return cloud_id, None


def _fetch_cloud_id(base: str) -> str | None:
    try:
        resp = httpx.get(f"{base}/_edge/tenant_info", timeout=_TIMEOUT)
        if resp.status_code != 200:
            logger.warning("Atlassian tenant info for %s returned %s: %r", base, resp.status_code, resp.text[:200])
            return None
        cloud_id = resp.json().get("cloudId")
    except Exception as exc:
        logger.warning("Atlassian tenant info lookup for %s failed (%s)", base, type(exc).__name__)
        return None
    if not isinstance(cloud_id, str) or not ATLASSIAN_CLOUD_ID.fullmatch(cloud_id):
        logger.warning("Atlassian tenant info for %s returned no usable cloudId", base)
        return None
    return cloud_id


def works_as_scoped_token(content: JiraContent | ConfluenceContent, gateway_path: str) -> bool:
    """Whether a token the site rejected is accepted by the scoped-token gateway.

    The site answers 401 to a valid scoped token, which reads as a wrong token when
    the real mistake is the authentication type. ``gateway_path`` is the product and
    endpoint to ask, such as ``jira/{cloud_id}/rest/api/3/myself``.
    """
    cloud_id, _ = get_atlassian_cloud_id(content.site_url)
    if not cloud_id:
        return False
    endpoint = f"https://api.atlassian.com/ex/{gateway_path.format(cloud_id=cloud_id)}"
    try:
        resp = httpx.get(endpoint, auth=(content.email, content.api_token), timeout=_TIMEOUT)
    except Exception:
        return False
    return resp.status_code == 200


def with_atlassian_cloud_id[ContentT](content: ContentT, *, refresh: bool = False) -> tuple[ContentT, str | None]:
    """Return scoped Jira/Confluence content with its ``cloud_id`` filled in.

    Scoped API tokens only work through the api.atlassian.com gateway, which is keyed
    by cloud ID, so the runtime cannot use a scoped credential stored without one.
    Any other content, and content that already has a cloud ID, is returned unchanged.
    When the lookup fails the content is returned with a user-safe reason.

    ``refresh`` is for content a client just submitted: the cloud ID picks which tenant
    the gateway reaches, so it is always looked up and a submitted value is never kept.
    """
    if not isinstance(content, (JiraContent, ConfluenceContent)):
        return content, None
    if not content.use_scoped_token or (content.cloud_id and not refresh):
        return content, None
    cloud_id, error = get_atlassian_cloud_id(content.site_url)
    if not cloud_id:
        if refresh:
            content = content.model_copy(update={"cloud_id": ""})
        return content, error or CLOUD_ID_LOOKUP_FAILED_ERROR
    return content.model_copy(update={"cloud_id": cloud_id}), None
