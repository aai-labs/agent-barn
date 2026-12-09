from types import ModuleType
from typing import Annotated
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi_injector import Injected
from injector import Injector, inject
from pydantic import BaseModel

from api.core.config import Config
from api.domains.api_keys.service import ApiKeyService
from api.domains.auth.exceptions import CredentialsException, ForbiddenException
from api.domains.auth.models import CurrentUserContext
from api.domains.auth.utils import API_KEY_PREFIX, get_authenticated_user, get_current_user, get_organization_id
from api.domains.connected_apps.tokens import ACCESS_TOKEN_PREFIX, ConnectedAppTokenService
from api.domains.inbound_mcp import (
    activity_tools,
    agent_tools,
    chat_tools,
    configuration_tools,
    manage_tools,
    task_tools,
    workflow_tools,
)
from api.domains.inbound_mcp.host import McpCaller, mcp_exchange
from api.domains.users.organization_users.repository import OrganizationUserRepository
from api.domains.users.repository import UserRepository

TOOL_MODULES: tuple[ModuleType, ...] = (
    agent_tools,
    chat_tools,
    task_tools,
    activity_tools,
    manage_tools,
    configuration_tools,
    workflow_tools,
)

mcp_router = APIRouter(tags=["mcp"])


class McpEndpointRead(BaseModel):
    url: str


def require_web_app_origin(request: Request, config: Config = Injected(Config)) -> None:
    origin = request.headers.get("origin")
    web_app = urlsplit(config.web_app_url)
    if origin is not None and origin != f"{web_app.scheme}://{web_app.netloc}":
        raise ForbiddenException(detail="Invalid Origin header")


@inject
def get_mcp_caller(
    request: Request,
    config: Config = Injected(Config),
    user_repository: UserRepository = Injected(UserRepository),
    organization_user_repository: OrganizationUserRepository = Injected(OrganizationUserRepository),
    api_key_service: ApiKeyService = Injected(ApiKeyService),
    connected_app_service: ConnectedAppTokenService = Injected(ConnectedAppTokenService),
) -> CurrentUserContext:
    """A Personal API Key or a Connected App token for the path Organization. A refusal points the app at this
    endpoint's OAuth metadata (RFC 9728) so it can sign the person in. Callers enforce write access themselves."""
    organization_id = get_organization_id(request)
    if organization_id is None:
        raise CredentialsException()
    challenge = {
        "WWW-Authenticate": f'Bearer resource_metadata="{config.protected_resource_metadata_url(organization_id)}"'
    }
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token.startswith((API_KEY_PREFIX, ACCESS_TOKEN_PREFIX)):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Could not validate credentials", headers=challenge
        )
    try:
        return get_authenticated_user(
            token=token,
            config=config,
            user_repository=user_repository,
            organization_user_repository=organization_user_repository,
            organization_id=organization_id,
            api_key_service=api_key_service,
            connected_app_service=connected_app_service,
        )
    except CredentialsException as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail, headers=challenge) from exc


@mcp_router.post(
    "/organizations/{organization_id}/mcp",
    include_in_schema=False,
    dependencies=[Depends(require_web_app_origin)],
)
async def agent_barn_mcp_endpoint(
    context: Annotated[CurrentUserContext, Depends(get_mcp_caller)],
    injector: Annotated[Injector, Injected(Injector)],
) -> Response:
    return mcp_exchange(McpCaller(context=context, injector=injector))


@mcp_router.get("/organizations/{organization_id}/mcp-endpoint")
def get_mcp_endpoint(
    organization_id: UUID,
    _context: Annotated[CurrentUserContext, Depends(get_current_user())],
    config: Annotated[Config, Injected(Config)],
) -> McpEndpointRead:
    """The URL AI apps connect to for this Organization's Agent Barn MCP Endpoint."""
    return McpEndpointRead(url=config.organization_mcp_url(organization_id))
