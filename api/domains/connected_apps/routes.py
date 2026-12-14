import html
import json
import math
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, Response, status
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi_injector import Injected

from api.core.config import Config
from api.domains.api_keys.models import ApiKeyAccessMode
from api.domains.auth.exceptions import ForbiddenException
from api.domains.auth.models import CredentialClass, CurrentUserContext
from api.domains.auth.utils import get_current_user
from api.domains.connected_apps.clients import ClientMetadataError
from api.domains.connected_apps.models import (
    AuthorizationApproval,
    AuthorizationDecisionRead,
    AuthorizationRequestRead,
    ConnectedAppRead,
)
from api.domains.connected_apps.rate_limit import RateLimited
from api.domains.connected_apps.service import (
    AuthorizeParams,
    AuthorizeRejected,
    ConnectedAppService,
    OAuthAuthorizationService,
    OAuthClientService,
)
from api.domains.connected_apps.tokens import SCOPES, ConnectedAppTokenService, TokenError

MAX_REGISTRATION_BYTES = 16_000
NO_STORE = {"Cache-Control": "no-store"}
REJECTED_PAGE = (
    '<!doctype html><html><head><meta charset="utf-8"><title>Agent Barn</title></head>'
    "<body><h1>{heading}</h1><p>{reason}</p>"
    "<p>Go back to the app and try connecting again.</p></body></html>"
)
REJECTED_HEADING = "This app's sign-in link is not valid"
BUSY_HEADING = "Agent Barn is busy"
BUSY_REASON = "Too many apps are connecting right now. Wait a moment."
UNVERIFIED_EMAIL_DETAIL = (
    "Connecting an app needs a verified email address, as Personal API keys do, and yours isn't verified yet"
)

oauth_router = APIRouter(prefix="/oauth", tags=["oauth"])
connected_apps_router = APIRouter(prefix="/auth/me/connected-apps", tags=["connected-apps"])
oauth_metadata_router = APIRouter(prefix="/.well-known", tags=["oauth"], include_in_schema=False)


def _retry_after(limited: RateLimited) -> dict[str, str]:
    return {**NO_STORE, "Retry-After": str(max(1, math.ceil(limited.retry_after)))}


async def registration_metadata(request: Request) -> object:
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_REGISTRATION_BYTES:
            raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail="Client metadata is too large")
    try:
        return json.loads(body)
    except ValueError:
        return None


@oauth_router.post("/register", include_in_schema=False)
def register_client(
    metadata: Annotated[object, Depends(registration_metadata)],
    service: Annotated[OAuthClientService, Injected(OAuthClientService)],
) -> JSONResponse:
    try:
        registered = service.register(metadata)
    except RateLimited as limited:
        return JSONResponse(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            content={"error": "slow_down", "error_description": "Too many registrations; try again later"},
            headers=_retry_after(limited),
        )
    except ClientMetadataError as exc:
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={"error": exc.error, "error_description": exc.description},
            headers=NO_STORE,
        )
    return JSONResponse(status_code=status.HTTP_201_CREATED, content=registered.model_dump(), headers=NO_STORE)


def require_user_session(
    context: Annotated[CurrentUserContext, Depends(get_current_user(require_organization=False))],
) -> CurrentUserContext:
    if context.credential_class != CredentialClass.USER_SESSION:
        raise ForbiddenException(detail="Connecting an app needs you to be signed in to Agent Barn")
    if context.user.email_verified_at is None:
        raise ForbiddenException(detail=UNVERIFIED_EMAIL_DETAIL)
    return context


@oauth_router.get("/authorize", include_in_schema=False, response_model=None)
def authorize(
    service: Annotated[OAuthAuthorizationService, Injected(OAuthAuthorizationService)],
    response_type: Annotated[str | None, Query()] = None,
    client_id: Annotated[str | None, Query(max_length=2000)] = None,
    redirect_uri: Annotated[str | None, Query(max_length=2000)] = None,
    code_challenge: Annotated[str | None, Query(max_length=128)] = None,
    code_challenge_method: Annotated[str | None, Query(max_length=16)] = None,
    state: Annotated[str | None, Query(max_length=4096)] = None,
    resource: Annotated[str | None, Query(max_length=2000)] = None,
    scope: Annotated[str | None, Query(max_length=1000)] = None,
) -> RedirectResponse | HTMLResponse:
    try:
        redirect_url = service.begin(
            AuthorizeParams(
                response_type=response_type,
                client_id=client_id,
                redirect_uri=redirect_uri,
                code_challenge=code_challenge,
                code_challenge_method=code_challenge_method,
                state=state,
                resource=resource,
                scope=scope,
            )
        )
    except RateLimited as limited:
        return HTMLResponse(
            REJECTED_PAGE.format(heading=BUSY_HEADING, reason=BUSY_REASON),
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            headers=_retry_after(limited),
        )
    except AuthorizeRejected as exc:
        return HTMLResponse(
            REJECTED_PAGE.format(heading=REJECTED_HEADING, reason=html.escape(str(exc))),
            status_code=status.HTTP_400_BAD_REQUEST,
            headers=NO_STORE,
        )
    return RedirectResponse(redirect_url, status_code=status.HTTP_302_FOUND, headers=NO_STORE)


@oauth_router.get("/authorization-requests/{authorization_id}")
def get_authorization_request(
    authorization_id: UUID,
    context: Annotated[CurrentUserContext, Depends(require_user_session)],
    service: Annotated[OAuthAuthorizationService, Injected(OAuthAuthorizationService)],
) -> AuthorizationRequestRead:
    """An app's pending request to connect to an Organization, for the person to approve or deny."""
    return service.describe(authorization_id, context)


@oauth_router.post("/authorization-requests/{authorization_id}/approve")
def approve_authorization_request(
    authorization_id: UUID,
    approval: AuthorizationApproval,
    context: Annotated[CurrentUserContext, Depends(require_user_session)],
    service: Annotated[OAuthAuthorizationService, Injected(OAuthAuthorizationService)],
) -> AuthorizationDecisionRead:
    """Let the app act for you in that Organization with the chosen access; returns where to send the browser."""
    return service.approve(authorization_id, approval.access_mode, context)


@oauth_router.post("/authorization-requests/{authorization_id}/deny")
def deny_authorization_request(
    authorization_id: UUID,
    context: Annotated[CurrentUserContext, Depends(require_user_session)],
    service: Annotated[OAuthAuthorizationService, Injected(OAuthAuthorizationService)],
) -> AuthorizationDecisionRead:
    """Refuse the app; returns where to send the browser."""
    return service.deny(authorization_id, context)


def _oauth_error(error: TokenError) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_400_BAD_REQUEST,
        content={"error": error.error, "error_description": error.description},
        headers=NO_STORE,
    )


@oauth_router.post("/token", include_in_schema=False)
def issue_tokens(
    service: Annotated[ConnectedAppTokenService, Injected(ConnectedAppTokenService)],
    grant_type: Annotated[str | None, Form(max_length=64)] = None,
    code: Annotated[str | None, Form(max_length=256)] = None,
    redirect_uri: Annotated[str | None, Form(max_length=2000)] = None,
    client_id: Annotated[str | None, Form(max_length=2000)] = None,
    code_verifier: Annotated[str | None, Form(max_length=256)] = None,
    refresh_token: Annotated[str | None, Form(max_length=256)] = None,
    resource: Annotated[str | None, Form(max_length=2000)] = None,
) -> JSONResponse:
    try:
        if grant_type == "authorization_code":
            issued = service.exchange_code(
                code=code,
                redirect_uri=redirect_uri,
                client_id=client_id,
                code_verifier=code_verifier,
                resource=resource,
            )
        elif grant_type == "refresh_token":
            issued = service.refresh(refresh_token=refresh_token, client_id=client_id)
        else:
            raise TokenError("unsupported_grant_type", "grant_type must be authorization_code or refresh_token")
    except TokenError as exc:
        return _oauth_error(exc)
    return JSONResponse(content=issued.model_dump(), headers={**NO_STORE, "Pragma": "no-cache"})


@oauth_router.post("/revoke", include_in_schema=False)
def revoke_token(
    service: Annotated[ConnectedAppTokenService, Injected(ConnectedAppTokenService)],
    token: Annotated[str | None, Form(max_length=256)] = None,
    client_id: Annotated[str | None, Form(max_length=2000)] = None,
) -> JSONResponse:
    try:
        service.revoke(token=token, client_id=client_id)
    except TokenError as exc:
        return _oauth_error(exc)
    return JSONResponse(content={}, headers=NO_STORE)


@oauth_metadata_router.get("/oauth-protected-resource/api/v1/organizations/{organization_id}/mcp")
def protected_resource_metadata(organization_id: UUID, config: Annotated[Config, Injected(Config)]) -> dict:
    """RFC 9728 metadata for an Organization's Agent Barn MCP Endpoint."""
    return {
        "resource": config.organization_mcp_url(organization_id),
        "authorization_servers": [config.oauth_issuer],
        "scopes_supported": SCOPES[ApiKeyAccessMode.FULL].split(),
        "bearer_methods_supported": ["header"],
        "resource_name": "Agent Barn",
    }


@oauth_metadata_router.get("/oauth-authorization-server/api/v1/oauth")
def authorization_server_metadata(config: Annotated[Config, Injected(Config)]) -> dict:
    """RFC 8414 metadata for Agent Barn's authorization server."""
    issuer = config.oauth_issuer
    return {
        "issuer": issuer,
        "authorization_endpoint": f"{issuer}/authorize",
        "token_endpoint": f"{issuer}/token",
        "registration_endpoint": f"{issuer}/register",
        "revocation_endpoint": f"{issuer}/revoke",
        "scopes_supported": SCOPES[ApiKeyAccessMode.FULL].split(),
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["none"],
        "revocation_endpoint_auth_methods_supported": ["none"],
        "client_id_metadata_document_supported": True,
        "authorization_response_iss_parameter_supported": True,
    }


@connected_apps_router.get("")
def list_connected_apps(
    context: Annotated[CurrentUserContext, Depends(get_current_user(require_organization=False))],
    service: Annotated[ConnectedAppService, Injected(ConnectedAppService)],
) -> list[ConnectedAppRead]:
    """AI apps you connected that can still act for you."""
    return service.list_owned(context)


@connected_apps_router.delete("/{connected_app_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_connected_app(
    connected_app_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user(require_organization=False))],
    service: Annotated[ConnectedAppService, Injected(ConnectedAppService)],
) -> Response:
    """Disconnect an app; its tokens stop working at once."""
    service.revoke(context, connected_app_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
