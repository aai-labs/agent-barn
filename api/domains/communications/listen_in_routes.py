"""The Agent's own listen-in routes, served by the ingest app and authenticated by the Agent's ingest key.

The Agent always comes from the key, never from the request.
"""

from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi_injector import Injected

from api.domains.agents.models import Agent
from api.domains.communications.listen_in import ListenInScreenRead, ListenInScreenRequest, ListenInScreenService
from api.domains.ingest.service import authenticated_agent

listen_in_router = APIRouter(prefix="/agents", tags=["listen-in"])


@listen_in_router.post("/{agent_id}/listen-in/screen", response_model=ListenInScreenRead)
def screen_room_message(
    agent: Annotated[Agent, Depends(authenticated_agent)],
    data: ListenInScreenRequest,
    service: Annotated[ListenInScreenService, Injected(ListenInScreenService)],
):
    """Whether the Agent should take a turn on an unaddressed message in a Listen-in channel."""
    return service.screen(agent, data)
