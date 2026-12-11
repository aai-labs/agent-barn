from dataclasses import dataclass
from uuid import UUID

from fastapi import HTTPException, status
from injector import inject, singleton

from api.domains.agent_sizes.lookup import AgentSizeCatalog, AgentSizeLookupService, to_option
from api.domains.agent_sizes.models import size_is_pending
from api.domains.agent_storage_sizes.lookup import AgentStorageSizeCatalog, AgentStorageSizeLookupService
from api.domains.agent_storage_sizes.lookup import to_option as to_storage_option
from api.domains.agents.exceptions import StorageMoveRequired, refuse_during_storage_move, refuse_on_bot
from api.domains.agents.models import PlatformAgentRead, PlatformAgentRow, PlatformBotRead, storage_move_read
from api.domains.agents.repository import (
    AgentRepository,
    AgentSizeUnavailable,
    AgentStorageSizeTooSmall,
    AgentStorageSizeUnavailable,
)
from api.domains.agents.service import AgentService, ScheduleStorageMove
from api.domains.agents.storage_capacity import move_limit_bytes
from api.domains.auth.models import CurrentUserContext
from api.domains.events import EventDeliveryDispatcher, resolve_actor_identity
from api.infrastructure.shared.models import PaginatedItems, Pagination


def _not_found(agent_id: UUID) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Agent {agent_id} not found")


def _size_unavailable() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="Only an enabled size in the catalog can be set.",
    )


def _storage_size_unavailable() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="Only an enabled storage size in the catalog can be set.",
    )


@inject
@singleton
@dataclass
class PlatformAgentService:
    """Every Agent on the platform, and a Platform Administrator's override of one's size.

    Authorization is the routes' `require_platform_admin`; no Membership is checked. Reads
    are Platform Oversight Data (identity, lifecycle, size). A Platform Administrator makes
    two writes on an Organization's Agent: the size override, which never starts or stops
    it, and a restart, which applies that size (or recovers the Agent) on any Agent. See
    docs/adr/2026-10-22-platform-administrators-set-an-agents-size.md.
    """

    repository: AgentRepository
    agent_sizes: AgentSizeLookupService
    agent_storage_sizes: AgentStorageSizeLookupService
    event_delivery_dispatcher: EventDeliveryDispatcher
    agents: AgentService

    def list_agents(
        self,
        *,
        organization_id: UUID | None,
        search: str | None,
        page: int,
        page_size: int,
    ) -> PaginatedItems[PlatformAgentRead]:
        rows, total = self.repository.find_platform_agents(
            organization_id=organization_id,
            search=search.strip() if search else None,
            pagination=Pagination(page=page, size=page_size),
        )
        catalog = self.agent_sizes.catalog()
        storage_catalog = self.agent_storage_sizes.catalog()
        bots: dict[UUID, list[PlatformBotRead]] = {}
        for bot in self.repository.find_platform_bots([row.id for row in rows]):
            bots.setdefault(bot.parent_agent_id, []).append(
                PlatformBotRead(id=bot.id, name=bot.name, status=bot.status)
            )
        items = []
        for row in rows:
            item = _to_read(row, catalog, storage_catalog)
            item.bots = bots.get(row.id, [])
            items.append(item)
        return PaginatedItems(page=page, page_size=page_size, total=total, items=items)

    def set_agent_size(
        self, agent_id: UUID, agent_size_id: UUID | None, context: CurrentUserContext
    ) -> PlatformAgentRead:
        """Give one Agent a size, or None to clear the override.

        Any enabled size in the catalog, whether or not the Agent's Organization may choose
        it. Setting one locks the size for the Organization; clearing puts the Agent back on
        the default and unlocks it. Holds the Agent's lifecycle lock, as the Organization's
        own choice does, so it cannot interleave with a start or stop.
        """
        row = self.repository.get_platform_agent(agent_id)
        if row is None:
            raise _not_found(agent_id)
        agent = self.repository.get_by_id(agent_id)
        if agent is None:
            raise _not_found(agent_id)
        refuse_on_bot(agent)
        unchanged = row.agent_size_id == agent_size_id and row.agent_size_set_by_platform == (agent_size_id is not None)
        if unchanged:
            # Before the size rules, so re-sending a size since disabled is the no-op it is.
            return self._read(row)
        if agent_size_id is not None:
            size = self.agent_sizes.catalog().sizes.get(agent_size_id)
            if size is None or not size.enabled:
                raise _size_unavailable()

        with self.repository.lifecycle_lock(agent.id) as acquired:
            if not acquired:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Agent {agent.id} has a lifecycle operation already in progress",
                )
            try:
                result = self.repository.set_agent_size_with_event(
                    agent,
                    agent_size_id,
                    actor=resolve_actor_identity(context, agent.organization_id),
                    actor_display=context.user.full_name or context.user.email,
                    by_platform=True,
                )
            except AgentSizeUnavailable:
                raise _size_unavailable() from None
        if result is None:
            # Deleted between the read and the write.
            raise _not_found(agent_id)
        self.event_delivery_dispatcher.enqueue_immediate(result.delivery_ids)
        updated = self.repository.get_platform_agent(agent_id)
        if updated is None:
            raise _not_found(agent_id)
        return self._read(updated)

    def set_agent_storage_size(
        self,
        agent_id: UUID,
        agent_storage_size_id: UUID | None,
        context: CurrentUserContext,
        *,
        move_data: bool = False,
        schedule_move: ScheduleStorageMove | None = None,
    ) -> PlatformAgentRead:
        """Give one Agent a storage size, or None to clear the override.

        As `set_agent_size`: any enabled size, locking it for the Organization; clearing puts
        the Agent back on the default and unlocks it. A size smaller than the Agent's volume
        moves its files, as `AgentService.set_agent_storage_size` does: only with `move_data`,
        and the override is set once the move has succeeded.
        """
        row = self.repository.get_platform_agent(agent_id)
        if row is None:
            raise _not_found(agent_id)
        agent = self.repository.get_by_id(agent_id)
        if agent is None:
            raise _not_found(agent_id)
        refuse_on_bot(agent)
        refuse_during_storage_move(agent)
        set_by_platform = agent_storage_size_id is not None
        if (
            row.agent_storage_size_id == agent_storage_size_id
            and row.agent_storage_size_set_by_platform == set_by_platform
        ):
            return self._read(row)
        if agent_storage_size_id is not None:
            size = self.agent_storage_sizes.catalog().sizes.get(agent_storage_size_id)
            if size is None or not size.enabled:
                raise _storage_size_unavailable()

        with self.repository.lifecycle_lock(agent.id) as acquired:
            if not acquired:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Agent {agent.id} has a lifecycle operation already in progress",
                )
            try:
                result = self.repository.set_agent_storage_size_with_event(
                    agent,
                    agent_storage_size_id,
                    actor=resolve_actor_identity(context, agent.organization_id),
                    actor_display=context.user.full_name or context.user.email,
                    by_platform=True,
                )
            except AgentStorageSizeUnavailable:
                raise _storage_size_unavailable() from None
            except AgentStorageSizeTooSmall as error:
                too_small = error
            else:
                too_small = None
        if too_small is not None:
            if not move_data or schedule_move is None:
                raise StorageMoveRequired(
                    too_small.provisioned_storage_bytes,
                    self.agents.last_storage_content_measurement(agent.id),
                    move_limit_bytes(too_small.requested_storage_bytes),
                )
            self.agents.request_storage_move(
                agent.id,
                agent_storage_size_id,
                actor=resolve_actor_identity(context, agent.organization_id),
                actor_display=context.user.full_name or context.user.email,
                by_platform=True,
                schedule_move=schedule_move,
            )
            return self._read_or_not_found(agent_id)
        if result is None:
            raise _not_found(agent_id)
        self.event_delivery_dispatcher.enqueue_immediate(result.delivery_ids)
        updated = self.repository.get_platform_agent(agent_id)
        if updated is None:
            raise _not_found(agent_id)
        return self._read(updated)

    def finish_storage_move(
        self, agent_id: UUID, context: CurrentUserContext, schedule_move: ScheduleStorageMove
    ) -> PlatformAgentRead:
        """Carry any Agent's interrupted storage move on from where it stopped."""
        agent = self.repository.get_by_id(agent_id)
        if agent is None or agent.deleted_at is not None:
            raise _not_found(agent_id)
        refuse_on_bot(agent)
        self.agents.resume_storage_move(
            agent.id,
            actor=resolve_actor_identity(context, agent.organization_id),
            actor_display=context.user.full_name or context.user.email,
            schedule_move=schedule_move,
        )
        return self._read_or_not_found(agent_id)

    def _read_or_not_found(self, agent_id: UUID) -> PlatformAgentRead:
        row = self.repository.get_platform_agent(agent_id)
        if row is None:
            raise _not_found(agent_id)
        return self._read(row)

    def restart_agent(self, agent_id: UUID, context: CurrentUserContext) -> PlatformAgentRead:
        """Restart any Agent, or start one that is not running; see AgentService."""
        self.agents.restart_agent_for_platform(agent_id, context)
        row = self.repository.get_platform_agent(agent_id)
        if row is None:
            raise _not_found(agent_id)
        return self._read(row)

    def _read(self, row: PlatformAgentRow) -> PlatformAgentRead:
        return _to_read(row, self.agent_sizes.catalog(), self.agent_storage_sizes.catalog())


def _to_read(
    row: PlatformAgentRow, catalog: AgentSizeCatalog, storage_catalog: AgentStorageSizeCatalog
) -> PlatformAgentRead:
    size = catalog.resolve(row.agent_size_id)
    return PlatformAgentRead(
        id=row.id,
        name=row.name,
        status=row.status,
        agent_type=row.agent_type,
        created_at=row.created_at,
        organization_id=row.organization_id,
        organization_name=row.organization_name,
        agent_size_id=row.agent_size_id,
        agent_size=to_option(size),
        agent_size_set_by_platform=row.agent_size_set_by_platform,
        pending_size=size_is_pending(row.running_resources, size),
        agent_storage_size_id=row.agent_storage_size_id,
        agent_storage_size=to_storage_option(storage_catalog.resolve(row.agent_storage_size_id)),
        agent_storage_size_set_by_platform=row.agent_storage_size_set_by_platform,
        provisioned_storage_bytes=row.provisioned_storage_bytes,
        storage_move=storage_move_read(
            step=row.storage_move_step,
            heartbeat_at=row.storage_move_heartbeat_at,
            outcome=row.storage_move_outcome,
            target_storage_size=(
                to_storage_option(storage_catalog.resolve(row.storage_move_target_size_id))
                if row.storage_move_step is not None
                else None
            ),
            restore_point_id=row.storage_move_restore_point_id,
            failure_reason=row.storage_move_failure_reason,
        ),
    )
