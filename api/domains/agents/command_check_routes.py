"""The Agent's own command check, served by the ingest app and authenticated by the Agent's ingest key.

The Agent always comes from the key, never from the request.
"""

from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi_injector import Injected

from api.domains.agents.command_check import CommandCheckRead, CommandCheckRequest, CommandCheckService
from api.domains.agents.models import Agent
from api.domains.ingest.service import authenticated_agent

command_check_router = APIRouter(prefix="/agents", tags=["command-check"])


@command_check_router.post("/{agent_id}/command-check", response_model=CommandCheckRead)
def check_command(
    agent: Annotated[Agent, Depends(authenticated_agent)],
    data: CommandCheckRequest,
    service: Annotated[CommandCheckService, Injected(CommandCheckService)],
):
    """Whether a command the Agent wants to run may run, needs a person, or is refused."""
    return service.check(agent.id, data)
