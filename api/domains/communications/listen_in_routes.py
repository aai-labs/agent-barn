"""The Agent's own listen-in routes, served by the ingest app and authenticated by the Agent's ingest key.

The Agent always comes from the key, never from the request.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response, status
from fastapi_injector import Injected

from api.domains.agents.models import Agent
from api.domains.communications.listen_in import ListenInScreenRead, ListenInScreenRequest, ListenInScreenService
from api.domains.communications.listen_in_posts import (
    ListenInPostCreate,
    ListenInPostDecisionRead,
    ListenInPostService,
)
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


@listen_in_router.post("/{agent_id}/listen-in/posts", response_model=ListenInPostDecisionRead)
def request_room_post(
    agent: Annotated[Agent, Depends(authenticated_agent)],
    data: ListenInPostCreate,
    service: Annotated[ListenInPostService, Injected(ListenInPostService)],
):
    """Record the Agent's post in a Listen-in channel, or return other Agents' posts it should read first."""
    return service.request(agent, data)


@listen_in_router.delete("/{agent_id}/listen-in/posts/{post_id}", status_code=status.HTTP_204_NO_CONTENT)
def release_room_post(
    agent: Annotated[Agent, Depends(authenticated_agent)],
    post_id: UUID,
    service: Annotated[ListenInPostService, Injected(ListenInPostService)],
):
    """Forget a post that could not be sent, so it doesn't keep other Agents silent."""
    service.release(agent, post_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
