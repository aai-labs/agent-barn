from types import ModuleType
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Request, Response
from fastapi_injector import Injected
from injector import Injector

from api.core.config import Config
from api.domains.auth.exceptions import ForbiddenException
from api.domains.auth.models import CurrentUserContext
from api.domains.auth.utils import get_api_key_user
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


def require_web_app_origin(request: Request, config: Config = Injected(Config)) -> None:
    origin = request.headers.get("origin")
    web_app = urlsplit(config.web_app_url)
    if origin is not None and origin != f"{web_app.scheme}://{web_app.netloc}":
        raise ForbiddenException(detail="Invalid Origin header")


@mcp_router.post(
    "/organizations/{organization_id}/mcp",
    include_in_schema=False,
    dependencies=[Depends(require_web_app_origin)],
)
async def agent_barn_mcp_endpoint(
    context: Annotated[CurrentUserContext, Depends(get_api_key_user)],
    injector: Annotated[Injector, Injected(Injector)],
) -> Response:
    return mcp_exchange(McpCaller(context=context, injector=injector))
