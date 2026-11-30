import httpx

from api.domains.agents.models import ConfluenceContent, JiraContent

_TIMEOUT = 10
_cloud_id_cache: dict[str, str] = {}

SCOPED_TOKEN_NOT_SELECTED_ERROR = 'This is a scoped API token. Select "Scoped token" and save again.'


def get_atlassian_cloud_id(site_url: str) -> tuple[str | None, str | None]:
    """Resolve the Atlassian cloud ID for a given site URL.

    For Service Account tokens, accessible-resources returns 401. Instead, we
    fetch the cloudId from the unauthenticated _edge/tenant_info endpoint
    available on all Atlassian Cloud sites.
    """
    cache_key = site_url
    if cache_key in _cloud_id_cache:
        return _cloud_id_cache[cache_key], None

    try:
        base = site_url.rstrip("/")
        resp = httpx.get(f"{base}/_edge/tenant_info", timeout=_TIMEOUT)

        if resp.status_code != 200:
            return (
                None,
                f"Failed to fetch tenant info. Status {resp.status_code}: {resp.text[:200]}",
            )

        data = resp.json()
        cloud_id = data.get("cloudId")

        if not cloud_id:
            return None, "Site did not return a cloudId in tenant_info."

        _cloud_id_cache[cache_key] = cloud_id
        return cloud_id, None

    except Exception as exc:
        return None, f"Network error fetching cloud ID: {exc}"


def with_atlassian_cloud_id[ContentT](content: ContentT) -> tuple[ContentT, str | None]:
    """Return scoped Jira/Confluence content with its ``cloud_id`` filled in.

    Scoped API tokens only work through the api.atlassian.com gateway, which is keyed
    by cloud ID, so the runtime cannot use a scoped credential stored without one.
    Any other content, and content that already has a cloud ID, is returned unchanged.
    When the lookup fails the content is returned unchanged with the reason.
    """
    if not isinstance(content, (JiraContent, ConfluenceContent)):
        return content, None
    if not content.use_scoped_token or content.cloud_id:
        return content, None
    cloud_id, error = get_atlassian_cloud_id(content.site_url)
    if not cloud_id:
        return content, error or "Could not resolve Atlassian Cloud ID."
    return content.model_copy(update={"cloud_id": cloud_id}), None
