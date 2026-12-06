"""Agent-facing chat grant route. The Agent comes from its key, never from the request body."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi_injector import Injected

from api.domains.agents.models import Agent
from api.domains.chat_grants.contract import ChatGrantRejected
from api.domains.chat_grants.models import ChatGrantRead, ChatGrantRequest
from api.domains.chat_grants.service import ChatGrantService
from api.domains.ingest.service import authenticated_agent

agent_chat_grant_router = APIRouter(prefix="/agents", tags=["agent-chat-grants"])


@agent_chat_grant_router.post("/{agent_id}/chat-grants", response_model=ChatGrantRead)
def issue_chat_grant(
    agent: Annotated[Agent, Depends(authenticated_agent)],
    data: ChatGrantRequest,
    service: Annotated[ChatGrantService, Injected(ChatGrantService)],
):
    """A short-lived grant to act for the Member who just messaged this Agent in a conversation."""
    try:
        return service.issue(agent, data)
    except ChatGrantRejected as error:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(error)) from None
