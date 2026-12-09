"""The Agent's side of Slack Links, authenticated by its ingest key."""

from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi_injector import Injected

from api.domains.agents.models import Agent
from api.domains.ingest.service import authenticated_agent
from api.domains.slack_links.models import SlackCommandReply, SlackLinkAsk, SlackLinkCommand
from api.domains.slack_links.service import SlackLinkService

agent_slack_link_router = APIRouter(prefix="/agents", tags=["agent-slack-links"])


@agent_slack_link_router.post("/{agent_id}/slack-links/requests", response_model=SlackCommandReply)
def request_slack_link(
    agent: Annotated[Agent, Depends(authenticated_agent)],
    data: SlackLinkCommand,
    service: Annotated[SlackLinkService, Injected(SlackLinkService)],
):
    """`/agentbarn link` in this Agent's Slack app: Agent Barn sends that Slack user a link, in their DMs."""
    return service.request_link(agent, data)


@agent_slack_link_router.post("/{agent_id}/slack-links/asks", response_model=SlackCommandReply)
def ask_slack_link(
    agent: Annotated[Agent, Depends(authenticated_agent)],
    data: SlackLinkAsk,
    service: Annotated[SlackLinkService, Injected(SlackLinkService)],
):
    """The person this Agent is answering in Slack asked it to link their account: Agent Barn sends them a link."""
    return service.ask_link(agent, data)
