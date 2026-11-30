import httpx

from api.domains.agents.models import JiraContent
from api.infrastructure.integration_validators.atlassian_utils import (
    SCOPED_TOKEN_NOT_SELECTED_ERROR,
    get_atlassian_cloud_id,
)
from api.infrastructure.integration_validators.result import IntegrationValidationResult

_TIMEOUT = 10


def validate_jira(content: JiraContent) -> IntegrationValidationResult:
    base = content.site_url.rstrip("/")

    # Scoped API tokens are still Basic Auth — they just must be sent to the
    # api.atlassian.com gateway (keyed by cloud ID) instead of the site directly.
    if content.use_scoped_token:
        cloud_id, cloud_err = get_atlassian_cloud_id(base)
        if not cloud_id:
            return IntegrationValidationResult(valid=False, error=cloud_err or "Could not resolve Atlassian Cloud ID.")
        base = f"https://api.atlassian.com/ex/jira/{cloud_id}"

    endpoint = f"{base}/rest/api/3/myself"
    try:
        resp = httpx.get(endpoint, auth=(content.email, content.api_token), timeout=_TIMEOUT)
    except Exception as exc:
        return IntegrationValidationResult(valid=False, error=f"Could not reach Jira: {exc}")

    if resp.status_code == 401:
        if not content.use_scoped_token and _works_as_scoped_token(content):
            return IntegrationValidationResult(valid=False, error=SCOPED_TOKEN_NOT_SELECTED_ERROR)
        return IntegrationValidationResult(valid=False, error="Invalid email or API token")
    if resp.status_code == 403:
        return IntegrationValidationResult(valid=False, error="Account does not have Jira product access")
    if resp.status_code != 200:
        return IntegrationValidationResult(valid=False, error=f"Jira returned unexpected status {resp.status_code}")

    data = resp.json()
    if not data.get("active"):
        return IntegrationValidationResult(valid=False, error="Jira account is inactive")
    display_name = data.get("displayName", "")
    email = data.get("emailAddress", content.email or "")
    identity = f"{display_name} ({email})" if email else display_name
    return IntegrationValidationResult(valid=True, identity=identity)


def _works_as_scoped_token(content: JiraContent) -> bool:
    """Whether a token the site rejected is accepted by the scoped-token gateway.

    The site answers 401 to a valid scoped token, which reads as a wrong token when
    the real mistake is the authentication type.
    """
    cloud_id, _ = get_atlassian_cloud_id(content.site_url.rstrip("/"))
    if not cloud_id:
        return False
    endpoint = f"https://api.atlassian.com/ex/jira/{cloud_id}/rest/api/3/myself"
    try:
        resp = httpx.get(endpoint, auth=(content.email, content.api_token), timeout=_TIMEOUT)
    except Exception:
        return False
    return resp.status_code == 200
