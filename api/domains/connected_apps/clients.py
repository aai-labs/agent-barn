import json
from dataclasses import dataclass
from urllib.parse import SplitResult, urlsplit

import httpx
from injector import singleton

from api.domains.connected_apps.models import MAX_CLIENT_NAME_LENGTH, MAX_REDIRECT_URIS, MAX_URI_LENGTH
from api.infrastructure.public_http import NonPublicDestination, pin_to_public_address

LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
WEB_AND_BLOCKED_SCHEMES = frozenset({"http", "https", "javascript", "data", "file", "vbscript", "about", "blob"})
METADATA_DOCUMENT_MAX_BYTES = 5_000
METADATA_DOCUMENT_TIMEOUT_SECONDS = 5
SUPPORTED_GRANT_TYPES = frozenset({"authorization_code", "refresh_token"})


class ClientMetadataError(Exception):
    """Client metadata an OAuth client sent or published is unusable; `error` is the RFC 7591 code."""

    def __init__(self, error: str, description: str) -> None:
        super().__init__(description)
        self.error = error
        self.description = description


@dataclass(frozen=True)
class ClientMetadata:
    client_name: str | None
    redirect_uris: list[str]
    grant_types: list[str]


def _split(uri: str) -> SplitResult | None:
    try:
        return urlsplit(uri)
    except ValueError:
        return None


def is_loopback_redirect(uri: str) -> bool:
    parts = _split(uri)
    return parts is not None and parts.scheme == "http" and "@" not in parts.netloc and parts.hostname in LOOPBACK_HOSTS


def redirect_uri_is_registered(requested: str, registered: list[str]) -> bool:
    """Exact match, except that a loopback redirect may use any port (RFC 8252 section 7.3)."""
    if requested in registered:
        return True
    if not is_loopback_redirect(requested):
        return False
    wanted = urlsplit(requested)
    return any(
        is_loopback_redirect(uri)
        and (parts := urlsplit(uri)).hostname == wanted.hostname
        and (parts.path, parts.query) == (wanted.path, wanted.query)
        for uri in registered
    )


def check_redirect_uris(redirect_uris: object) -> list[str]:
    """Accept https, http on a loopback host, and an app's own custom scheme (RFC 8252), except browser-run ones."""
    uris = [uri for uri in redirect_uris if isinstance(uri, str)] if isinstance(redirect_uris, list) else []
    if (
        not uris
        or len(uris) > MAX_REDIRECT_URIS
        or not isinstance(redirect_uris, list)
        or len(uris) != len(redirect_uris)
    ):
        raise ClientMetadataError("invalid_redirect_uri", f"redirect_uris must list 1 to {MAX_REDIRECT_URIS} URIs")
    for uri in uris:
        parts = _split(uri)
        if parts is None:
            raise ClientMetadataError("invalid_redirect_uri", f"Unsupported redirect URI: {uri[:200]}")
        secure = parts.scheme == "https" and bool(parts.hostname)
        loopback = is_loopback_redirect(uri)
        custom = parts.scheme not in WEB_AND_BLOCKED_SCHEMES and bool(parts.scheme) and bool(parts.netloc or parts.path)
        if len(uri) > MAX_URI_LENGTH or parts.fragment or not (secure or loopback or custom):
            raise ClientMetadataError("invalid_redirect_uri", f"Unsupported redirect URI: {uri[:200]}")
    return uris


def check_client_metadata(metadata: object) -> ClientMetadata:
    """The usable metadata of a public client, or a `ClientMetadataError`."""
    if not isinstance(metadata, dict):
        raise ClientMetadataError("invalid_client_metadata", "Client metadata must be a JSON object")
    redirect_uris = check_redirect_uris(metadata.get("redirect_uris"))
    client_name = metadata.get("client_name")
    if client_name is not None and (not isinstance(client_name, str) or len(client_name) > MAX_CLIENT_NAME_LENGTH):
        raise ClientMetadataError("invalid_client_metadata", "client_name must be text of at most 200 characters")
    auth_methods = metadata.get("token_endpoint_auth_methods_supported")
    if metadata.get("token_endpoint_auth_method", "none") != "none" and not (
        isinstance(auth_methods, list) and "none" in auth_methods
    ):
        raise ClientMetadataError("invalid_client_metadata", "Only public clients (token_endpoint_auth_method none)")
    grant_types = metadata.get("grant_types", ["authorization_code"])
    if (
        not isinstance(grant_types, list)
        or not all(isinstance(grant, str) for grant in grant_types)
        or "authorization_code" not in grant_types
    ):
        raise ClientMetadataError("invalid_client_metadata", "grant_types must include authorization_code")
    if metadata.get("response_types", ["code"]) != ["code"]:
        raise ClientMetadataError("invalid_client_metadata", "response_types must be code")
    return ClientMetadata(
        client_name=client_name,
        redirect_uris=redirect_uris,
        grant_types=[str(grant) for grant in dict.fromkeys(grant_types) if grant in SUPPORTED_GRANT_TYPES],
    )


def is_metadata_document_url(client_id: str) -> bool:
    """A Client ID Metadata Document client_id: an https URL with a path."""
    parts = _split(client_id)
    return (
        parts is not None
        and parts.scheme == "https"
        and bool(parts.hostname)
        and parts.path not in {"", "/"}
        and not parts.fragment
    )


def parse_metadata_document(client_id: str, body: bytes) -> ClientMetadata:
    try:
        document = json.loads(body)
    except ValueError as exc:
        raise ClientMetadataError("invalid_client_metadata", "The client metadata document is not JSON") from exc
    if not isinstance(document, dict) or document.get("client_id") != client_id:
        raise ClientMetadataError("invalid_client_metadata", "The client metadata document names another client_id")
    return check_client_metadata(document)


@singleton
class ClientMetadataFetcher:
    """Fetches a Client ID Metadata Document from a public https address, without following redirects."""

    def fetch(self, url: str) -> bytes:
        try:
            pinned = pin_to_public_address(url)
            with (
                httpx.Client(timeout=METADATA_DOCUMENT_TIMEOUT_SECONDS, follow_redirects=False) as client,
                client.stream("GET", pinned.url, headers=pinned.headers, extensions=pinned.extensions) as response,
            ):
                if response.status_code != 200:
                    raise ClientMetadataError(
                        "invalid_client", f"The client metadata URL answered {response.status_code}"
                    )
                body = b""
                for chunk in response.iter_bytes():
                    body += chunk
                    if len(body) > METADATA_DOCUMENT_MAX_BYTES:
                        raise ClientMetadataError("invalid_client", "The client metadata document is too large")
                return body
        except NonPublicDestination as exc:
            raise ClientMetadataError(
                "invalid_client", "The client metadata URL is not a public https address"
            ) from exc
        except httpx.HTTPError as exc:
            raise ClientMetadataError("invalid_client", "The client metadata URL could not be fetched") from exc
