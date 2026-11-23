"""The Agent's side of Slack Links, authenticated by its ingest key."""

from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi_injector import Injected

from api.domains.agents.models import Agent
from api.domains.ingest.service import authenticated_agent
from api.domains.slack_links.models import SlackLinkCodeMessage, SlackLinkResult
from api.domains.slack_links.service import SlackLinkService

agent_slack_link_router = APIRouter(prefix="/agents", tags=["agent-slack-links"])


@agent_slack_link_router.post("/{agent_id}/slack-links", response_model=SlackLinkResult)
def link_from_slack_message(
    agent: Annotated[Agent, Depends(authenticated_agent)],
    data: SlackLinkCodeMessage,
    service: Annotated[SlackLinkService, Injected(SlackLinkService)],
):
    """Link whoever sent a link code to this Agent's Slack bot; Agent Barn reads the message from Slack itself."""
    return service.spend_code(agent, data)
