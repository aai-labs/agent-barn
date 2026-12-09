from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Response, status
from fastapi_injector import Injected

from api.domains.agent_sizes.models import AgentSizeChoice
from api.domains.agent_storage_sizes.models import AgentStorageSizeChoice
from api.domains.agents.models import PlatformAgentRead
from api.domains.agents.platform_service import PlatformAgentService
from api.domains.agents.storage_move import StorageMoveService
from api.domains.auth.models import CurrentUserContext
from api.domains.auth.utils import require_platform_admin
from api.infrastructure.shared.models import PaginatedItems

# Platform Oversight surface: no Active Organization is resolved, and the organization
# filter narrows the list rather than naming a scope the caller belongs to.
platform_agents_router = APIRouter(prefix="/platform/agents", tags=["platform-agents"])


@platform_agents_router.get("", response_model=PaginatedItems[PlatformAgentRead])
def list_platform_agents(
    context: Annotated[CurrentUserContext, Depends(require_platform_admin())],
    service: Annotated[PlatformAgentService, Injected(PlatformAgentService)],
    organization_id: Annotated[UUID | None, Query()] = None,
    search: Annotated[str | None, Query(max_length=200)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 50,
):
    """Every live Agent, ordered by Organization name, then Agent name."""
    return service.list_agents(organization_id=organization_id, search=search, page=page, page_size=page_size)


@platform_agents_router.put("/{agent_id}/agent-size", response_model=PlatformAgentRead)
def set_platform_agent_size(
    agent_id: UUID,
    choice: AgentSizeChoice,
    context: Annotated[CurrentUserContext, Depends(require_platform_admin())],
    service: Annotated[PlatformAgentService, Injected(PlatformAgentService)],
):
    """Override one Agent's size, locking it for its Organization, or null to clear the override.

    The Agent is not restarted: it starts on the size next time, and `pending_size` says so
    until then.
    """
    return service.set_agent_size(agent_id, choice.agent_size_id, context)


@platform_agents_router.put(
    "/{agent_id}/agent-storage-size",
    response_model=PlatformAgentRead,
    responses={
        status.HTTP_202_ACCEPTED: {"model": PlatformAgentRead, "description": "The Agent's files are being moved."}
    },
)
def set_platform_agent_storage_size(
    agent_id: UUID,
    choice: AgentStorageSizeChoice,
    response: Response,
    background_tasks: BackgroundTasks,
    context: Annotated[CurrentUserContext, Depends(require_platform_admin())],
    service: Annotated[PlatformAgentService, Injected(PlatformAgentService)],
    storage_moves: Annotated[StorageMoveService, Injected(StorageMoveService)],
):
    """Override one Agent's storage size, locking it for its Organization, or null to clear it.

    A size smaller than the Agent's volume moves its files, as the Organization's own choice
    does: refused without `move_data` (409, STORAGE_MOVE_REQUIRED), scheduled with it (202).
    """
    moves: list[bool] = []

    def schedule(*args) -> None:
        moves.append(True)
        background_tasks.add_task(storage_moves.run, *args)

    read = service.set_agent_storage_size(
        agent_id, choice.agent_storage_size_id, context, move_data=choice.move_data, schedule_move=schedule
    )
    if moves:
        response.status_code = status.HTTP_202_ACCEPTED
    return read


@platform_agents_router.post(
    "/{agent_id}/storage-move/finish", response_model=PlatformAgentRead, status_code=status.HTTP_202_ACCEPTED
)
def finish_platform_storage_move(
    agent_id: UUID,
    background_tasks: BackgroundTasks,
    context: Annotated[CurrentUserContext, Depends(require_platform_admin())],
    service: Annotated[PlatformAgentService, Injected(PlatformAgentService)],
    storage_moves: Annotated[StorageMoveService, Injected(StorageMoveService)],
):
    """Carry any Agent's interrupted storage move on from where it stopped."""
    return service.finish_storage_move(
        agent_id, context, lambda *args: background_tasks.add_task(storage_moves.run, *args)
    )


@platform_agents_router.post("/{agent_id}/restart", response_model=PlatformAgentRead)
def restart_platform_agent(
    agent_id: UUID,
    context: Annotated[CurrentUserContext, Depends(require_platform_admin())],
    service: Annotated[PlatformAgentService, Injected(PlatformAgentService)],
):
    """Restart any Agent, starting it on its current size; one that is not running is started.

    A failed start answers with the same provisioning error body as the Organization's own.
    """
    return service.restart_agent(agent_id, context)
