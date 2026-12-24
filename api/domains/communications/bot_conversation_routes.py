"""The Agent's own bot conversation route, served by the ingest app and authenticated by the Agent's ingest key.

The Agent always comes from the key, never from the request.
"""

from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi_injector import Injected

from api.domains.agents.models import Agent
from api.domains.communications.bot_conversation import (
    BotConversationCheckRead,
    BotConversationCheckRequest,
    BotConversationCheckService,
)
from api.domains.ingest.service import authenticated_agent

bot_conversation_router = APIRouter(prefix="/agents", tags=["bot-conversation"])


@bot_conversation_router.post("/{agent_id}/bot-conversation/check", response_model=BotConversationCheckRead)
def check_bot_conversation(
    agent: Annotated[Agent, Depends(authenticated_agent)],
    data: BotConversationCheckRequest,
    service: Annotated[BotConversationCheckService, Injected(BotConversationCheckService)],
):
    """Whether the Agent's conversation with other bots is still useful."""
    return service.check(agent, data)
