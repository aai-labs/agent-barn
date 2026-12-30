from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from fastapi_injector import Injected

from api.domains.auth.models import CurrentUserContext
from api.domains.auth.utils import get_current_user
from api.domains.egress.models import DestinationsRead, NetworkAccessRead, NetworkAccessUpdate
from api.domains.egress.service import EgressService

egress_router = APIRouter(prefix="/organizations/{organization_id}/network-access", tags=["network-access"])


@egress_router.get("", response_model=NetworkAccessRead)
def get_network_access(
    organization_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[EgressService, Injected(EgressService)],
):
    """The Organization's network access mode, and the running Agents that started in another one."""
    return service.get_network_access(organization_id, context)


@egress_router.put("", response_model=NetworkAccessRead)
def update_network_access(
    organization_id: UUID,
    data: NetworkAccessUpdate,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[EgressService, Injected(EgressService)],
):
    """Change the network access mode. Each Agent follows it from its next start."""
    return service.update_network_access(organization_id, data, context)


@egress_router.get("/destinations", response_model=DestinationsRead)
def list_network_destinations(
    organization_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[EgressService, Injected(EgressService)],
):
    """Where the Organization's Agents connected in the last 30 days, most recent first."""
    return service.list_destinations(organization_id, context)
