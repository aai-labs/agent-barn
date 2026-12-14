"""The Agent's side of Custom API connections, authenticated by its ingest key."""

from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi_injector import Injected

from api.domains.agents.models import Agent
from api.domains.custom_api.models import CustomApiSyncRead
from api.domains.custom_api.service import CustomApiService
from api.domains.ingest.service import authenticated_agent

agent_custom_api_router = APIRouter(prefix="/agents", tags=["agent-custom-api"])


@agent_custom_api_router.post("/{agent_id}/custom-api/sync", response_model=CustomApiSyncRead)
def sync_connections(
    agent: Annotated[Agent, Depends(authenticated_agent)],
    service: Annotated[CustomApiService, Injected(CustomApiService)],
):
    """Connections saved while the Agent runs: their profiles and fresh gateway tokens, never credentials."""
    return service.sync(agent)
