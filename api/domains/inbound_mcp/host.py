from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException
from injector import Injector
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp_types import Tool, ToolAnnotations
from starlette.responses import Response
from starlette.types import Receive, Scope, Send

from api.domains.auth.models import CurrentUserContext
from api.domains.auth.utils import has_write_access, require_write_access

SERVER_NAME = "Agent Barn"
SERVER_INSTRUCTIONS = (
    "Work with the Agents of one Agent Barn Organization: list them, chat with them, read their activity, "
    "manage them and run Workflows. You act with the permissions of the user whose credential you hold."
)


@dataclass(frozen=True)
class McpCaller:
    context: CurrentUserContext
    injector: Injector


_caller: ContextVar[McpCaller] = ContextVar("mcp_caller")


@contextmanager
def bound_caller(caller: McpCaller) -> Iterator[None]:
    token = _caller.set(caller)
    try:
        yield
    finally:
        _caller.reset(token)


def current_context() -> CurrentUserContext:
    return _caller.get().context


def service[T](cls: type[T]) -> T:
    return _caller.get().injector.get(cls)


def _is_read_only(tool: Tool) -> bool:
    return tool.annotations is not None and tool.annotations.read_only_hint is True


def _tool_error(exc: HTTPException) -> ToolError:
    return ToolError(f"{exc.status_code}: {exc.detail}")


class AgentBarnMcpServer(MCPServer):
    async def list_tools(self) -> list[Tool]:
        tools = await super().list_tools()
        if has_write_access(current_context()):
            return tools
        return [tool for tool in tools if _is_read_only(tool)]

    async def call_tool(self, name: str, arguments: dict[str, Any], context: Any = None) -> Any:
        tool = next((tool for tool in await super().list_tools() if tool.name == name), None)
        if tool is not None and not _is_read_only(tool):
            try:
                require_write_access(current_context())
            except HTTPException as exc:
                raise _tool_error(exc) from None
        try:
            return await super().call_tool(name, arguments, context)
        except UnexpectedToolError as exc:
            if isinstance(exc.__cause__, HTTPException):
                raise _tool_error(exc.__cause__) from None
            raise


mcp_server = AgentBarnMcpServer(name=SERVER_NAME, instructions=SERVER_INSTRUCTIONS)


def mcp_tool[F: Callable[..., Any]](*, read_only: bool, destructive: bool = False) -> Callable[[F], F]:
    return mcp_server.tool(
        annotations=ToolAnnotations(read_only_hint=read_only, destructive_hint=None if read_only else destructive)
    )


class _McpExchange(Response):
    def __init__(self, caller: McpCaller) -> None:
        super().__init__()
        self.caller = caller

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        manager = StreamableHTTPSessionManager(app=mcp_server._lowlevel_server, stateless=True, json_response=True)
        with bound_caller(self.caller):
            async with manager.run():
                await manager.handle_request(scope, receive, send)


def mcp_exchange(caller: McpCaller) -> Response:
    return _McpExchange(caller)
