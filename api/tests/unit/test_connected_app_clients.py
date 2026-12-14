import json
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest

from api.domains.connected_apps.clients import (
    ClientMetadataError,
    check_client_metadata,
    check_redirect_uris,
    is_metadata_document_url,
    parse_metadata_document,
    redirect_uri_is_registered,
)
from api.domains.connected_apps.models import OAuthClient, OAuthClientSource
from api.domains.connected_apps.rate_limit import OAuthRateLimiter
from api.domains.connected_apps.service import OAuthClientService

DOCUMENT_URL = "https://app.example/oauth/client.json"
CLAUDE_DOCUMENT_URL = "https://claude.ai/oauth/mcp-oauth-client-metadata"
CHATGPT_DOCUMENT_URL = "https://chatgpt.com/oauth/client.json"


@pytest.mark.parametrize(
    "uri",
    [
        "https://claude.ai/api/mcp/auth_callback",
        "http://127.0.0.1:33418/callback",
        "http://localhost/callback",
        "http://[::1]:8080/callback",
        "http://[::1]/callback",
        "cursor://anysphere.cursor-mcp/oauth/callback",
        "com.example.app:/callback",
    ],
)
def test_https_loopback_and_custom_scheme_redirects_are_accepted(uri: str) -> None:
    assert check_redirect_uris([uri]) == [uri]


@pytest.mark.parametrize(
    "redirect_uris",
    [
        ["http://example.com/callback"],
        ["http://localhost.evil.example/callback"],
        ["http://user@127.0.0.1/callback"],
        ["https://app.example/callback#fragment"],
        ["javascript:alert(1)"],
        ["JavaScript:alert(1)"],
        [" javascript:alert(1)"],
        ["data:text/html,hi"],
        ["file:///etc/passwd"],
        ["vbscript:msgbox"],
        ["about:blank"],
        ["blob:https://app.example/1"],
        ["cursor:"],
        ["http://[::1/callback"],
        [],
        [f"https://app.example/{index}" for index in range(11)],
        "https://app.example/callback",
    ],
)
def test_other_redirects_are_refused(redirect_uris: object) -> None:
    with pytest.raises(ClientMetadataError) as refused:
        check_redirect_uris(redirect_uris)

    assert refused.value.error == "invalid_redirect_uri"


@pytest.mark.parametrize(
    "metadata",
    [
        None,
        {"redirect_uris": ["https://app.example/cb"], "token_endpoint_auth_method": "client_secret_basic"},
        {
            "redirect_uris": ["https://app.example/cb"],
            "token_endpoint_auth_method": "private_key_jwt",
            "token_endpoint_auth_methods_supported": ["private_key_jwt"],
        },
        {"redirect_uris": ["https://app.example/cb"], "grant_types": ["implicit"]},
        {"redirect_uris": ["https://app.example/cb"], "grant_types": ["authorization_code", {}]},
        {"redirect_uris": ["https://app.example/cb"], "grant_types": [["authorization_code"]]},
        {"redirect_uris": ["https://app.example/cb"], "response_types": ["token"]},
        {"redirect_uris": ["https://app.example/cb"], "client_name": "x" * 201},
    ],
)
def test_metadata_other_than_a_public_code_flow_client_is_refused(metadata: object) -> None:
    with pytest.raises(ClientMetadataError) as refused:
        check_client_metadata(metadata)

    assert refused.value.error == "invalid_client_metadata"


def test_a_public_client_keeps_its_name_redirects_and_grant_types() -> None:
    checked = check_client_metadata(
        {
            "client_name": "Claude",
            "redirect_uris": ["https://claude.ai/api/mcp/auth_callback"],
            "grant_types": ["authorization_code", "refresh_token"],
            "token_endpoint_auth_method": "none",
        }
    )

    assert (checked.client_name, checked.redirect_uris, checked.grant_types) == (
        "Claude",
        ["https://claude.ai/api/mcp/auth_callback"],
        ["authorization_code", "refresh_token"],
    )


def test_claudes_metadata_document_is_accepted_with_only_the_grant_types_agent_barn_supports() -> None:
    document = {
        "client_id": CLAUDE_DOCUMENT_URL,
        "client_name": "Claude",
        "client_uri": "https://claude.ai",
        "redirect_uris": ["https://claude.ai/api/mcp/auth_callback"],
        "grant_types": ["authorization_code", "refresh_token", "urn:ietf:params:oauth:grant-type:jwt-bearer"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
    }

    checked = parse_metadata_document(CLAUDE_DOCUMENT_URL, json.dumps(document).encode())

    assert (checked.client_name, checked.grant_types) == ("Claude", ["authorization_code", "refresh_token"])


def test_chatgpts_metadata_document_is_accepted_as_a_public_client() -> None:
    document = {
        "client_id": CHATGPT_DOCUMENT_URL,
        "client_uri": "https://chatgpt.com/",
        "redirect_uris": ["https://chatgpt.com/connector_platform_oauth_redirect"],
        "client_name": "ChatGPT",
        "logo_uri": "https://persistent.oaistatic.com/sonic/misc/openai-logo.png",
        "token_endpoint_auth_method": "private_key_jwt",
        "token_endpoint_auth_methods_supported": ["none", "private_key_jwt"],
        "grant_types": ["authorization_code", "refresh_token", "urn:ietf:params:oauth:grant-type:jwt-bearer"],
        "response_types": ["code"],
        "token_endpoint_auth_signing_alg": "RS256",
        "jwks_uri": "https://chatgpt.com/oauth/jwks.json",
    }

    checked = parse_metadata_document(CHATGPT_DOCUMENT_URL, json.dumps(document).encode())

    assert (checked.client_name, checked.redirect_uris) == (
        "ChatGPT",
        ["https://chatgpt.com/connector_platform_oauth_redirect"],
    )


@pytest.mark.parametrize(
    ("client_id", "expected"),
    [
        (DOCUMENT_URL, True),
        ("https://app.example/", False),
        ("http://app.example/oauth/client.json", False),
        ("0b0c1f9e-6a43-4c55-9d43-0f3c8a7b1e2d", False),
    ],
)
def test_only_an_https_url_with_a_path_is_a_metadata_document_client_id(client_id: str, expected: bool) -> None:
    assert is_metadata_document_url(client_id) is expected


def test_a_metadata_document_must_name_its_own_url() -> None:
    other = json.dumps({"client_id": "https://evil.example/client.json", "redirect_uris": ["https://a.example/cb"]})

    with pytest.raises(ClientMetadataError):
        parse_metadata_document(DOCUMENT_URL, other.encode())
    with pytest.raises(ClientMetadataError):
        parse_metadata_document(DOCUMENT_URL, b"<html>")


def _document() -> bytes:
    return json.dumps(
        {"client_id": DOCUMENT_URL, "client_name": "Example", "redirect_uris": ["https://app.example/cb"]}
    ).encode()


def _service(stored: OAuthClient | None) -> tuple[OAuthClientService, Mock]:
    repository = Mock()
    repository.get_by_client_id.return_value = stored
    repository.save.side_effect = lambda client: client
    fetcher = Mock()
    fetcher.fetch.return_value = _document()
    return OAuthClientService(repository=repository, fetcher=fetcher, rate_limiter=OAuthRateLimiter()), fetcher


def test_an_unknown_metadata_document_client_is_fetched_and_stored() -> None:
    service, fetcher = _service(None)

    client = service.resolve(DOCUMENT_URL)

    fetcher.fetch.assert_called_once_with(DOCUMENT_URL)
    assert (client.source, client.client_name, client.redirect_uris) == (
        OAuthClientSource.METADATA_DOCUMENT,
        "Example",
        ["https://app.example/cb"],
    )


def test_a_metadata_document_is_fetched_again_only_after_a_day() -> None:
    fresh = OAuthClient(
        client_id=DOCUMENT_URL,
        source=OAuthClientSource.METADATA_DOCUMENT,
        redirect_uris=["https://app.example/old"],
        metadata_fetched_at=datetime.now(UTC) - timedelta(hours=1),
    )
    stale = fresh.model_copy(update={"metadata_fetched_at": datetime.now(UTC) - timedelta(days=2)})
    fresh_service, fresh_fetcher = _service(fresh)
    stale_service, stale_fetcher = _service(stale)

    assert fresh_service.resolve(DOCUMENT_URL).redirect_uris == ["https://app.example/old"]
    assert stale_service.resolve(DOCUMENT_URL).redirect_uris == ["https://app.example/cb"]
    fresh_fetcher.fetch.assert_not_called()
    stale_fetcher.fetch.assert_called_once()


def test_an_unregistered_client_id_is_refused() -> None:
    service, _ = _service(None)

    with pytest.raises(ClientMetadataError) as refused:
        service.resolve("0b0c1f9e-6a43-4c55-9d43-0f3c8a7b1e2d")

    assert refused.value.error == "invalid_client"


@pytest.mark.parametrize(
    ("requested", "expected"),
    [
        ("https://app.example/cb", True),
        ("https://app.example:8443/cb", False),
        ("https://app.example/cb?extra=1", False),
        ("http://127.0.0.1:53111/cb", True),
        ("http://localhost:4000/cb", False),
        ("http://127.0.0.1:53111/other", False),
        ("http://[::1]:9000/cb", True),
        ("cursor://anysphere.cursor-mcp/oauth/callback", True),
    ],
)
def test_a_redirect_matches_exactly_except_for_a_loopback_port(requested: str, expected: bool) -> None:
    registered = [
        "https://app.example/cb",
        "http://127.0.0.1/cb",
        "http://[::1]:1234/cb",
        "cursor://anysphere.cursor-mcp/oauth/callback",
    ]

    assert redirect_uri_is_registered(requested, registered) is expected
