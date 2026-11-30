from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, status
from fastapi_injector import Injected

from api.domains.agent_storage_sizes.models import (
    AgentStorageEnforcementRead,
    AgentStorageSizeCreate,
    AgentStorageSizeRead,
    AgentStorageSizeUpdate,
    OrganizationAgentStorageSizesRead,
    OrganizationAgentStorageSizesUpdate,
)
from api.domains.agent_storage_sizes.service import AgentStorageSizeService, OrganizationAgentStorageSizeService
from api.domains.auth.models import CurrentUserContext
from api.domains.auth.utils import get_current_user, require_platform_admin
from api.domains.organizations.models import PlatformOrganizationRead

# Platform Resource: no Active Organization is resolved.
platform_agent_storage_sizes_router = APIRouter(
    prefix="/platform/agent-storage-sizes", tags=["platform-agent-storage-sizes"]
)
platform_organization_agent_storage_sizes_router = APIRouter(
    prefix="/platform/organizations/{organization_id}/agent-storage-sizes", tags=["platform-organizations"]
)
organization_agent_storage_sizes_router = APIRouter(
    prefix="/organizations/{organization_id}/agent-storage-sizes", tags=["organizations"]
)


@platform_agent_storage_sizes_router.get("", response_model=list[AgentStorageSizeRead])
def list_agent_storage_sizes(
    context: Annotated[CurrentUserContext, Depends(require_platform_admin())],
    service: Annotated[AgentStorageSizeService, Injected(AgentStorageSizeService)],
    organization_id: UUID | None = None,
):
    """The catalog. With `organization_id`, the Agent counts are that Organization's."""
    return service.list_sizes(organization_id)


@platform_agent_storage_sizes_router.get("/enforcement", response_model=AgentStorageEnforcementRead)
def get_agent_storage_enforcement(
    context: Annotated[CurrentUserContext, Depends(require_platform_admin())],
    service: Annotated[AgentStorageSizeService, Injected(AgentStorageSizeService)],
):
    """Whether the platform's storage holds each Agent to its size, so the catalog can warn."""
    return service.enforcement()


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


@platform_organization_agent_storage_sizes_router.put("", response_model=PlatformOrganizationRead)
def set_organization_agent_storage_sizes(
    organization_id: UUID,
    data: OrganizationAgentStorageSizesUpdate,
    context: Annotated[CurrentUserContext, Depends(require_platform_admin())],
    service: Annotated[OrganizationAgentStorageSizeService, Injected(OrganizationAgentStorageSizeService)],
):
    """Set the storage sizes an Organization may choose beyond the default. Empty: it cannot choose."""
    return service.set_allowed(organization_id, data.agent_storage_size_ids, context)


@organization_agent_storage_sizes_router.get("", response_model=OrganizationAgentStorageSizesRead)
def get_organization_agent_storage_sizes(
    organization_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[OrganizationAgentStorageSizeService, Injected(OrganizationAgentStorageSizeService)],
):
    """The storage sizes this Organization's Agents may be given, the default first."""
    return service.get_choosable(organization_id, context)
