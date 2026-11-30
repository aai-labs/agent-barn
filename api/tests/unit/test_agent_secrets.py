import json

import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError

from api.domains.agents.models import (
    PROVIDER_DISPLAY_NAMES,
    AgentCreate,
    ApolloContent,
    BitbucketContent,
    ConfluenceContent,
    FirecrawlContent,
    GithubContent,
    GmailAppPasswordContent,
    GmailContent,
    GoogleWorkspaceContent,
    JiraContent,
    MerkysContent,
    PipedriveContent,
    SecretProvider,
    SharePointContent,
    decrypt_content,
    encrypt_content,
    validate_content,
)
from api.infrastructure.crypto import encrypt_token

_KEY = Fernet.generate_key().decode()

_BASE_CREATE = {
    "name": "Agent",
    "template_key": "test-template",
}

_JIRA = {
    "site_url": "https://x.atlassian.net",
    "email": "a@b.com",
    "api_token": "secret-token",
}

_GITHUB_BASE = {"token": "ghp_x", "owner": "acme", "org": "acme"}

_BITBUCKET_BASE = {"workspace": "acme", "email": "a@b.com", "api_token": "secret-token"}


def test_validate_content_parses_known_provider():
    content = validate_content(SecretProvider.JIRA, _JIRA)
    assert isinstance(content, JiraContent)
    assert content.api_token == "secret-token"


def test_validate_content_rejects_missing_required_field():
    with pytest.raises(ValidationError):
        validate_content(SecretProvider.JIRA, {"site_url": "https://acme.atlassian.net", "email": "a@b"})


def test_validate_content_rejects_unknown_field():
    with pytest.raises(ValidationError):
        validate_content(SecretProvider.GITHUB, {"token": "t", "nope": "x"})


def test_encrypt_decrypt_round_trip():
    original = validate_content(SecretProvider.JIRA, _JIRA)
    blob = encrypt_content(original, _KEY)
    assert "secret-token" not in blob  # whole payload is ciphertext, not plaintext
    assert decrypt_content(SecretProvider.JIRA, blob, _KEY) == original


_SHAREPOINT = {
    "connection_id": "0199c2a4-7b1e-7c3d-9f00-1234567890ab",
    "tenant_id": "b6f28f4f-97fe-41e6-903a-ff6cc7633ae3",
    "client_id": "5ff671c1-57c7-44ef-a7b5-8fe4f81227f9",
    "email": "alice@contoso.com",
    "scopes": ["Sites.ReadWrite.All"],
    "refresh_token": "rt-from-sign-in",
    "sign_in_id": "0199c2a4-7b1e-7c3d-9f00-000000000001",
}


def test_sharepoint_content_round_trips():
    content = validate_content(SecretProvider.SHAREPOINT, _SHAREPOINT)
    assert isinstance(content, SharePointContent)
    assert content.connection_id == "0199c2a4-7b1e-7c3d-9f00-1234567890ab"
    assert content.client_id == "5ff671c1-57c7-44ef-a7b5-8fe4f81227f9"
    assert content.refresh_token == "rt-from-sign-in"
    assert content.read_only is False


def test_sharepoint_content_survives_encryption():
    # encrypt_content JSON-serialises model_dump(), so every field must be JSON-native.
    original = validate_content(SecretProvider.SHAREPOINT, _SHAREPOINT)
    blob = encrypt_content(original, _KEY)
    assert decrypt_content(SecretProvider.SHAREPOINT, blob, _KEY) == original


def test_sharepoint_content_never_holds_the_teams_app_secret():
    # The sign-in is a public client (PKCE); the Teams app's secret has no business here,
    # where it would reach the agent's pod and let it act as its bot.
    for field in ("client_secret", "app_password", "access_token"):
        with pytest.raises(ValidationError):
            validate_content(SecretProvider.SHAREPOINT, {**_SHAREPOINT, field: "x"})


@pytest.mark.parametrize("field", ["connection_id", "sign_in_id"])
def test_sharepoint_content_requires_valid_uuids(field):
    with pytest.raises(ValidationError):
        validate_content(SecretProvider.SHAREPOINT, {**_SHAREPOINT, field: "not-a-uuid"})


@pytest.mark.parametrize("field", ["connection_id", "tenant_id", "client_id", "email", "refresh_token", "sign_in_id"])
def test_sharepoint_content_requires_its_fields(field):
    payload = {k: v for k, v in _SHAREPOINT.items() if k != field}
    with pytest.raises(ValidationError):
        validate_content(SecretProvider.SHAREPOINT, payload)


_SELECTED_SITES = {
    "mode": "selected_sites",
    "connection_id": "0199c2a4-7b1e-7c3d-9f00-1234567890ab",
    "tenant_id": "b6f28f4f-97fe-41e6-903a-ff6cc7633ae3",
    "client_id": "5ff671c1-57c7-44ef-a7b5-8fe4f81227f9",
    "email": "admin@contoso.com",
    "sites": [
        {
            "url": "https://contoso.sharepoint.com/sites/finance",
            "site_id": "contoso.sharepoint.com,aaa,bbb",
            "permission_id": "perm-1",
        }
    ],
}


def test_sharepoint_content_defaults_to_delegated_for_existing_credentials():
    content = validate_content(SecretProvider.SHAREPOINT, _SHAREPOINT)
    assert isinstance(content, SharePointContent)
    assert content.mode == "delegated"
    assert content.sites == []


def test_selected_sites_content_round_trips_through_encryption():
    original = validate_content(SecretProvider.SHAREPOINT, _SELECTED_SITES)
    assert isinstance(original, SharePointContent)
    assert original.sites[0].permission_id == "perm-1"
    assert decrypt_content(SecretProvider.SHAREPOINT, encrypt_content(original, _KEY), _KEY) == original


def test_selected_sites_content_needs_at_least_one_site():
    with pytest.raises(ValidationError):
        validate_content(SecretProvider.SHAREPOINT, {**_SELECTED_SITES, "sites": []})


def test_selected_sites_content_never_keeps_the_administrators_token():
    # The administrator's sign-in only creates the grants; holding on to a token that can
    # manage every site's permissions would defeat the point of selecting sites.
    with pytest.raises(ValidationError):
        validate_content(SecretProvider.SHAREPOINT, {**_SELECTED_SITES, "refresh_token": "rt"})


def test_delegated_content_holds_no_sites():
    with pytest.raises(ValidationError):
        validate_content(SecretProvider.SHAREPOINT, {**_SHAREPOINT, "sites": _SELECTED_SITES["sites"]})


def test_display_names_cover_every_provider():
    assert set(PROVIDER_DISPLAY_NAMES) == set(SecretProvider)


def _create_with_secrets(secrets: list[dict]) -> AgentCreate:
    return AgentCreate.model_validate({**_BASE_CREATE, "secrets": secrets})


def test_agent_create_accepts_valid_secret():
    model = _create_with_secrets([{"provider": "jira", "content": _JIRA}])
    assert model.secrets[0].provider == SecretProvider.JIRA


def test_agent_create_rejects_duplicate_providers():
    with pytest.raises(ValidationError):
        _create_with_secrets(
            [
                {"provider": "jira", "content": _JIRA},
                {"provider": "jira", "content": _JIRA},
            ]
        )


def test_agent_create_rejects_invalid_secret_content():
    with pytest.raises(ValidationError):
        _create_with_secrets([{"provider": "jira", "content": {"site_url": "https://acme.atlassian.net"}}])


# --- optional/multi repos (AF-162) ---


def test_github_content_defaults_repos_to_empty_list():
    content = validate_content(SecretProvider.GITHUB, _GITHUB_BASE)
    assert isinstance(content, GithubContent)
    assert content.repos == []


def test_github_content_accepts_multiple_repos():
    content = validate_content(SecretProvider.GITHUB, {**_GITHUB_BASE, "repos": ["repo-a", "repo-b"]})
    assert isinstance(content, GithubContent)
    assert content.repos == ["repo-a", "repo-b"]


def test_github_content_legacy_repo_field_upgrades_to_repos_list():
    content = validate_content(SecretProvider.GITHUB, {**_GITHUB_BASE, "repo": "legacy-repo"})
    assert isinstance(content, GithubContent)
    assert content.repos == ["legacy-repo"]


def test_github_content_legacy_empty_repo_upgrades_to_empty_list():
    content = validate_content(SecretProvider.GITHUB, {**_GITHUB_BASE, "repo": ""})
    assert isinstance(content, GithubContent)
    assert content.repos == []


def test_bitbucket_content_defaults_repos_to_empty_list():
    content = validate_content(SecretProvider.BITBUCKET, _BITBUCKET_BASE)
    assert isinstance(content, BitbucketContent)
    assert content.repos == []


def test_bitbucket_content_accepts_multiple_repos():
    content = validate_content(SecretProvider.BITBUCKET, {**_BITBUCKET_BASE, "repos": ["repo-a", "repo-b"]})
    assert isinstance(content, BitbucketContent)
    assert content.repos == ["repo-a", "repo-b"]


def test_bitbucket_content_legacy_repo_field_upgrades_to_repos_list():
    content = validate_content(SecretProvider.BITBUCKET, {**_BITBUCKET_BASE, "repo": "legacy-repo"})
    assert isinstance(content, BitbucketContent)
    assert content.repos == ["legacy-repo"]


def test_decrypt_content_upgrades_legacy_github_blob():
    """Old encrypted blobs shaped {"repo": "x"} must decrypt transparently into repos: [x]."""
    legacy_blob = encrypt_token(
        json.dumps({"token": "t", "owner": "acme", "repo": "legacy-repo", "org": "acme"}),
        _KEY,
    )
    content = decrypt_content(SecretProvider.GITHUB, legacy_blob, _KEY)
    assert isinstance(content, GithubContent)
    assert content.repos == ["legacy-repo"]


def test_decrypt_content_upgrades_legacy_bitbucket_blob():
    legacy_blob = encrypt_token(
        json.dumps(
            {
                "workspace": "acme",
                "repo": "legacy-repo",
                "email": "a@b.com",
                "api_token": "secret-token",
            }
        ),
        _KEY,
    )
    content = decrypt_content(SecretProvider.BITBUCKET, legacy_blob, _KEY)
    assert isinstance(content, BitbucketContent)
    assert content.repos == ["legacy-repo"]


# --- Firecrawl (AF-152) ---


def test_firecrawl_content_validates_api_key():
    content = validate_content(SecretProvider.FIRECRAWL, {"api_key": "fc-abc123"})
    assert isinstance(content, FirecrawlContent)
    assert content.api_key == "fc-abc123"
    assert content.base_url == ""


def test_firecrawl_content_validates_api_key_with_base_url():
    content = validate_content(
        SecretProvider.FIRECRAWL,
        {"api_key": "fc-abc123", "base_url": "https://api.firecrawl.dev"},
    )
    assert isinstance(content, FirecrawlContent)
    assert content.api_key == "fc-abc123"
    assert content.base_url == "https://api.firecrawl.dev"


def test_firecrawl_content_rejects_missing_api_key():
    with pytest.raises(ValidationError):
        validate_content(SecretProvider.FIRECRAWL, {})


def test_firecrawl_content_rejects_extra_fields():
    with pytest.raises(ValidationError):
        validate_content(SecretProvider.FIRECRAWL, {"api_key": "fc-x", "extra": "nope"})


def test_firecrawl_encrypt_decrypt_round_trip():
    original = validate_content(SecretProvider.FIRECRAWL, {"api_key": "fc-secret"})
    blob = encrypt_content(original, _KEY)
    assert "fc-secret" not in blob
    assert decrypt_content(SecretProvider.FIRECRAWL, blob, _KEY) == original


def test_firecrawl_encrypt_decrypt_round_trip_with_base_url():
    original = validate_content(
        SecretProvider.FIRECRAWL,
        {"api_key": "fc-secret", "base_url": "https://api.firecrawl.dev"},
    )
    blob = encrypt_content(original, _KEY)
    decrypted = decrypt_content(SecretProvider.FIRECRAWL, blob, _KEY)
    assert decrypted == original
    assert isinstance(decrypted, FirecrawlContent)
    assert decrypted.base_url == "https://api.firecrawl.dev"


# --- Pipedrive (AF-245) ---

_PIPEDRIVE_BASE = {"api_token": "test-token"}


def test_pipedrive_content_validates_without_domain():
    content = validate_content(SecretProvider.PIPEDRIVE, _PIPEDRIVE_BASE)
    assert isinstance(content, PipedriveContent)
    assert content.api_token == "test-token"
    assert content.domain == ""


def test_pipedrive_content_validates_with_domain():
    content = validate_content(SecretProvider.PIPEDRIVE, {**_PIPEDRIVE_BASE, "domain": "aai-labs"})
    assert isinstance(content, PipedriveContent)
    assert content.api_token == "test-token"
    assert content.domain == "aai-labs"


def test_pipedrive_content_rejects_missing_api_token():
    with pytest.raises(ValidationError):
        validate_content(SecretProvider.PIPEDRIVE, {})


def test_pipedrive_content_rejects_extra_fields():
    with pytest.raises(ValidationError):
        validate_content(SecretProvider.PIPEDRIVE, {**_PIPEDRIVE_BASE, "extra": "nope"})


def test_pipedrive_encrypt_decrypt_round_trip():
    original = validate_content(SecretProvider.PIPEDRIVE, _PIPEDRIVE_BASE)
    blob = encrypt_content(original, _KEY)
    assert "test-token" not in blob
    assert decrypt_content(SecretProvider.PIPEDRIVE, blob, _KEY) == original


def test_pipedrive_encrypt_decrypt_round_trip_with_domain():
    original = validate_content(SecretProvider.PIPEDRIVE, {**_PIPEDRIVE_BASE, "domain": "aai-labs"})
    blob = encrypt_content(original, _KEY)
    decrypted = decrypt_content(SecretProvider.PIPEDRIVE, blob, _KEY)
    assert decrypted == original
    assert isinstance(decrypted, PipedriveContent)
    assert decrypted.domain == "aai-labs"


@pytest.mark.parametrize(
    "domain",
    [
        # Each would otherwise move the host out of *.pipedrive.com, sending the API
        # server's validation request (and the token) wherever the caller points it.
        "evil.example#",
        "10.0.0.5/x?",
        "user@evil.example/",
        "evil.example:443/",
        "aai labs",
        "-aai-labs",
        "a" * 64,
    ],
)
def test_pipedrive_content_rejects_domain_that_is_not_a_subdomain_label(domain):
    with pytest.raises(ValidationError):
        validate_content(SecretProvider.PIPEDRIVE, {**_PIPEDRIVE_BASE, "domain": domain})


@pytest.mark.parametrize(
    "domain",
    ["AAI-Labs", " aai-labs ", "aai-labs.pipedrive.com", "https://aai-labs.pipedrive.com/"],
)
def test_pipedrive_content_normalizes_domain_to_its_subdomain_label(domain):
    content = validate_content(SecretProvider.PIPEDRIVE, {**_PIPEDRIVE_BASE, "domain": domain})
    assert isinstance(content, PipedriveContent)
    assert content.domain == "aai-labs"


# --- Apollo ---

_APOLLO_BASE = {"api_token": "apollo-test-key"}


def test_apollo_content_validates_api_token():
    content = validate_content(SecretProvider.APOLLO, _APOLLO_BASE)
    assert isinstance(content, ApolloContent)
    assert content.api_token == "apollo-test-key"


@pytest.mark.parametrize("raw", [{}, {"api_token": ""}])
def test_apollo_content_rejects_missing_api_token(raw):
    with pytest.raises(ValidationError):
        validate_content(SecretProvider.APOLLO, raw)


@pytest.mark.parametrize("field", ["base_url", "extra"])
def test_apollo_content_rejects_extra_fields(field):
    # A base_url would let a caller send the key to a host other than Apollo's API.
    with pytest.raises(ValidationError):
        validate_content(SecretProvider.APOLLO, {**_APOLLO_BASE, field: "https://evil.example"})


def test_apollo_encrypt_decrypt_round_trip():
    original = validate_content(SecretProvider.APOLLO, _APOLLO_BASE)
    blob = encrypt_content(original, _KEY)
    assert "apollo-test-key" not in blob
    assert decrypt_content(SecretProvider.APOLLO, blob, _KEY) == original


# --- Gmail app password ---

_GMAIL_APP_PASSWORD_BASE = {"email": "someone@gmail.com", "app_password": "abcdefghijklmnop"}


def test_gmail_app_password_content_validates():
    content = validate_content(SecretProvider.GMAIL_APP_PASSWORD, _GMAIL_APP_PASSWORD_BASE)
    assert isinstance(content, GmailAppPasswordContent)
    assert content.email == "someone@gmail.com"
    assert content.app_password == "abcdefghijklmnop"


def test_gmail_app_password_drops_the_spaces_google_displays():
    # Google shows the 16 characters in groups of four; the spaces are not part of it.
    content = validate_content(
        SecretProvider.GMAIL_APP_PASSWORD, {**_GMAIL_APP_PASSWORD_BASE, "app_password": " abcd efgh ijkl mnop "}
    )
    assert isinstance(content, GmailAppPasswordContent)
    assert content.app_password == "abcdefghijklmnop"


def test_gmail_app_password_trims_the_address():
    content = validate_content(
        SecretProvider.GMAIL_APP_PASSWORD, {**_GMAIL_APP_PASSWORD_BASE, "email": " someone@gmail.com "}
    )
    assert isinstance(content, GmailAppPasswordContent)
    assert content.email == "someone@gmail.com"


@pytest.mark.parametrize(
    "raw",
    [
        {},
        {"email": "someone@gmail.com"},
        {"app_password": "abcdefghijklmnop"},
        {"email": "someone@gmail.com", "app_password": "    "},
        {"email": "not-an-address", "app_password": "abcdefghijklmnop"},
        {"email": "", "app_password": "abcdefghijklmnop"},
    ],
)
def test_gmail_app_password_content_rejects_incomplete_credentials(raw):
    with pytest.raises(ValidationError):
        validate_content(SecretProvider.GMAIL_APP_PASSWORD, raw)


@pytest.mark.parametrize("field", ["host", "extra"])
def test_gmail_app_password_content_rejects_extra_fields(field):
    # A host would let a caller send the password to a server other than Gmail's.
    with pytest.raises(ValidationError):
        validate_content(SecretProvider.GMAIL_APP_PASSWORD, {**_GMAIL_APP_PASSWORD_BASE, field: "imap.evil.example"})


def test_gmail_app_password_encrypt_decrypt_round_trip():
    original = validate_content(SecretProvider.GMAIL_APP_PASSWORD, _GMAIL_APP_PASSWORD_BASE)
    blob = encrypt_content(original, _KEY)
    assert "abcdefghijklmnop" not in blob
    assert decrypt_content(SecretProvider.GMAIL_APP_PASSWORD, blob, _KEY) == original


def test_gmail_app_password_has_its_own_display_name():
    assert PROVIDER_DISPLAY_NAMES[SecretProvider.GMAIL_APP_PASSWORD] == "Gmail app password"


def test_retired_google_providers_are_gone():
    """The per-service Calendar and Sheets providers were removed outright, rows and all
    (their secrets are deleted by migration); google_workspace covers them. Gmail is a
    provider again, as the read-only one-click integration beside Google Workspace."""
    for retired in ("google_calendar", "google_sheets"):
        with pytest.raises(ValueError):
            SecretProvider(retired)


# --- google_workspace ---

_GOOGLE_WORKSPACE_BASE = {
    "email": "user@example.com",
    "services": ["gmail", "calendar"],
    "scopes": [
        "https://www.googleapis.com/auth/gmail.modify",
        "https://www.googleapis.com/auth/gmail.settings.basic",
        "https://www.googleapis.com/auth/gmail.settings.sharing",
        "https://www.googleapis.com/auth/calendar",
        "https://www.googleapis.com/auth/drive",
        "https://www.googleapis.com/auth/spreadsheets",
    ],
    "refresh_token": "rt-123",
}


def test_google_workspace_parses_and_defaults():
    content = validate_content(SecretProvider.GOOGLE_WORKSPACE, _GOOGLE_WORKSPACE_BASE)
    assert isinstance(content, GoogleWorkspaceContent)
    assert content.services == ["gmail", "calendar"]
    # Full access and a server-backfilled client are the defaults.
    assert content.read_only is False
    assert content.client_id == ""
    assert content.client_secret == ""


def test_google_workspace_rejects_unknown_service():
    with pytest.raises(ValidationError):
        validate_content(
            SecretProvider.GOOGLE_WORKSPACE,
            {**_GOOGLE_WORKSPACE_BASE, "services": ["gmail", "youtube"]},
        )


def test_google_workspace_rejects_empty_services():
    # A credential covering nothing would consent to nothing and confuse the agent.
    with pytest.raises(ValidationError):
        validate_content(SecretProvider.GOOGLE_WORKSPACE, {**_GOOGLE_WORKSPACE_BASE, "services": []})


def test_google_workspace_rejects_scopes_missing_selected_service():
    with pytest.raises(ValidationError, match="scopes do not cover"):
        validate_content(
            SecretProvider.GOOGLE_WORKSPACE,
            {
                **_GOOGLE_WORKSPACE_BASE,
                "services": ["gmail", "calendar"],
                "scopes": ["https://www.googleapis.com/auth/gmail.modify"],
            },
        )


def test_google_workspace_rejects_blank_email():
    with pytest.raises(ValidationError):
        validate_content(SecretProvider.GOOGLE_WORKSPACE, {**_GOOGLE_WORKSPACE_BASE, "email": ""})


def test_google_workspace_rejects_scopes_for_wrong_access_level():
    with pytest.raises(ValidationError, match="gmail.readonly"):
        validate_content(
            SecretProvider.GOOGLE_WORKSPACE,
            {
                **_GOOGLE_WORKSPACE_BASE,
                "services": ["gmail"],
                "read_only": True,
                "scopes": [
                    "https://www.googleapis.com/auth/gmail.modify",
                    "https://www.googleapis.com/auth/gmail.settings.basic",
                    "https://www.googleapis.com/auth/gmail.settings.sharing",
                ],
            },
        )
    with pytest.raises(ValidationError, match="gmail.modify"):
        validate_content(
            SecretProvider.GOOGLE_WORKSPACE,
            {
                **_GOOGLE_WORKSPACE_BASE,
                "services": ["gmail"],
                "read_only": False,
                "scopes": ["https://www.googleapis.com/auth/gmail.readonly"],
            },
        )


def test_google_workspace_deduplicates_services_preserving_order():
    content = validate_content(
        SecretProvider.GOOGLE_WORKSPACE,
        {**_GOOGLE_WORKSPACE_BASE, "services": ["sheets", "gmail", "sheets"]},
    )
    assert isinstance(content, GoogleWorkspaceContent)
    assert content.services == ["sheets", "gmail"]


def test_google_workspace_requires_refresh_token():
    payload = {k: v for k, v in _GOOGLE_WORKSPACE_BASE.items() if k != "refresh_token"}
    with pytest.raises(ValidationError):
        validate_content(SecretProvider.GOOGLE_WORKSPACE, payload)


def test_google_workspace_rejects_unknown_field():
    with pytest.raises(ValidationError):
        validate_content(SecretProvider.GOOGLE_WORKSPACE, {**_GOOGLE_WORKSPACE_BASE, "client_json": "{}"})


def test_google_workspace_encrypt_decrypt_round_trip():
    original = validate_content(SecretProvider.GOOGLE_WORKSPACE, _GOOGLE_WORKSPACE_BASE)
    blob = encrypt_content(original, _KEY)
    assert "rt-123" not in blob
    assert decrypt_content(SecretProvider.GOOGLE_WORKSPACE, blob, _KEY) == original


# --- Merkys ---

_MERKYS_BASE = {"base_url": "https://slack-chatbot.k8s.aai-labs.com", "api_key": "cb_test-key"}


def test_merkys_content_validates_and_normalizes():
    content = validate_content(
        SecretProvider.MERKYS, {"base_url": " https://Merkys.Example.COM/ ", "api_key": " cb_test-key "}
    )
    assert isinstance(content, MerkysContent)
    assert content.base_url == "https://merkys.example.com"
    assert content.api_key == "cb_test-key"


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://merkys.example.com:8443", "https://merkys.example.com:8443"),
        ("https://10.1.2.3", "https://10.1.2.3"),
        ("https://[2001:db8::1]", "https://[2001:db8::1]"),
    ],
)
def test_merkys_content_keeps_a_port_and_private_hosts(url, expected):
    # An on-prem Merkys is often reached over a VPN, so private ranges stay allowed.
    content = validate_content(SecretProvider.MERKYS, {**_MERKYS_BASE, "base_url": url})
    assert isinstance(content, MerkysContent)
    assert content.base_url == expected


@pytest.mark.parametrize(
    "url",
    [
        "http://merkys.example.com",
        "merkys.example.com",
        "https://user:pw@merkys.example.com",
        "https://merkys.example.com/api",
        "https://merkys.example.com?x=1",
        "https://merkys.example.com#frag",
        "https://merkys.example.com:99999",
        "https://localhost",
        "https://app.localhost",
        "https://127.0.0.1",
        "https://[::1]",
        "https://169.254.169.254",
        "https://0.0.0.0",
        "",
    ],
)
def test_merkys_content_rejects_urls_that_could_move_the_key(url):
    with pytest.raises(ValidationError):
        validate_content(SecretProvider.MERKYS, {**_MERKYS_BASE, "base_url": url})


@pytest.mark.parametrize("raw", [{}, {"base_url": "https://a.example.com"}, {"api_key": "k"}])
def test_merkys_content_requires_both_fields(raw):
    with pytest.raises(ValidationError):
        validate_content(SecretProvider.MERKYS, raw)


@pytest.mark.parametrize("key", ["", "   ", "a b", "a\nb"])
def test_merkys_content_rejects_blank_or_spaced_keys(key):
    with pytest.raises(ValidationError):
        validate_content(SecretProvider.MERKYS, {**_MERKYS_BASE, "api_key": key})


def test_merkys_content_rejects_extra_fields():
    with pytest.raises(ValidationError):
        validate_content(SecretProvider.MERKYS, {**_MERKYS_BASE, "token": "x"})


def test_merkys_encrypt_decrypt_round_trip():
    original = validate_content(SecretProvider.MERKYS, _MERKYS_BASE)
    blob = encrypt_content(original, _KEY)
    assert "cb_test-key" not in blob
    assert decrypt_content(SecretProvider.MERKYS, blob, _KEY) == original


_GMAIL_BASE = {
    "email": "alice@example.com",
    "scopes": ["openid", "https://www.googleapis.com/auth/gmail.readonly"],
    "refresh_token": "gmail-rt-123",
}


def test_gmail_parses_with_the_shared_client_by_default():
    content = validate_content(SecretProvider.GMAIL, _GMAIL_BASE)
    assert isinstance(content, GmailContent)
    assert content.email == "alice@example.com"
    # Empty means the deployment's shared Google client is filled in at agent start.
    assert content.client_id == ""
    assert content.client_secret == ""


def test_gmail_keeps_a_user_supplied_client():
    content = validate_content(
        SecretProvider.GMAIL,
        {**_GMAIL_BASE, "client_id": "own.apps.googleusercontent.com", "client_secret": "own-secret"},
    )
    assert isinstance(content, GmailContent)
    assert content.client_id == "own.apps.googleusercontent.com"
    assert content.client_secret == "own-secret"


def test_gmail_rejects_a_grant_without_read_only_gmail():
    with pytest.raises(ValidationError, match="gmail.readonly"):
        validate_content(SecretProvider.GMAIL, {**_GMAIL_BASE, "scopes": ["openid", "email"]})


def test_gmail_requires_refresh_token_and_email():
    for missing in ("refresh_token", "email"):
        payload = {k: v for k, v in _GMAIL_BASE.items() if k != missing}
        with pytest.raises(ValidationError):
            validate_content(SecretProvider.GMAIL, payload)
    with pytest.raises(ValidationError):
        validate_content(SecretProvider.GMAIL, {**_GMAIL_BASE, "email": ""})


def test_gmail_rejects_workspace_fields():
    # Gmail is read-only and single-service; it must not silently accept Workspace's knobs.
    for extra in ({"services": ["gmail"]}, {"read_only": False}):
        with pytest.raises(ValidationError):
            validate_content(SecretProvider.GMAIL, {**_GMAIL_BASE, **extra})


def test_gmail_has_a_display_name():
    assert PROVIDER_DISPLAY_NAMES[SecretProvider.GMAIL] == "Gmail credential"


def test_gmail_encrypt_decrypt_round_trip():
    original = validate_content(SecretProvider.GMAIL, _GMAIL_BASE)
    blob = encrypt_content(original, _KEY)
    assert "gmail-rt-123" not in blob
    assert decrypt_content(SecretProvider.GMAIL, blob, _KEY) == original


_ATLASSIAN_CONTENT_MODELS = [JiraContent, ConfluenceContent]
_ATLASSIAN_SITE_URL_ERROR = "Enter your Atlassian Cloud site, like https://your-domain.atlassian.net."


@pytest.mark.parametrize("model", _ATLASSIAN_CONTENT_MODELS)
@pytest.mark.parametrize(
    ("site_url", "origin"),
    [
        ("https://acme.atlassian.net", "https://acme.atlassian.net"),
        ("https://acme.atlassian.net/", "https://acme.atlassian.net"),
        ("  https://acme.atlassian.net  ", "https://acme.atlassian.net"),
        ("https://ACME.Atlassian.NET", "https://acme.atlassian.net"),
        ("HTTPS://acme.atlassian.net", "https://acme.atlassian.net"),
        ("https://scoped-test.atlassian.net", "https://scoped-test.atlassian.net"),
        ("https://a.atlassian.net", "https://a.atlassian.net"),
        ("https://team-42.atlassian.net", "https://team-42.atlassian.net"),
        # Pasted from the browser: only the site matters.
        ("https://acme.atlassian.net/wiki", "https://acme.atlassian.net"),
        ("https://acme.atlassian.net/wiki/spaces/ENG/overview?x=1", "https://acme.atlassian.net"),
        ("https://acme.atlassian.net/jira/software/projects/ABC/boards/1#top", "https://acme.atlassian.net"),
        ("https://acme.atlassian.net?next=x", "https://acme.atlassian.net"),
        ("https://acme.atlassian.net#frag", "https://acme.atlassian.net"),
        ("https://acme.atlassian.net/@evil.com", "https://acme.atlassian.net"),
        ("https://acme.atlassian.net/%2f%2fevil.com", "https://acme.atlassian.net"),
    ],
)
def test_atlassian_site_url_is_reduced_to_its_origin(model, site_url, origin):
    content = model(site_url=site_url, email="a@example.com", api_token="tok")

    assert content.site_url == origin


@pytest.mark.parametrize("model", _ATLASSIAN_CONTENT_MODELS)
@pytest.mark.parametrize(
    "site_url",
    [
        "http://acme.atlassian.net",
        "acme.atlassian.net",
        "https://jira.example.com",
        "https://169.254.169.254",
        "https://localhost",
        "https://.atlassian.net",
        "https://atlassian.net",
        "https://acme.atlassian.net.example.com",
        "https://evilatlassian.net",
        "https://user:pw@acme.atlassian.net",
        "https://user@acme.atlassian.net",
        "https://acme.atlassian.net:8443",
        "https://acme.atlassian.net:notaport",
        "https://internal.example.com/#.atlassian.net",
        "https://evil.com\\.atlassian.net",
        "https://evil.com%2f.atlassian.net",
        "https://evil.com%23.atlassian.net",
        "https://evil.com .atlassian.net",
        "https://evil.com`.atlassian.net",
        "https://evil.com$(id).atlassian.net",
        "https://evil.com\x0b.atlassian.net",
        "https://ácme.atlassian.net",
        "https://xn--cme-.atlassian.net",
        "https://acme_team.atlassian.net",
        "https://-acme.atlassian.net",
        "https://acme-.atlassian.net",
        "https://..atlassian.net",
        "https://a.b.atlassian.net",
        "https://evil.com%2f.atlassian.net/wiki",
        "https://evil.com/acme.atlassian.net",
        "https://evil.com?x=acme.atlassian.net",
        "https://evil.com\\@acme.atlassian.net",
        "",
    ],
)
def test_atlassian_site_url_must_be_an_atlassian_cloud_origin(model, site_url):
    with pytest.raises(ValidationError) as raised:
        model(site_url=site_url, email="a@example.com", api_token="tok")

    assert [error["msg"] for error in raised.value.errors()] == [_ATLASSIAN_SITE_URL_ERROR]
