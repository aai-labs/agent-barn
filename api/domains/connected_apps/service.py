from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from injector import inject, singleton

from api.domains.connected_apps.clients import (
    ClientMetadataError,
    ClientMetadataFetcher,
    check_client_metadata,
    is_metadata_document_url,
    parse_metadata_document,
)
from api.domains.connected_apps.models import ClientRegistrationResponse, OAuthClient, OAuthClientSource
from api.domains.connected_apps.repository import OAuthClientRepository

METADATA_DOCUMENT_MAX_AGE = timedelta(hours=24)


@inject
@singleton
@dataclass
class OAuthClientService:
    repository: OAuthClientRepository
    fetcher: ClientMetadataFetcher

    def register(self, metadata: object) -> ClientRegistrationResponse:
        """Register a public client (RFC 7591); anyone may, so nothing it says is trusted beyond its redirects."""
        checked = check_client_metadata(metadata)
        client = self.repository.save(
            OAuthClient(
                client_id=str(uuid4()),
                source=OAuthClientSource.REGISTERED,
                client_name=checked.client_name,
                redirect_uris=checked.redirect_uris,
            )
        )
        return ClientRegistrationResponse(
            client_id=client.client_id,
            client_id_issued_at=int(client.created_at.timestamp()),
            client_name=client.client_name,
            redirect_uris=client.redirect_uris,
            grant_types=checked.grant_types,
            response_types=["code"],
            token_endpoint_auth_method="none",
        )

    def resolve(self, client_id: str) -> OAuthClient:
        """The client an authorization request names; a metadata URL is fetched when unknown or a day old."""
        client = self.repository.get_by_client_id(client_id)
        if not is_metadata_document_url(client_id):
            if client is None:
                raise ClientMetadataError("invalid_client", "Unknown client_id")
            return client
        now = datetime.now(UTC)
        if (
            client is not None
            and client.metadata_fetched_at
            and now - client.metadata_fetched_at < METADATA_DOCUMENT_MAX_AGE
        ):
            return client
        checked = parse_metadata_document(client_id, self.fetcher.fetch(client_id))
        client = client or OAuthClient(client_id=client_id, source=OAuthClientSource.METADATA_DOCUMENT)
        client.client_name = checked.client_name
        client.redirect_uris = checked.redirect_uris
        client.metadata_fetched_at = now
        return self.repository.save(client)
