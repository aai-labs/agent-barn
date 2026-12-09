import html
import json
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi_injector import Injected

from api.domains.auth.exceptions import ForbiddenException
from api.domains.auth.models import CredentialClass, CurrentUserContext
from api.domains.auth.utils import get_current_user
from api.domains.connected_apps.clients import ClientMetadataError
from api.domains.connected_apps.models import AuthorizationApproval, AuthorizationDecisionRead, AuthorizationRequestRead
from api.domains.connected_apps.service import (
    AuthorizeParams,
    AuthorizeRejected,
    OAuthAuthorizationService,
    OAuthClientService,
)

MAX_REGISTRATION_BYTES = 16_000
NO_STORE = {"Cache-Control": "no-store"}
REJECTED_PAGE = (
    '<!doctype html><html><head><meta charset="utf-8"><title>Agent Barn</title></head>'
    "<body><h1>This app's sign-in link is not valid</h1><p>{reason}</p>"
    "<p>Go back to the app and try connecting again.</p></body></html>"
)

oauth_router = APIRouter(prefix="/oauth", tags=["oauth"])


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
    except AuthorizeRejected as exc:
        return HTMLResponse(
            REJECTED_PAGE.format(reason=html.escape(str(exc))),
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
