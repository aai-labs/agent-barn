from functools import partial
from typing import Annotated
from uuid import UUID, uuid4

import anyio.to_thread
from fastapi import HTTPException, status
from pydantic import BaseModel, Field

from api.domains.agents.models import AgentStatus
from api.domains.agents.service import AgentService
from api.domains.auth.models import CurrentUserContext
from api.domains.inbound_mcp.host import current_context, mcp_tool, service
from api.domains.web_chat.models import (
    MAIN_THREAD_ID,
    MESSAGE_PAGE_LIMIT,
    THREAD_PAGE_LIMIT,
    WebChatMessageRead,
    WebChatThreadRead,
    WebChatTurnRead,
)
from api.domains.web_chat.service import SentWebChatMessage, WebChatService

MAX_WAIT_SECONDS = 25
MAX_TEXT_LENGTH = 20_000
MAX_APPROVAL_ID_LENGTH = 512

type ChatId = Annotated[str, Field(min_length=1, max_length=128)]


class WebChatMessages(BaseModel):
    messages: list[WebChatMessageRead]


class WebChatChats(BaseModel):
    chats: list[WebChatThreadRead]


def _send_to_running_agent(
    agent_id: UUID, text: str, chat_id: str, approval_id: str | None, context: CurrentUserContext
) -> SentWebChatMessage:
    if service(AgentService).get_agent(agent_id, context).status != AgentStatus.RUNNING:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="The Agent is not running. Start it first.")
    return service(WebChatService).send_turn_message(agent_id, text, chat_id, context, approval_id=approval_id)


@mcp_tool(read_only=False)
async def send_message(
    agent_id: UUID,
    text: Annotated[str, Field(min_length=1, max_length=MAX_TEXT_LENGTH)],
    chat_id: ChatId | None = None,
    approval_id: Annotated[str | None, Field(min_length=1, max_length=MAX_APPROVAL_ID_LENGTH)] = None,
    wait_seconds: Annotated[int, Field(ge=0, le=MAX_WAIT_SECONDS)] = MAX_WAIT_SECONDS,
) -> WebChatTurnRead:
    """Send a message to a running Agent in a Web Chat and wait up to wait_seconds for its reply.

    Omit chat_id to start a new chat and pass the returned chat_id to continue it. Status "pending" means the
    Agent is still working: read its reply later with get_messages. Status "awaiting_approval" means a reply asks
    you to approve a command: answer with send_message, passing that approval_id and your choice as text.
    """
    context = current_context()
    thread_id = chat_id or str(uuid4())
    sent = await anyio.to_thread.run_sync(
        partial(_send_to_running_agent, agent_id, text, thread_id, approval_id, context)
    )
    return await service(WebChatService).await_reply(agent_id, context, thread_id, sent, wait_seconds)


@mcp_tool(read_only=True)
def get_messages(
    agent_id: UUID,
    chat_id: ChatId = MAIN_THREAD_ID,
    after_message_id: UUID | None = None,
    limit: Annotated[int, Field(ge=1, le=MESSAGE_PAGE_LIMIT)] = MESSAGE_PAGE_LIMIT,
) -> WebChatMessages:
    """Read the messages of one of your Web Chats with an Agent, oldest first, optionally only those after a message."""
    return WebChatMessages(
        messages=service(WebChatService).list_messages(
            agent_id, current_context(), chat_id, after_id=after_message_id, limit=limit
        )
    )


@mcp_tool(read_only=True)
def list_chats(
    agent_id: UUID,
    limit: Annotated[int, Field(ge=1, le=THREAD_PAGE_LIMIT)] = THREAD_PAGE_LIMIT,
) -> WebChatChats:
    """List your Web Chats with an Agent, most recent first."""
    return WebChatChats(chats=service(WebChatService).list_threads(agent_id, current_context(), limit=limit))


@mcp_tool(read_only=False)
def stop_generation(agent_id: UUID, chat_id: ChatId) -> str:
    """Ask the Agent to stop working on its current reply in a Web Chat. Does nothing if it is not replying."""
    service(WebChatService).stop_generation(agent_id, chat_id, current_context())
    return "Stop requested."
