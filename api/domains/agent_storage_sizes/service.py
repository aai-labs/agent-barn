from collections.abc import Mapping
from dataclasses import dataclass
from uuid import UUID

from fastapi import HTTPException, status
from injector import inject, singleton
from sqlalchemy.exc import IntegrityError

from api.core.config import Config
from api.domains.agent_storage_sizes.lookup import AgentStorageSizeLookupService, to_option
from api.domains.agent_storage_sizes.models import (
    AgentStorageEnforcementRead,
    AgentStorageSize,
    AgentStorageSizeCreate,
    AgentStorageSizeRead,
    AgentStorageSizeUpdate,
    OrganizationAgentStorageSizesRead,
)
from api.domains.agent_storage_sizes.repository import (
    Actor,
    AgentStorageSizeInUse,
    AgentStorageSizeIsDefault,
    AgentStorageSizeRepository,
    AgentStorageSizesNotAllowable,
)
from api.domains.auth.models import CurrentUserContext
from api.domains.events import EventDeliveryDispatcher, resolve_actor_identity
from api.domains.organizations.models import PlatformOrganizationRead
from api.domains.organizations.repository import OrganizationRepository
from api.domains.rbac.catalog import PermissionKey
from api.domains.rbac.policy import PermissionPolicy


def to_read(size: AgentStorageSize, agent_counts: Mapping[UUID | None, int]) -> AgentStorageSizeRead:
    return AgentStorageSizeRead.model_validate(size, from_attributes=True).model_copy(
        update={
            "agent_count": agent_counts.get(size.id, 0),
            "following_agent_count": agent_counts.get(None, 0) if size.is_default else 0,
        }
    )


_DEFAULT_NOT_DELETABLE = "The default storage size can't be deleted. Make another size the default first."


def _conflict(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)


def _not_found() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Storage size not found")


@inject
@singleton
@dataclass
class AgentStorageSizeService:
    """The Agent Storage Size catalog, kept by Platform Administrators.

    Authorization is the route's `require_platform_admin`: the catalog is a Platform
    Resource with no Organization-scoped equivalent. The rules that keep it usable live
    here: exactly one default, the default always enabled, and unique names.
    """

    repository: AgentStorageSizeRepository
    event_delivery_dispatcher: EventDeliveryDispatcher
    config: Config

    def enforcement(self) -> AgentStorageEnforcementRead:
        """Whether the platform's storage holds each Agent to its size: a deploy setting."""
        return AgentStorageEnforcementRead(sizes_enforced=self.config.storage_enforces_size)

    def list_sizes(self, organization_id: UUID | None = None) -> list[AgentStorageSizeRead]:
        """The catalog, with how many live Agents each size holds, in one Organization when given."""
        agent_counts = self.repository.agent_counts(organization_id)
        return [to_read(size, agent_counts) for size in self.repository.list_all()]

    def create_size(self, data: AgentStorageSizeCreate, context: CurrentUserContext) -> AgentStorageSizeRead:
        if self.repository.name_taken(data.name):
            raise _conflict(f"A storage size named {data.name!r} already exists")
        size = AgentStorageSize(**data.model_dump(), is_default=False)
        try:
            result = self.repository.create_with_event(size, actor=_actor(context))
        except IntegrityError:
            raise _conflict(f"A storage size named {data.name!r} already exists") from None
        self.event_delivery_dispatcher.enqueue_immediate(result.delivery_ids)
        return to_read(result.size, {})

    def update_size(
        self, size_id: UUID, data: AgentStorageSizeUpdate, context: CurrentUserContext
    ) -> AgentStorageSizeRead:
        changes = data.model_dump(exclude_unset=True)
        if any(value is None for value in changes.values()):
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Fields cannot be null")
        size = self.repository.get(size_id)
        if size is None:
            raise _not_found()

        enabled = changes.get("enabled", size.enabled)
        if "name" in changes and self.repository.name_taken(changes["name"], excluding=size_id):
            raise _conflict(f"A storage size named {changes['name']!r} already exists")
        if size.is_default and enabled is False:
            raise _conflict("The default storage size can't be disabled. Make another size the default first.")
        if changes.get("is_default") and not enabled:
            raise _conflict("Enable the storage size before making it the default.")

        try:
            result = self.repository.update_with_events(size_id, changes, actor=_actor(context))
        except IntegrityError:
            # Another administrator's save got there first: a clashing name, or a default
            # that changed underneath this one.
            raise _conflict("The catalog changed while saving. Reload and try again.") from None
        if result is None:
            raise _not_found()
        self.event_delivery_dispatcher.enqueue_immediate(result.delivery_ids)
        return to_read(result.size, self.repository.agent_counts())

    def delete_size(self, size_id: UUID, context: CurrentUserContext) -> None:
        size = self.repository.get(size_id)
        if size is None:
            raise _not_found()
        if size.is_default:
            raise _conflict(_DEFAULT_NOT_DELETABLE)
        try:
            result = self.repository.delete_with_event(size_id, actor=_actor(context))
        except AgentStorageSizeIsDefault:
            raise _conflict(_DEFAULT_NOT_DELETABLE) from None
        except AgentStorageSizeInUse:
            raise _conflict(
                "Agents are on this storage size. Disable it instead, so it can't be chosen again."
            ) from None
        if result is None:
            raise _not_found()
        self.event_delivery_dispatcher.enqueue_immediate(result.delivery_ids)


@inject
@singleton
@dataclass
class OrganizationAgentStorageSizeService:
    """Which storage sizes an Organization's Agents may be given.

    The platform decides the allowed set; any member may read what it can choose, so the
    hire form and the Agent page can offer it. Choosing a size for an Agent is the Agents
    domain's, under agent.size.manage.
    """

    repository: AgentStorageSizeRepository
    lookup: AgentStorageSizeLookupService
    organization_repository: OrganizationRepository
    permission_policy: PermissionPolicy
    event_delivery_dispatcher: EventDeliveryDispatcher
    config: Config

    def get_choosable(self, organization_id: UUID, context: CurrentUserContext) -> OrganizationAgentStorageSizesRead:
        self.permission_policy.require_organization(
            context,
            organization_id,
            PermissionKey.ORGANIZATION_READ,
            detail="You don't have permission for this organization.",
        )
        sizes = self.lookup.choosable(organization_id)
        return OrganizationAgentStorageSizesRead(
            can_choose=len(sizes) > 1,
            sizes=[to_option(size) for size in sizes],
            sizes_enforced=self.config.storage_enforces_size,
        )

    def set_allowed(
        self, organization_id: UUID, size_ids: list[UUID], context: CurrentUserContext
    ) -> PlatformOrganizationRead:
        """Replace the storage sizes an Organization may choose beyond the default.

        Platform-administered, like Agent Sizes: a bigger volume spends shared disk, so an
        Organization cannot grant itself one. Withdrawing a size leaves the Agents already
        on it where they are; it only stops it being chosen again.
        """
        try:
            delivery_ids = self.repository.set_allowed_with_event(
                organization_id,
                set(size_ids),
                actor=resolve_actor_identity(context, organization_id),
                actor_display=context.user.full_name or context.user.email,
            )
        except AgentStorageSizesNotAllowable:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Only enabled storage sizes in the catalog can be allowed.",
            ) from None
        if delivery_ids is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=f"Organization {organization_id} not found"
            )
        self.event_delivery_dispatcher.enqueue_immediate(delivery_ids)
        organization = self.organization_repository.get_platform_read(organization_id)
        if organization is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=f"Organization {organization_id} not found"
            )
        return organization


def _actor(context: CurrentUserContext) -> Actor:
    return Actor(user_id=context.user.id, display=context.user.full_name or context.user.email)
