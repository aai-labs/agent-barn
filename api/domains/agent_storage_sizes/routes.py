from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, status
from fastapi_injector import Injected

from api.domains.agent_storage_sizes.models import (
    AgentStorageSizeCreate,
    AgentStorageSizeRead,
    AgentStorageSizeUpdate,
)
from api.domains.agent_storage_sizes.service import AgentStorageSizeService
from api.domains.auth.models import CurrentUserContext
from api.domains.auth.utils import require_platform_admin

# Platform Resource: no Active Organization is resolved.
platform_agent_storage_sizes_router = APIRouter(
    prefix="/platform/agent-storage-sizes", tags=["platform-agent-storage-sizes"]
)


@platform_agent_storage_sizes_router.get("", response_model=list[AgentStorageSizeRead])
def list_agent_storage_sizes(
    context: Annotated[CurrentUserContext, Depends(require_platform_admin())],
    service: Annotated[AgentStorageSizeService, Injected(AgentStorageSizeService)],
):
    return service.list_sizes()


@platform_agent_storage_sizes_router.post("", response_model=AgentStorageSizeRead, status_code=status.HTTP_201_CREATED)
def create_agent_storage_size(
    data: AgentStorageSizeCreate,
    context: Annotated[CurrentUserContext, Depends(require_platform_admin())],
    service: Annotated[AgentStorageSizeService, Injected(AgentStorageSizeService)],
):
    return service.create_size(data, context)


@platform_agent_storage_sizes_router.patch("/{size_id}", response_model=AgentStorageSizeRead)
def update_agent_storage_size(
    size_id: UUID,
    data: AgentStorageSizeUpdate,
    context: Annotated[CurrentUserContext, Depends(require_platform_admin())],
    service: Annotated[AgentStorageSizeService, Injected(AgentStorageSizeService)],
):
    return service.update_size(size_id, data, context)


@platform_agent_storage_sizes_router.delete("/{size_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_agent_storage_size(
    size_id: UUID,
    context: Annotated[CurrentUserContext, Depends(require_platform_admin())],
    service: Annotated[AgentStorageSizeService, Injected(AgentStorageSizeService)],
):
    service.delete_size(size_id, context)
