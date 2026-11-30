"""
TDD: failing tests for api/infrastructure/integration_validators/*.
Run these first — they should all fail until the implementation exists.
"""

from unittest.mock import patch

import httpx
import pytest

from api.domains.agents.models import (
    ApolloContent,
    BitbucketContent,
    ConfluenceContent,
    GithubContent,
    GmailAppPasswordContent,
    GmailContent,
    GoogleWorkspaceContent,
    JiraContent,
    MerkysContent,
    PipedriveContent,
    SecretProvider,
)
from api.domains.integrations.plugins.providers import GmailPlugin
from api.infrastructure.google.gmail_imap import MailSignInFailed, MailUnavailable
from api.infrastructure.integration_validators import PROVIDER_VALIDATORS
from api.infrastructure.integration_validators.apollo import validate_apollo
from api.infrastructure.integration_validators.atlassian_utils import get_atlassian_cloud_id
from api.infrastructure.integration_validators.bitbucket import validate_bitbucket
from api.infrastructure.integration_validators.confluence import validate_confluence
from api.infrastructure.integration_validators.github import validate_github
from api.infrastructure.integration_validators.gmail import validate_gmail
from api.infrastructure.integration_validators.gmail_app_password import validate_gmail_app_password
from api.infrastructure.integration_validators.google_workspace import validate_google_workspace
from api.infrastructure.integration_validators.jira import validate_jira
from api.infrastructure.integration_validators.merkys import validate_merkys
from api.infrastructure.integration_validators.pipedrive import validate_pipedrive
from api.infrastructure.integration_validators.result import IntegrationValidationResult

# ── fixtures ──────────────────────────────────────────────────────────────────

_REQUEST = httpx.Request("GET", "https://example.com")


def _resp(body: dict | list, *, status: int = 200, headers: dict | None = None) -> httpx.Response:
    return httpx.Response(status, json=body, headers=headers or {}, request=_REQUEST)


def _connect_error() -> httpx.ConnectError:
    return httpx.ConnectError("connection refused", request=_REQUEST)


_GH = GithubContent(token="ghp_test", owner="acme", repos=["backend"], org="acme-org")
_JIRA = JiraContent(site_url="https://acme.atlassian.net", email="alice@acme.com", api_token="jira-tok")
_JIRA_SCOPED = JiraContent(
    site_url="https://acme.atlassian.net",
    email="svc-account@acme.com",
    api_token="scoped-tok",
    use_scoped_token=True,
)
_CONFLUENCE = ConfluenceContent(site_url="https://acme.atlassian.net", email="alice@acme.com", api_token="conf-tok")
_CONFLUENCE_SCOPED = ConfluenceContent(
    site_url="https://acme.atlassian.net",
    email="svc-account@acme.com",
    api_token="scoped-tok",
    use_scoped_token=True,
)
_BB = BitbucketContent(workspace="acme", repos=["backend"], email="alice@acme.com", api_token="bb-tok")
_PD = PipedriveContent(api_token="pd-tok")
_PD_WITH_DOMAIN = PipedriveContent(api_token="pd-tok", domain="aai-labs")
_APOLLO = ApolloContent(api_token="apollo-key")
_MERKYS = MerkysContent(base_url="https://merkys.example.com", api_key="cb_key")

# ── IntegrationValidationResult ───────────────────────────────────────────────


def test_result_valid_defaults():
    r = IntegrationValidationResult(valid=True)
    assert r.valid is True
    assert r.identity is None
    assert r.missing_scopes == []
    assert r.error is None


def test_result_invalid_with_error():
    r = IntegrationValidationResult(valid=False, error="bad token")
    assert r.valid is False
    assert r.error == "bad token"


def test_result_warning_has_missing_scopes():
    r = IntegrationValidationResult(valid=True, missing_scopes=["read:org"])
    assert r.missing_scopes == ["read:org"]


# ── GitHub ────────────────────────────────────────────────────────────────────

_GH_MOD = "api.infrastructure.integration_validators.github.httpx.get"


def test_github_classic_pat_all_scopes_present():
    user_resp = _resp({"login": "alice"}, headers={"X-OAuth-Scopes": "repo, read:user, read:org"})
    with patch(_GH_MOD, return_value=user_resp):
        result = validate_github(_GH)

    assert result.valid is True
    assert result.identity == "alice"
    assert result.missing_scopes == []
    assert result.error is None


def test_github_classic_pat_missing_repo_scope():
    user_resp = _resp({"login": "alice"}, headers={"X-OAuth-Scopes": "read:user, read:org"})
    with patch(_GH_MOD, return_value=user_resp):
        result = validate_github(_GH)

    assert result.valid is True
    assert any("repo" in s.lower() for s in result.missing_scopes)


def test_github_classic_pat_missing_read_user_scope():
    user_resp = _resp({"login": "alice"}, headers={"X-OAuth-Scopes": "repo, read:org"})
    with patch(_GH_MOD, return_value=user_resp):
        result = validate_github(_GH)

    assert result.valid is True
    assert any("read:user" in s for s in result.missing_scopes)


def test_github_classic_pat_missing_read_org_scope():
    user_resp = _resp({"login": "alice"}, headers={"X-OAuth-Scopes": "repo, read:user"})
    with patch(_GH_MOD, return_value=user_resp):
        result = validate_github(_GH)

    assert result.valid is True
    assert any("read:org" in s for s in result.missing_scopes)


def test_github_classic_pat_broad_user_scope_covers_read_user():
    """'user' scope is a superset of read:user — should not warn."""
    user_resp = _resp({"login": "alice"}, headers={"X-OAuth-Scopes": "repo, user, read:org"})
    with patch(_GH_MOD, return_value=user_resp):
        result = validate_github(_GH)

    assert result.valid is True
    assert not any("read:user" in s for s in result.missing_scopes)


def test_github_fine_grained_pat_repo_accessible():
    """Fine-grained PATs have no X-OAuth-Scopes header; test the repo and pulls endpoints."""
    user_resp = _resp({"login": "alice"})  # no X-OAuth-Scopes header
    repo_resp = _resp({"full_name": "acme/backend"})
    pulls_resp = _resp([])

    with patch(_GH_MOD, side_effect=[user_resp, repo_resp, pulls_resp]):
        result = validate_github(_GH)

    assert result.valid is True
    assert result.missing_scopes == []


def test_github_fine_grained_pat_repo_access_denied():
    user_resp = _resp({"login": "alice"})
    repo_resp = _resp(
        {"message": "forbidden"},
        status=403,
        headers={"X-Accepted-GitHub-Permissions": "contents=read"},
    )
    pulls_resp = _resp([])

    with patch(_GH_MOD, side_effect=[user_resp, repo_resp, pulls_resp]):
        result = validate_github(_GH)

    assert result.valid is True
    assert len(result.missing_scopes) > 0
    assert any("contents=read" in s for s in result.missing_scopes)


def test_github_fine_grained_pat_pr_access_denied():
    user_resp = _resp({"login": "alice"})
    repo_resp = _resp({"full_name": "acme/backend"})
    pulls_resp = _resp({"message": "forbidden"}, status=403)

    with patch(_GH_MOD, side_effect=[user_resp, repo_resp, pulls_resp]):
        result = validate_github(_GH)

    assert result.valid is True
    assert any("Pull requests" in s for s in result.missing_scopes)


def test_github_invalid_token_401():
    with patch(_GH_MOD, return_value=_resp({}, status=401)):
        result = validate_github(_GH)

    assert result.valid is False
    assert result.error is not None
    assert "invalid" in result.error.lower() or "expired" in result.error.lower()


def test_github_unexpected_status_returns_error():
    with patch(_GH_MOD, return_value=_resp({}, status=500)):
        result = validate_github(_GH)

    assert result.valid is False
    assert "500" in (result.error or "")


def test_github_network_error_returns_error():
    with patch(_GH_MOD, side_effect=_connect_error()):
        result = validate_github(_GH)

    assert result.valid is False
    assert result.error is not None
    assert "github" in result.error.lower()


def test_github_fine_grained_empty_repos_skips_repo_probe():
    """Fine-grained PAT with an owner but no repos configured — skip the repo probe."""
    no_repos = GithubContent(token="ghp_fine", owner="acme", repos=[], org="acme")
    user_resp = _resp({"login": "alice"})  # no X-OAuth-Scopes

    with patch(_GH_MOD, side_effect=[user_resp]) as mock_get:
        result = validate_github(no_repos)

    assert result.valid is True
    assert result.missing_scopes == []
    assert mock_get.call_count == 1  # only /user, no /repos probe


def test_github_fine_grained_multiple_repos_aggregates_missing_scopes():
    """Two configured repos: one denied (403), one missing (404) — both surface, valid stays True."""
    multi_repo = GithubContent(token="ghp_fine", owner="acme", repos=["backend", "frontend"], org="acme")
    user_resp = _resp({"login": "alice"})
    repo1_resp = _resp(
        {"message": "forbidden"},
        status=403,
        headers={"X-Accepted-GitHub-Permissions": "contents=read"},
    )
    pulls1_resp = _resp([])
    repo2_resp = _resp({"message": "not found"}, status=404)
    pulls2_resp = _resp([])

    with patch(
        _GH_MOD,
        side_effect=[user_resp, repo1_resp, pulls1_resp, repo2_resp, pulls2_resp],
    ):
        result = validate_github(multi_repo)

    assert result.valid is True
    assert any("backend" in s for s in result.missing_scopes)
    assert any("frontend" in s for s in result.missing_scopes)


# ── Jira ──────────────────────────────────────────────────────────────────────

_JIRA_MOD = "api.infrastructure.integration_validators.jira.httpx.get"


def test_jira_valid_credentials_returns_identity():
    body = {
        "displayName": "Alice",
        "emailAddress": "alice@acme.com",
        "active": True,
        "accountType": "atlassian",
    }
    with patch(_JIRA_MOD, return_value=_resp(body)):
        result = validate_jira(_JIRA)

    assert result.valid is True
    assert "Alice" in (result.identity or "")
    assert "alice@acme.com" in (result.identity or "")
    assert result.error is None


def test_jira_invalid_credentials_401():
    with patch(_JIRA_MOD, return_value=_resp({}, status=401)):
        result = validate_jira(_JIRA)

    assert result.valid is False
    assert result.error is not None
    assert "invalid" in result.error.lower() or "token" in result.error.lower()


def test_jira_no_product_access_403():
    with patch(_JIRA_MOD, return_value=_resp({}, status=403)):
        result = validate_jira(_JIRA)

    assert result.valid is False
    assert result.error is not None
    assert "access" in result.error.lower() or "jira" in result.error.lower()


def test_jira_inactive_account_returns_error():
    body = {"displayName": "Alice", "emailAddress": "alice@acme.com", "active": False}
    with patch(_JIRA_MOD, return_value=_resp(body)):
        result = validate_jira(_JIRA)

    assert result.valid is False
    assert result.error is not None
    assert "inactive" in result.error.lower()


def test_jira_unexpected_status_returns_error():
    with patch(_JIRA_MOD, return_value=_resp({"internal": "page"}, status=502)):
        result = validate_jira(_JIRA)

    assert result.valid is False
    assert result.error == "Jira returned an unexpected response. Try again later."


def test_jira_network_error_returns_error():
    with patch(_JIRA_MOD, side_effect=_connect_error()):
        result = validate_jira(_JIRA)

    assert result.valid is False
    assert result.error == "Could not reach Jira. Check the site URL and try again."


_JIRA_CLOUD_ID_MOD = "api.infrastructure.integration_validators.jira.get_atlassian_cloud_id"


def test_jira_scoped_token_valid_returns_identity():
    """Scoped token: cloud_id resolved, Basic Auth call via gateway succeeds — valid."""
    body = {
        "displayName": "Service Bot",
        "emailAddress": "svc-account@acme.com",
        "active": True,
    }
    with (
        patch(_JIRA_CLOUD_ID_MOD, return_value=("cloud-abc", None)),
        patch(_JIRA_MOD, return_value=_resp(body)),
    ):
        result = validate_jira(_JIRA_SCOPED)

    assert result.valid is True
    assert "Service Bot" in (result.identity or "")
    assert "svc-account@acme.com" in (result.identity or "")
    assert result.error is None


def test_jira_scoped_token_cloud_id_fetch_fails_hard_fails():
    """Scoped token: cloud_id resolution fails — validation must hard fail immediately."""
    with patch(_JIRA_CLOUD_ID_MOD, return_value=(None, "Network error fetching cloud ID")):
        result = validate_jira(_JIRA_SCOPED)

    assert result.valid is False
    assert result.error is not None


def test_jira_scoped_token_401_returns_error():
    """Scoped token: cloud_id OK but gateway call returns 401 — invalid token."""
    with (
        patch(_JIRA_CLOUD_ID_MOD, return_value=("cloud-abc", None)),
        patch(_JIRA_MOD, return_value=_resp({}, status=401)),
    ):
        result = validate_jira(_JIRA_SCOPED)

    assert result.valid is False
    assert "invalid" in (result.error or "").lower() or "token" in (result.error or "").lower()


def _site_rejects_gateway_answers(gateway_response: httpx.Response):
    """An Atlassian site that 401s the token while the scoped-token gateway answers."""

    def get(url, **_):
        if str(url).startswith("https://api.atlassian.com/"):
            return gateway_response
        if str(url).endswith("/_edge/tenant_info"):
            return _resp({"cloudId": "cloud-abc"})
        return _resp({}, status=401)

    return get


def test_jira_scoped_token_saved_as_non_scoped_says_to_select_scoped():
    """Non-scoped check 401s but the gateway accepts the token — it is a scoped token."""
    gateway = _resp({"displayName": "Service Bot", "active": True})
    with patch(_JIRA_MOD, side_effect=_site_rejects_gateway_answers(gateway)) as get:
        result = validate_jira(_JIRA)

    assert result.valid is False
    assert result.error == 'This is a scoped API token. Select "Scoped token" and save again.'
    assert [call.args[0] for call in get.call_args_list] == [
        "https://acme.atlassian.net/rest/api/3/myself",
        "https://acme.atlassian.net/_edge/tenant_info",
        "https://api.atlassian.com/ex/jira/cloud-abc/rest/api/3/myself",
    ]


def test_jira_non_scoped_401_and_gateway_401_keeps_invalid_token_error():
    with patch(_JIRA_MOD, side_effect=_site_rejects_gateway_answers(_resp({}, status=401))):
        result = validate_jira(_JIRA)

    assert result.valid is False
    assert result.error == "Invalid email or API token"


def test_jira_non_scoped_401_without_cloud_id_keeps_invalid_token_error():
    with patch(_JIRA_MOD, return_value=_resp({}, status=401)):
        result = validate_jira(_JIRA)

    assert result.valid is False
    assert result.error == "Invalid email or API token"


# ── Atlassian cloud ID lookup ─────────────────────────────────────────────────

_SITE = "https://acme.atlassian.net"
_LOOKUP_FAILED = "Could not resolve the Atlassian Cloud ID for this site. Check the site URL and try again."


def test_cloud_id_is_resolved_once_per_site_whatever_the_trailing_slash():
    with patch(_JIRA_MOD, return_value=_resp({"cloudId": "cloud-abc"})) as get:
        first = get_atlassian_cloud_id(_SITE)
        second = get_atlassian_cloud_id(f"{_SITE}/")

    assert first == ("cloud-abc", None)
    assert second == ("cloud-abc", None)
    assert [call.args[0] for call in get.call_args_list] == [f"{_SITE}/_edge/tenant_info"]


@pytest.mark.parametrize(
    "site_url",
    [
        "http://acme.atlassian.net",
        "ftp://acme.atlassian.net",
        "acme.atlassian.net",
        "https://user:pw@acme.atlassian.net",
        "https://user@acme.atlassian.net",
        "https://internal.example.com",
        "https://169.254.169.254",
        "https://acme.atlassian.net:8443",
    ],
)
def test_cloud_id_is_not_looked_up_for_a_site_that_is_not_an_atlassian_cloud_site(site_url):
    with patch(_JIRA_MOD, return_value=_resp({"cloudId": "cloud-abc"})) as get:
        result = get_atlassian_cloud_id(site_url)

    assert result == (None, "Enter your Atlassian Cloud site, like https://your-domain.atlassian.net.")
    assert get.called is False


@pytest.mark.parametrize(
    "answer",
    [
        _resp({"secret": "internal page"}, status=500),
        _resp({}),
        _resp({"cloudId": "../../admin"}),
        _resp({"cloudId": 42}),
        _connect_error(),
    ],
)
def test_failed_cloud_id_lookup_returns_a_fixed_message(answer):
    """What the host answered is never passed on: the site URL is typed by a user."""
    with patch(_JIRA_MOD, side_effect=[answer]):
        result = get_atlassian_cloud_id(_SITE)

    assert result == (None, _LOOKUP_FAILED)


def test_failed_cloud_id_lookup_is_not_repeated_until_it_expires():
    clock = [1000.0]
    with (
        patch(_JIRA_MOD, side_effect=[_resp({}, status=503), _resp({"cloudId": "cloud-abc"})]) as get,
        patch("api.infrastructure.integration_validators.atlassian_utils.time.monotonic", lambda: clock[0]),
    ):
        failed = get_atlassian_cloud_id(_SITE)
        clock[0] += 59
        still_failed = get_atlassian_cloud_id(_SITE)
        lookups_inside_window = get.call_count
        clock[0] += 2
        recovered = get_atlassian_cloud_id(_SITE)

    assert failed == (None, _LOOKUP_FAILED)
    assert still_failed == (None, _LOOKUP_FAILED)
    assert lookups_inside_window == 1
    assert recovered == ("cloud-abc", None)


# ── Confluence ────────────────────────────────────────────────────────────────

_CONF_MOD = "api.infrastructure.integration_validators.confluence.httpx.get"


def test_confluence_valid_credentials_returns_identity():
    body = {"type": "known", "displayName": "Alice", "email": "alice@acme.com"}
    with patch(_CONF_MOD, return_value=_resp(body)):
        result = validate_confluence(_CONFLUENCE)

    assert result.valid is True
    assert "Alice" in (result.identity or "")
    assert "alice@acme.com" in (result.identity or "")
    assert result.error is None


def test_confluence_anonymous_type_means_auth_rejected():
    body = {"type": "anonymous"}
    with patch(_CONF_MOD, return_value=_resp(body)):
        result = validate_confluence(_CONFLUENCE)

    assert result.valid is False
    assert result.error is not None
    assert "auth" in result.error.lower() or "anonymous" in result.error.lower()


def test_confluence_invalid_credentials_401():
    with patch(_CONF_MOD, return_value=_resp({}, status=401)):
        result = validate_confluence(_CONFLUENCE)

    assert result.valid is False
    assert result.error is not None


def test_confluence_no_product_access_403():
    with patch(_CONF_MOD, return_value=_resp({}, status=403)):
        result = validate_confluence(_CONFLUENCE)

    assert result.valid is False
    assert result.error is not None
    assert "confluence" in result.error.lower() or "access" in result.error.lower()


def test_confluence_unexpected_status_returns_error():
    with patch(_CONF_MOD, return_value=_resp({"internal": "page"}, status=503)):
        result = validate_confluence(_CONFLUENCE)

    assert result.valid is False
    assert result.error == "Confluence returned an unexpected response. Try again later."


def test_confluence_network_error_returns_error():
    with patch(_CONF_MOD, side_effect=_connect_error()):
        result = validate_confluence(_CONFLUENCE)

    assert result.valid is False
    assert result.error == "Could not reach Confluence. Check the site URL and try again."


_CONF_CLOUD_ID_MOD = "api.infrastructure.integration_validators.confluence.get_atlassian_cloud_id"


def test_confluence_scoped_token_valid_returns_identity():
    """Scoped token: cloud_id resolved, Basic Auth call to the v2 gateway succeeds — valid with space count."""
    spaces = {"results": [{"key": "TEAM"}, {"key": "DOCS"}, {"key": "ENG"}]}
    with (
        patch(_CONF_CLOUD_ID_MOD, return_value=("cloud-abc", None)),
        patch(_CONF_MOD, return_value=_resp(spaces)),
    ):
        result = validate_confluence(_CONFLUENCE_SCOPED)

    assert result.valid is True
    assert "acme.atlassian.net" in (result.identity or "")
    assert "3" in (result.identity or "")
    assert result.error is None


def test_confluence_scoped_token_cloud_id_fetch_fails_hard_fails():
    """Scoped token: cloud_id resolution fails — validation must hard fail immediately."""
    with patch(_CONF_CLOUD_ID_MOD, return_value=(None, "Network error fetching cloud ID")):
        result = validate_confluence(_CONFLUENCE_SCOPED)

    assert result.valid is False
    assert result.error is not None


def test_confluence_scoped_token_401_returns_error():
    """Scoped token: cloud_id OK but gateway call returns 401 — invalid token."""
    with (
        patch(_CONF_CLOUD_ID_MOD, return_value=("cloud-abc", None)),
        patch(_CONF_MOD, return_value=_resp({}, status=401)),
    ):
        result = validate_confluence(_CONFLUENCE_SCOPED)

    assert result.valid is False
    assert "invalid" in (result.error or "").lower() or "token" in (result.error or "").lower()


def test_confluence_scoped_token_saved_as_non_scoped_says_to_select_scoped():
    """Non-scoped check 401s but the gateway accepts the token — it is a scoped token."""
    with patch(_CONF_MOD, side_effect=_site_rejects_gateway_answers(_resp({"results": []}))) as get:
        result = validate_confluence(_CONFLUENCE)

    assert result.valid is False
    assert result.error == 'This is a scoped API token. Select "Scoped token" and save again.'
    assert [call.args[0] for call in get.call_args_list] == [
        "https://acme.atlassian.net/wiki/rest/api/user/current",
        "https://acme.atlassian.net/_edge/tenant_info",
        "https://api.atlassian.com/ex/confluence/cloud-abc/wiki/api/v2/spaces",
    ]


def test_confluence_non_scoped_401_and_gateway_401_keeps_invalid_token_error():
    with patch(_CONF_MOD, side_effect=_site_rejects_gateway_answers(_resp({}, status=401))):
        result = validate_confluence(_CONFLUENCE)

    assert result.valid is False
    assert result.error == "Invalid email or API token"


# ── Bitbucket ─────────────────────────────────────────────────────────────────

_BB_MOD = "api.infrastructure.integration_validators.bitbucket.httpx.get"

_BB_USER_BODY = {
    "type": "user",
    "display_name": "Alice",
    "nickname": "alice",
    "account_id": "abc123",
    "uuid": "{uuid}",
}


def test_bitbucket_valid_bearer_token_returns_identity():
    user_resp = _resp(_BB_USER_BODY)
    repo_resp = _resp({"values": []})  # workspace repos accessible

    with patch(_BB_MOD, side_effect=[user_resp, repo_resp]):
        result = validate_bitbucket(_BB)

    assert result.valid is True
    assert "Alice" in (result.identity or "")
    assert result.missing_scopes == []
    assert result.error is None


def test_bitbucket_falls_back_to_basic_auth_when_bearer_fails():
    """If Bearer auth returns 401, retry with Basic auth (email:api_token)."""
    bearer_fail = _resp({}, status=401)
    basic_ok = _resp(_BB_USER_BODY)
    repo_resp = _resp({"values": []})

    with patch(_BB_MOD, side_effect=[bearer_fail, basic_ok, repo_resp]) as mock_get:
        result = validate_bitbucket(_BB)

    assert result.valid is True
    # Second call must use Basic auth — verify the call was made differently
    calls = mock_get.call_args_list
    assert len(calls) >= 2


def test_bitbucket_missing_repo_read_scope_warns():
    """Workspace repo list returns 403 → missing_scopes includes repository read."""
    user_resp = _resp(_BB_USER_BODY)
    repo_403 = _resp({"type": "error"}, status=403)

    with patch(_BB_MOD, side_effect=[user_resp, repo_403]):
        result = validate_bitbucket(_BB)

    assert result.valid is True
    assert len(result.missing_scopes) > 0
    assert any("repositor" in s.lower() for s in result.missing_scopes)


def test_bitbucket_invalid_token_both_auth_methods_fail():
    with patch(_BB_MOD, return_value=_resp({}, status=401)):
        result = validate_bitbucket(_BB)

    assert result.valid is False
    assert result.error is not None
    assert "invalid" in result.error.lower() or "token" in result.error.lower()


def test_bitbucket_403_on_user_with_repo_scopes_is_valid():
    """Token missing read:user but has repo scopes — treat as valid with no missing scopes."""
    body = {
        "type": "error",
        "error": {
            "message": "Your credentials lack one or more required privilege scopes.",
            "detail": {
                "required": ["read:user:bitbucket"],
                "granted": [
                    "read:repository:bitbucket",
                    "read:pullrequest:bitbucket",
                    "write:pullrequest:bitbucket",
                ],
            },
        },
    }
    with patch(_BB_MOD, return_value=_resp(body, status=403)):
        result = validate_bitbucket(_BB)

    assert result.valid is True
    assert result.missing_scopes == []


def test_bitbucket_403_on_user_missing_repo_scope():
    """Token missing read:user AND repo scopes — report missing repo scope."""
    body = {
        "type": "error",
        "error": {
            "message": "Your credentials lack one or more required privilege scopes.",
            "detail": {"required": ["read:user:bitbucket"], "granted": []},
        },
    }
    with patch(_BB_MOD, return_value=_resp(body, status=403)):
        result = validate_bitbucket(_BB)

    assert result.valid is True
    assert any("repositor" in s.lower() for s in result.missing_scopes)


def test_bitbucket_network_error_returns_error():
    with patch(_BB_MOD, side_effect=_connect_error()):
        result = validate_bitbucket(_BB)

    assert result.valid is False
    assert result.error is not None
    assert "bitbucket" in result.error.lower()


def test_bitbucket_identity_includes_nickname():
    user_resp = _resp({**_BB_USER_BODY, "nickname": "al"})
    repo_resp = _resp({"values": []})

    with patch(_BB_MOD, side_effect=[user_resp, repo_resp]):
        result = validate_bitbucket(_BB)

    assert result.valid is True
    assert "al" in (result.identity or "")


def test_bitbucket_no_workspace_skips_repo_check():
    """If workspace is empty, skip the repo read scope probe."""
    no_workspace = BitbucketContent(workspace="", repos=["be"], email="a@b.com", api_token="t")
    user_resp = _resp(_BB_USER_BODY)

    with patch(_BB_MOD, side_effect=[user_resp]) as mock_get:
        result = validate_bitbucket(no_workspace)

    assert result.valid is True
    assert result.missing_scopes == []
    assert mock_get.call_count == 1  # only /user, no /repositories probe


_BB_SCOPED_401 = {
    "type": "error",
    "error": {"message": "Token is invalid, expired, or not supported for this endpoint."},
}


_BASIC_401 = _resp({}, status=401)


def test_bitbucket_scoped_token_valid():
    """Workspace HTTP access token: Bearer fails, Basic fails, Bearer on /repositories works."""
    bearer_fail = _resp(_BB_SCOPED_401, status=401)
    repos_ok = _resp({"values": []})
    pr_ok = _resp({"values": []})

    with patch(_BB_MOD, side_effect=[bearer_fail, _BASIC_401, repos_ok, pr_ok]):
        result = validate_bitbucket(_BB)

    assert result.valid is True
    assert result.missing_scopes == []


def test_bitbucket_scoped_token_missing_repo_scope():
    """Scoped token with no read scope: workspace listing AND specific repo both denied."""
    bearer_fail = _resp(_BB_SCOPED_401, status=401)
    workspace_403 = _resp({"type": "error"}, status=403)
    repo_403 = _resp({"type": "error"}, status=403)

    with patch(_BB_MOD, side_effect=[bearer_fail, _BASIC_401, workspace_403, repo_403]):
        result = validate_bitbucket(_BB)

    assert result.valid is False
    assert result.error is not None
    assert "repositor" in result.error.lower()


def test_bitbucket_scoped_token_missing_pr_scope():
    """Workspace access token: repos OK but pull requests scope missing."""
    bearer_fail = _resp(_BB_SCOPED_401, status=401)
    repos_ok = _resp({"values": []})
    pr_403 = _resp({"type": "error"}, status=403)

    with patch(_BB_MOD, side_effect=[bearer_fail, _BASIC_401, repos_ok, pr_403]):
        result = validate_bitbucket(_BB)

    assert result.valid is True
    assert any("pull request" in s.lower() for s in result.missing_scopes)


def test_bitbucket_repo_scoped_token_valid():
    """Repository-scoped token: workspace listing returns 403, specific repo probe succeeds."""
    bearer_fail = _resp(_BB_SCOPED_401, status=401)
    workspace_403 = _resp({"type": "error"}, status=403)
    repo_ok = _resp({"full_name": "acme/backend"})
    pr_ok = _resp({"values": []})

    with patch(_BB_MOD, side_effect=[bearer_fail, _BASIC_401, workspace_403, repo_ok, pr_ok]):
        result = validate_bitbucket(_BB)

    assert result.valid is True
    assert result.missing_scopes == []


def test_bitbucket_scoped_token_no_workspace_returns_error():
    """Scoped token with no workspace configured cannot be validated."""
    no_workspace = BitbucketContent(workspace="", repos=["be"], email="a@b.com", api_token="t")
    bearer_fail = _resp(_BB_SCOPED_401, status=401)

    with patch(_BB_MOD, side_effect=[bearer_fail]):
        result = validate_bitbucket(no_workspace)

    assert result.valid is False
    assert result.error is not None


def test_bitbucket_scoped_token_no_repos_skips_repo_probe():
    """Scoped token, workspace listing denied, zero repos configured — nothing left to
    fall back to, so treat as missing the read scope rather than probing anything."""
    no_repos = BitbucketContent(workspace="acme", repos=[], email="a@b.com", api_token="t")
    bearer_fail = _resp(_BB_SCOPED_401, status=401)
    workspace_403 = _resp({"type": "error"}, status=403)

    with patch(_BB_MOD, side_effect=[bearer_fail, _BASIC_401, workspace_403]):
        result = validate_bitbucket(no_repos)

    assert result.valid is False
    assert result.error is not None


def test_bitbucket_scoped_token_multiple_repos_partial_failure_still_valid():
    """One of two configured repos succeeds — token is valid; the failing repo shows
    up as a missing scope instead of failing validation outright."""
    multi_repo = BitbucketContent(workspace="acme", repos=["backend", "frontend"], email="a@b.com", api_token="t")
    bearer_fail = _resp(_BB_SCOPED_401, status=401)
    workspace_403 = _resp({"type": "error"}, status=403)
    repo1_ok = _resp({"full_name": "acme/backend"})
    repo2_403 = _resp({"type": "error"}, status=403)
    pr1_ok = _resp({"values": []})

    with patch(
        _BB_MOD,
        side_effect=[
            bearer_fail,
            _BASIC_401,
            workspace_403,
            repo1_ok,
            repo2_403,
            pr1_ok,
        ],
    ):
        result = validate_bitbucket(multi_repo)

    assert result.valid is True
    assert any("frontend" in s for s in result.missing_scopes)


def test_bitbucket_scoped_token_all_repos_fail_returns_invalid():
    """All configured repos fail the probe — no proof of access at all, so invalid."""
    multi_repo = BitbucketContent(workspace="acme", repos=["backend", "frontend"], email="a@b.com", api_token="t")
    bearer_fail = _resp(_BB_SCOPED_401, status=401)
    workspace_403 = _resp({"type": "error"}, status=403)
    repo1_403 = _resp({"type": "error"}, status=403)
    repo2_403 = _resp({"type": "error"}, status=403)

    with patch(
        _BB_MOD,
        side_effect=[bearer_fail, _BASIC_401, workspace_403, repo1_403, repo2_403],
    ):
        result = validate_bitbucket(multi_repo)

    assert result.valid is False
    assert result.error is not None


def test_github_fine_grained_no_owner_skips_repo_probe():
    """Fine-grained PAT with no owner/repo configured — skip the repo probe."""
    no_repo = GithubContent(token="ghp_fine", owner="", repos=[], org="")
    user_resp = _resp({"login": "alice"})  # no X-OAuth-Scopes

    with patch(_GH_MOD, side_effect=[user_resp]) as mock_get:
        result = validate_github(no_repo)

    assert result.valid is True
    assert result.missing_scopes == []
    assert mock_get.call_count == 1  # only /user, no /repos probe


def test_confluence_identity_falls_back_to_content_email_when_absent():
    """Confluence may omit 'email' from the response body; fall back to the stored email."""
    body = {"type": "known", "displayName": "Alice"}  # no email field
    with patch(_CONF_MOD, return_value=_resp(body)):
        result = validate_confluence(_CONFLUENCE)

    assert result.valid is True
    assert _CONFLUENCE.email in (result.identity or "")


# ── Pipedrive ─────────────────────────────────────────────────────────────────

_PD_MOD = "api.infrastructure.integration_validators.pipedrive.httpx.get"


def test_pipedrive_valid_token_returns_identity():
    with patch(_PD_MOD, return_value=_resp({"success": True, "data": {"email": "alice@acme.com"}})) as mock_get:
        result = validate_pipedrive(_PD)

    assert result.valid is True
    assert result.identity == "alice@acme.com"
    mock_get.assert_called_once_with(
        "https://api.pipedrive.com/v1/users/me",
        headers={"x-api-token": "pd-tok"},
        timeout=10,
    )


def test_pipedrive_with_domain_hits_tenant_hostname():
    with patch(_PD_MOD, return_value=_resp({"success": True, "data": {"email": "alice@acme.com"}})) as mock_get:
        result = validate_pipedrive(_PD_WITH_DOMAIN)

    assert result.valid is True
    mock_get.assert_called_once_with(
        "https://aai-labs.pipedrive.com/v1/users/me",
        headers={"x-api-token": "pd-tok"},
        timeout=10,
    )


def test_pipedrive_invalid_token_401():
    with patch(_PD_MOD, return_value=_resp({"success": False, "error": "invalid api_token"}, status=401)):
        result = validate_pipedrive(_PD)

    assert result.valid is False
    assert result.error is not None
    assert "invalid" in result.error.lower()


def test_pipedrive_unexpected_status_returns_error():
    with patch(_PD_MOD, return_value=_resp({}, status=500)):
        result = validate_pipedrive(_PD)

    assert result.valid is False
    assert "500" in (result.error or "")


def test_pipedrive_network_error_returns_error():
    with patch(_PD_MOD, side_effect=_connect_error()):
        result = validate_pipedrive(_PD)

    assert result.valid is False
    assert result.error is not None
    assert "pipedrive" in result.error.lower()


# ── Apollo ────────────────────────────────────────────────────────────────────

_APOLLO_MOD = "api.infrastructure.integration_validators.apollo.httpx.get"
_APOLLO_HEALTHY = {"healthy": True, "is_logged_in": True}


def test_apollo_valid_key_is_valid():
    with patch(_APOLLO_MOD, return_value=_resp(_APOLLO_HEALTHY)) as mock_get:
        result = validate_apollo(_APOLLO)

    assert result.valid is True
    assert result.missing_scopes == []
    assert result.error is None
    mock_get.assert_called_once()
    assert mock_get.call_args.args == ("https://api.apollo.io/v1/auth/health",)
    assert mock_get.call_args.kwargs["headers"] == {"x-api-key": "apollo-key"}


def test_apollo_health_not_logged_in_is_invalid():
    # Apollo answers its health check with 200 for any key and reports validity in the body.
    with patch(_APOLLO_MOD, return_value=_resp({"healthy": True, "is_logged_in": False})) as mock_get:
        result = validate_apollo(_APOLLO)

    assert result.valid is False
    assert "invalid" in (result.error or "").lower()
    mock_get.assert_called_once()


def test_apollo_health_401_is_invalid():
    unauthorized = httpx.Response(401, text="Invalid access credentials.", request=_REQUEST)
    with patch(_APOLLO_MOD, return_value=unauthorized):
        result = validate_apollo(_APOLLO)

    assert result.valid is False
    assert "invalid" in (result.error or "").lower()


def test_apollo_health_non_json_body_is_invalid():
    with patch(_APOLLO_MOD, return_value=httpx.Response(200, text="ok", request=_REQUEST)):
        result = validate_apollo(_APOLLO)

    assert result.valid is False


def test_apollo_unexpected_status_returns_error():
    with patch(_APOLLO_MOD, return_value=_resp({}, status=500)):
        result = validate_apollo(_APOLLO)

    assert result.valid is False
    assert "500" in (result.error or "")


def test_apollo_network_error_returns_error():
    with patch(_APOLLO_MOD, side_effect=_connect_error()):
        result = validate_apollo(_APOLLO)

    assert result.valid is False
    assert "apollo" in (result.error or "").lower()


# ── Gmail app password ────────────────────────────────────────────────────────

_GMAIL_APP_PASSWORD = GmailAppPasswordContent(email="someone@gmail.com", app_password="abcdefghijklmnop")
_GMAIL_SIGN_IN = "api.infrastructure.integration_validators.gmail_app_password.gmail_imap.check_sign_in"


def test_gmail_app_password_that_signs_in_is_valid():
    with patch(_GMAIL_SIGN_IN) as sign_in:
        result = validate_gmail_app_password(_GMAIL_APP_PASSWORD)

    assert result.valid is True
    assert result.identity == "someone@gmail.com"
    sign_in.assert_called_once_with("someone@gmail.com", "abcdefghijklmnop")


def test_gmail_app_password_gmail_rejects_is_invalid():
    with patch(_GMAIL_SIGN_IN, side_effect=MailSignInFailed()):
        result = validate_gmail_app_password(_GMAIL_APP_PASSWORD)

    assert result.valid is False
    assert "app password" in (result.error or "").lower()


def test_gmail_app_password_unreachable_gmail_returns_error():
    with patch(_GMAIL_SIGN_IN, side_effect=MailUnavailable("could not reach Gmail")):
        result = validate_gmail_app_password(_GMAIL_APP_PASSWORD)

    assert result.valid is False
    assert "gmail" in (result.error or "").lower()


def test_gmail_app_password_is_validated_on_save():
    assert PROVIDER_VALIDATORS[SecretProvider.GMAIL_APP_PASSWORD] is validate_gmail_app_password


# ── Google Workspace (gog) ────────────────────────────────────────────────────

_GWS_TOKEN_MOD = "api.infrastructure.integration_validators.google_grant.httpx.post"
_GWS_USERINFO_MOD = "api.infrastructure.integration_validators.google_grant.httpx.get"

_GWS_SCOPES = [
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/gmail.settings.basic",
    "https://www.googleapis.com/auth/gmail.settings.sharing",
    "https://www.googleapis.com/auth/calendar",
]
_GWS = GoogleWorkspaceContent(
    email="alice@example.com",
    services=["gmail", "calendar"],
    scopes=_GWS_SCOPES,
    refresh_token="rt-123",
    client_id="client-id",
    client_secret="client-secret",
)


def _gws_token_ok(scope: str | None = None) -> dict:
    return {
        "access_token": "at-123",
        "scope": " ".join(_GWS_SCOPES) if scope is None else scope,
        "token_type": "Bearer",
    }


def test_google_workspace_valid_refresh_token_returns_identity():
    with (
        patch(_GWS_TOKEN_MOD, return_value=_resp(_gws_token_ok())),
        patch(_GWS_USERINFO_MOD, return_value=_resp({"email": "alice@example.com"})),
    ):
        result = validate_google_workspace(_GWS)

    assert result.valid is True
    assert result.identity == "alice@example.com"
    assert result.missing_scopes == []
    assert result.error is None


def test_google_workspace_missing_client_credentials_returns_error():
    no_client = GoogleWorkspaceContent(
        email="alice@example.com",
        services=["gmail"],
        refresh_token="rt-123",
    )
    with patch(_GWS_TOKEN_MOD) as mock_post:
        result = validate_google_workspace(no_client)

    assert result.valid is False
    assert "configured" in (result.error or "").lower()
    mock_post.assert_not_called()


def test_google_workspace_invalid_grant_mentions_reconnect_and_testing_status():
    """Testing-status OAuth apps expire refresh tokens weekly — the likeliest cause."""
    with patch(_GWS_TOKEN_MOD, return_value=_resp({"error": "invalid_grant"}, status=400)):
        result = validate_google_workspace(_GWS)

    assert result.valid is False
    assert "reconnect" in (result.error or "").lower()
    assert "testing" in (result.error or "").lower()


def test_google_workspace_reports_scopes_revoked_after_consent():
    # The user trimmed the grant at myaccount.google.com; gog will fail on calendar.
    narrowed = _gws_token_ok(scope=" ".join(_GWS_SCOPES[:-1]))
    with (
        patch(_GWS_TOKEN_MOD, return_value=_resp(narrowed)),
        patch(_GWS_USERINFO_MOD, return_value=_resp({"email": "alice@example.com"})),
    ):
        result = validate_google_workspace(_GWS)

    assert result.valid is True  # warning, not a hard failure
    assert result.missing_scopes == ["https://www.googleapis.com/auth/calendar"]


def test_google_workspace_flags_identity_drift():
    # A refresh token that now resolves to a different account would silently act as
    # the wrong user, and gog's stored token is keyed by the recorded email.
    with (
        patch(_GWS_TOKEN_MOD, return_value=_resp(_gws_token_ok())),
        patch(_GWS_USERINFO_MOD, return_value=_resp({"email": "bob@example.com"})),
    ):
        result = validate_google_workspace(_GWS)

    assert result.valid is False
    assert result.identity == "bob@example.com"
    assert "bob@example.com" in (result.error or "")


def test_google_workspace_identity_comparison_ignores_case():
    with (
        patch(_GWS_TOKEN_MOD, return_value=_resp(_gws_token_ok())),
        patch(_GWS_USERINFO_MOD, return_value=_resp({"email": "Alice@Example.com"})),
    ):
        result = validate_google_workspace(_GWS)

    assert result.valid is True


def test_google_workspace_falls_back_to_stored_email_when_userinfo_fails():
    with (
        patch(_GWS_TOKEN_MOD, return_value=_resp(_gws_token_ok())),
        patch(_GWS_USERINFO_MOD, side_effect=_connect_error()),
    ):
        result = validate_google_workspace(_GWS)

    assert result.valid is True
    assert result.identity == "alice@example.com"


def test_google_workspace_network_error_returns_error():
    with patch(_GWS_TOKEN_MOD, side_effect=_connect_error()):
        result = validate_google_workspace(_GWS)

    assert result.valid is False
    assert "google" in (result.error or "").lower()


def test_google_workspace_unexpected_status_returns_error():
    with patch(_GWS_TOKEN_MOD, return_value=_resp({}, status=500)):
        result = validate_google_workspace(_GWS)

    assert result.valid is False
    assert "500" in (result.error or "")


# ── Merkys ────────────────────────────────────────────────────────────────────

_MERKYS_MOD = "api.infrastructure.integration_validators.merkys.httpx.get"
_MERKYS_LIST = {"status": "success", "items": [], "page_size": 1}


def test_merkys_valid_key_is_valid():
    with patch(_MERKYS_MOD, return_value=_resp(_MERKYS_LIST)) as mock_get:
        result = validate_merkys(_MERKYS)

    assert result.valid is True
    assert result.error is None
    mock_get.assert_called_once()
    assert mock_get.call_args.args == ("https://merkys.example.com/api/conversation/?limit=1",)
    assert mock_get.call_args.kwargs["headers"] == {"X-API-Key": "cb_key"}
    # A redirect would carry the key to whichever host the first one names.
    assert mock_get.call_args.kwargs["follow_redirects"] is False


def test_merkys_401_is_an_invalid_key():
    with patch(_MERKYS_MOD, return_value=_resp({"detail": "Invalid API key"}, status=401)):
        result = validate_merkys(_MERKYS)

    assert result.valid is False
    assert result.error == "Invalid API key"


def test_merkys_unexpected_status_returns_error():
    with patch(_MERKYS_MOD, return_value=_resp({}, status=503)):
        result = validate_merkys(_MERKYS)

    assert result.valid is False
    assert "503" in (result.error or "")


def test_merkys_a_200_that_is_not_a_merkys_list_is_invalid():
    # A wrong host behind a proxy can answer 200 with HTML or an unrelated JSON body.
    with patch(_MERKYS_MOD, return_value=httpx.Response(200, text="<html>hi</html>", request=_REQUEST)):
        assert validate_merkys(_MERKYS).valid is False
    with patch(_MERKYS_MOD, return_value=_resp({"ok": True})):
        assert validate_merkys(_MERKYS).valid is False


def test_merkys_network_error_does_not_tell_which_ports_answer():
    refused = httpx.ConnectError("[Errno 111] Connection refused", request=_REQUEST)
    handshake = httpx.ConnectError("[SSL: WRONG_VERSION_NUMBER] wrong version number", request=_REQUEST)

    with patch(_MERKYS_MOD, side_effect=refused):
        closed = validate_merkys(_MERKYS)
    with patch(_MERKYS_MOD, side_effect=handshake):
        open_port = validate_merkys(_MERKYS)

    assert closed.valid is False
    assert closed.error == open_port.error
    assert "Errno" not in (closed.error or "") and "SSL" not in (open_port.error or "")


# ── Gmail ─────────────────────────────────────────────────────────────────────

_GRANT_TOKEN_MOD = "api.infrastructure.integration_validators.google_grant.httpx.post"
_GRANT_USERINFO_MOD = "api.infrastructure.integration_validators.google_grant.httpx.get"
_GMAIL_READONLY = "https://www.googleapis.com/auth/gmail.readonly"
_GMAIL = GmailContent(
    email="alice@example.com",
    scopes=["openid", _GMAIL_READONLY],
    refresh_token="gmail-rt",
    client_id="client-id",
    client_secret="client-secret",
)


def _gmail_token_ok(scope: str = f"openid {_GMAIL_READONLY}") -> dict:
    return {"access_token": "at-gmail", "scope": scope, "token_type": "Bearer"}


def test_gmail_valid_refresh_token_returns_identity():
    with (
        patch(_GRANT_TOKEN_MOD, return_value=_resp(_gmail_token_ok())) as mock_post,
        patch(_GRANT_USERINFO_MOD, return_value=_resp({"email": "alice@example.com"})),
    ):
        result = validate_gmail(_GMAIL)

    assert result.valid is True
    assert result.identity == "alice@example.com"
    assert result.missing_scopes == []
    assert mock_post.call_args.kwargs["data"]["refresh_token"] == "gmail-rt"


def test_gmail_missing_client_credentials_returns_error():
    no_client = GmailContent(email="alice@example.com", scopes=[_GMAIL_READONLY], refresh_token="gmail-rt")
    with patch(_GRANT_TOKEN_MOD) as mock_post:
        result = validate_gmail(no_client)

    assert result.valid is False
    assert "configured" in (result.error or "").lower()
    mock_post.assert_not_called()


def test_gmail_invalid_grant_asks_to_reconnect():
    with patch(_GRANT_TOKEN_MOD, return_value=_resp({"error": "invalid_grant"}, status=400)):
        result = validate_gmail(_GMAIL)

    assert result.valid is False
    assert "reconnect" in (result.error or "").lower()


def test_gmail_reports_read_access_revoked_after_consent():
    with (
        patch(_GRANT_TOKEN_MOD, return_value=_resp(_gmail_token_ok(scope="openid"))),
        patch(_GRANT_USERINFO_MOD, return_value=_resp({"email": "alice@example.com"})),
    ):
        result = validate_gmail(_GMAIL)

    assert result.missing_scopes == [_GMAIL_READONLY]


def test_gmail_flags_a_different_account():
    with (
        patch(_GRANT_TOKEN_MOD, return_value=_resp(_gmail_token_ok())),
        patch(_GRANT_USERINFO_MOD, return_value=_resp({"email": "bob@example.com"})),
    ):
        result = validate_gmail(_GMAIL)

    assert result.valid is False
    assert "bob@example.com" in (result.error or "")


def test_gmail_plugin_validates_through_the_gmail_validator():
    with (
        patch(_GRANT_TOKEN_MOD, return_value=_resp(_gmail_token_ok())),
        patch(_GRANT_USERINFO_MOD, return_value=_resp({"email": "alice@example.com"})),
    ):
        result = GmailPlugin().validate_external(_GMAIL)

    assert result.valid is True
    assert result.identity == "alice@example.com"


def test_google_grant_without_an_access_token_is_invalid():
    with patch(_GRANT_TOKEN_MOD, return_value=_resp({"scope": _GMAIL_READONLY})):
        result = validate_gmail(_GMAIL)

    assert result.valid is False
    assert "access token" in (result.error or "")


def test_google_grant_falls_back_to_stored_email_when_identity_lookup_fails():
    with (
        patch(_GRANT_TOKEN_MOD, return_value=_resp(_gmail_token_ok())),
        patch(_GRANT_USERINFO_MOD, return_value=_resp({}, status=500)),
    ):
        result = validate_gmail(_GMAIL)

    assert result.valid is True
    assert result.identity == "alice@example.com"
