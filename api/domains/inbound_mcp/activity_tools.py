from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from api.domains.conversations.models import (
    ConversationChannelRead,
    ConversationsCursor,
    ConversationsFilter,
    ConversationThreadsPage,
)
from api.domains.conversations.service import ConversationService
from api.domains.inbound_mcp.host import current_context, mcp_tool, service
from api.domains.tool_calls.models import ToolCallFilter, ToolCallRead, ToolCallStatus
from api.domains.tool_calls.service import ToolCallService
from api.infrastructure.shared.models import Pagination

MAX_PAGE_SIZE = 100


class ConversationChannels(BaseModel):
    channels: list[ConversationChannelRead]


class ToolCallPage(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    page: int
    page_size: int
    total: int
    items: list[ToolCallRead]


@mcp_tool(read_only=True)
def list_conversation_channels(agent_id: UUID) -> ConversationChannels:
    """List the channels and direct messages an Agent has talked in on its connected platforms."""
    return ConversationChannels(channels=service(ConversationService).list_channels(agent_id, current_context()))


@mcp_tool(read_only=True)
def get_conversation(
    agent_id: UUID,
    connection_id: UUID,
    channel_id: str,
    from_date: datetime | None = None,
    to_date: datetime | None = None,
    before_occurred_at: datetime | None = None,
    before_id: UUID | None = None,
    page_size: Annotated[int, Field(ge=1, le=MAX_PAGE_SIZE)] = 20,
) -> ConversationThreadsPage:
    """Read an Agent's message threads in one channel from list_conversation_channels.

    A page holds the newest threads not yet read, in time order. Pass next_cursor's before_occurred_at and
    before_id to read older threads.
    """
    return service(ConversationService).list_threads(
        agent_id,
        current_context(),
        connection_id,
        channel_id,
        ConversationsFilter(from_date=from_date, to_date=to_date),
        ConversationsCursor(before_occurred_at=before_occurred_at, before_id=before_id),
        page_size,
    )


@mcp_tool(read_only=True)
def list_tool_calls(
    agent_id: UUID,
    tool_name: str | None = None,
    status: ToolCallStatus | None = None,
    from_date: datetime | None = None,
    to_date: datetime | None = None,
    page: Annotated[int, Field(ge=1)] = 1,
    page_size: Annotated[int, Field(ge=1, le=MAX_PAGE_SIZE)] = 50,
) -> ToolCallPage:
    """List the tools an Agent called, newest first, optionally by tool name, status and time range."""
    return ToolCallPage.model_validate(
        service(ToolCallService).list_tool_calls(
            agent_id,
            current_context(),
            ToolCallFilter(tool_name=tool_name, status=status, from_date=from_date, to_date=to_date),
            Pagination(page=page, size=page_size),
        )
    )
