import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import UUID, uuid4

from fastapi import HTTPException, status
from injector import inject, singleton

from api.core.config import Config
from api.domains.api_keys.models import ApiKeyAccessMode
from api.domains.api_keys.service import hash_token
from api.domains.auth.models import CurrentUserContext
from api.domains.connected_apps.clients import (
    ClientMetadataError,
    ClientMetadataFetcher,
    check_client_metadata,
    is_loopback_redirect,
    is_metadata_document_url,
    parse_metadata_document,
    redirect_uri_is_registered,
)
from api.domains.connected_apps.models import (
    AuthorizationDecisionRead,
    AuthorizationRequestRead,
    ClientRegistrationResponse,
    ConnectedAppRead,
    OAuthAuthorization,
    OAuthClient,
    OAuthClientSource,
)
from api.domains.connected_apps.repository import (
    Approval,
    ConnectedAppRepository,
    OAuthAuthorizationRepository,
    OAuthClientRepository,
)
from api.domains.events.dispatch import EventDeliveryDispatcher
from api.domains.organizations.repository import OrganizationRepository

METADATA_DOCUMENT_MAX_AGE = timedelta(hours=24)
AUTHORIZATION_REQUEST_LIFETIME = timedelta(minutes=10)
AUTHORIZATION_CODE_LIFETIME = timedelta(minutes=5)
READ_SCOPE = "agents:read"
WRITE_SCOPE = "agents:write"
MAX_STATE_LENGTH = 1024
S256_CHALLENGE = re.compile(r"[A-Za-z0-9_-]{43}")
CLOSED_REQUEST = "This sign-in request has expired or was already answered"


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


class AuthorizeRejected(Exception):
    """An authorization request too broken to send back to the app; the person sees the reason instead."""


@dataclass(frozen=True)
class AuthorizeParams:
    response_type: str | None
    client_id: str | None
    redirect_uri: str | None
    code_challenge: str | None
    code_challenge_method: str | None
    state: str | None
    resource: str | None
    scope: str | None


@inject
@singleton
@dataclass
class OAuthAuthorizationService:
    config: Config
    clients: OAuthClientService
    repository: OAuthAuthorizationRepository
    organizations: OrganizationRepository
    dispatcher: EventDeliveryDispatcher

    def begin(self, params: AuthorizeParams) -> str:
        """Check an app's authorization request and return where to send the browser: our consent page, or back
        to the app with an OAuth error once its redirect URI is known to be its own."""
        if not params.client_id or not params.redirect_uri:
            raise AuthorizeRejected("client_id and redirect_uri are required")
        try:
            client = self.clients.resolve(params.client_id)
        except ClientMetadataError as exc:
            raise AuthorizeRejected(exc.description) from exc
        if not redirect_uri_is_registered(params.redirect_uri, client.redirect_uris):
            raise AuthorizeRejected("redirect_uri is not registered for this app")
        state = params.state if params.state is None or len(params.state) <= MAX_STATE_LENGTH else None
        if state != params.state:
            return self._back_to_app(
                params.redirect_uri, None, error="invalid_request", error_description="state is too long"
            )
        if params.response_type != "code":
            return self._back_to_app(params.redirect_uri, state, error="unsupported_response_type")
        if params.code_challenge_method != "S256" or not S256_CHALLENGE.fullmatch(params.code_challenge or ""):
            return self._back_to_app(
                params.redirect_uri, state, error="invalid_request", error_description="PKCE with S256 is required"
            )
        organization_id = self._organization_for(params.resource)
        if organization_id is None or params.resource is None:
            return self._back_to_app(
                params.redirect_uri,
                state,
                error="invalid_target",
                error_description="resource must be an Organization's Agent Barn MCP Endpoint",
            )
        scopes = set((params.scope or "").split())
        requested = (
            ApiKeyAccessMode.READ_ONLY if READ_SCOPE in scopes and WRITE_SCOPE not in scopes else ApiKeyAccessMode.FULL
        )
        authorization = self.repository.create(
            OAuthAuthorization(
                oauth_client_id=client.id,
                organization_id=organization_id,
                redirect_uri=params.redirect_uri,
                code_challenge=params.code_challenge or "",
                state=state,
                resource=params.resource,
                requested_access_mode=requested,
                expires_at=datetime.now(UTC) + AUTHORIZATION_REQUEST_LIFETIME,
            )
        )
        return f"{self.config.web_app_url.rstrip('/')}/oauth/consent?request={authorization.id}"

    def describe(self, authorization_id: UUID, context: CurrentUserContext) -> AuthorizationRequestRead:
        authorization, client = self._pending(authorization_id, context)
        organization = self.organizations.get(authorization.organization_id)
        if organization is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=CLOSED_REQUEST)
        redirect = urlsplit(authorization.redirect_uri)
        return AuthorizationRequestRead(
            id=authorization.id,
            client_id=client.client_id,
            client_name=client.client_name,
            client_id_is_url=client.source == OAuthClientSource.METADATA_DOCUMENT,
            redirect_origin=f"{redirect.scheme}://{redirect.netloc}" if redirect.netloc else f"{redirect.scheme}:",
            loopback_only=all(is_loopback_redirect(uri) for uri in client.redirect_uris),
            requested_access_mode=authorization.requested_access_mode,
            organization_id=organization.id,
            organization_name=organization.name,
            expires_at=authorization.expires_at,
        )

    def approve(
        self, authorization_id: UUID, access_mode: ApiKeyAccessMode, context: CurrentUserContext
    ) -> AuthorizationDecisionRead:
        """Grant the app at most the access it asked for, and hand it a short-lived single-use code."""
        authorization, client = self._pending(authorization_id, context)
        if access_mode == ApiKeyAccessMode.FULL and authorization.requested_access_mode == ApiKeyAccessMode.READ_ONLY:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="The app asked for read-only access"
            )
        code = secrets.token_urlsafe(32)
        now = datetime.now(UTC)
        approved = self.repository.approve(
            authorization_id,
            client,
            Approval(
                user_id=context.user.id,
                user_display=context.user.email,
                access_mode=access_mode,
                code_hash=hash_token(code),
                code_expires_at=now + AUTHORIZATION_CODE_LIFETIME,
            ),
            now,
        )
        if approved is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=CLOSED_REQUEST)
        self.dispatcher.enqueue_immediate(approved[1])
        return AuthorizationDecisionRead(
            redirect_url=self._back_to_app(authorization.redirect_uri, authorization.state, code=code)
        )

    def deny(self, authorization_id: UUID, context: CurrentUserContext) -> AuthorizationDecisionRead:
        authorization, _ = self._pending(authorization_id, context)
        if self.repository.deny(authorization_id, datetime.now(UTC)) is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=CLOSED_REQUEST)
        return AuthorizationDecisionRead(
            redirect_url=self._back_to_app(authorization.redirect_uri, authorization.state, error="access_denied")
        )

    def _pending(self, authorization_id: UUID, context: CurrentUserContext) -> tuple[OAuthAuthorization, OAuthClient]:
        found = self.repository.get(authorization_id)
        if found is None or found[0].code_hash is not None or found[0].expires_at <= datetime.now(UTC):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=CLOSED_REQUEST)
        if found[0].organization_id not in context.user_organization_map:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You are not a member of the Organization this app asks for",
            )
        return found

    def _organization_for(self, resource: str | None) -> UUID | None:
        prefix = f"{self.config.mcp_base_url}/api/v1/organizations/"
        if not resource or not resource.startswith(prefix) or not resource.endswith("/mcp"):
            return None
        try:
            organization_id = UUID(resource[len(prefix) : -len("/mcp")])
        except ValueError:
            return None
        if resource != self.config.organization_mcp_url(organization_id):
            return None
        return organization_id if self.organizations.get(organization_id) is not None else None

    def _back_to_app(self, redirect_uri: str, state: str | None, **values: str | None) -> str:
        """The app's redirect URI with the result, its state and our issuer (RFC 9207) added to its own query."""
        parts = urlsplit(redirect_uri)
        added = [(key, value) for key, value in {**values, "state": state}.items() if value is not None]
        query = urlencode([*parse_qsl(parts.query, keep_blank_values=True), *added, ("iss", self.config.oauth_issuer)])
        return urlunsplit(parts._replace(query=query))


@inject
@singleton
@dataclass
class ConnectedAppService:
    repository: ConnectedAppRepository
    dispatcher: EventDeliveryDispatcher

    def list_owned(self, context: CurrentUserContext) -> list[ConnectedAppRead]:
        return [
            ConnectedAppRead(
                id=connected_app.id,
                client_id=client.client_id,
                client_name=client.client_name,
                organization_id=organization.id,
                organization_name=organization.name,
                access_mode=connected_app.access_mode,
                created_at=connected_app.created_at,
                last_used_at=connected_app.last_used_at,
            )
            for connected_app, client, organization in self.repository.list_active(
                context.user.id, context.user.security_stamp, datetime.now(UTC)
            )
        ]

    def revoke(self, context: CurrentUserContext, connected_app_id: UUID) -> None:
        connected_app, delivery_ids = self.repository.revoke_owned(
            context.user.id, connected_app_id, datetime.now(UTC), context.user.email
        )
        if connected_app is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Connected App not found")
        self.dispatcher.enqueue_immediate(delivery_ids)
