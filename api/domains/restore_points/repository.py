from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

from injector import inject, singleton
from sqlalchemy import ColumnElement, and_, case, func, or_, update
from sqlmodel import Session, col, select

from api.domains.agents.models import (
    Agent,
    AgentRestorePoint,
    AgentStatus,
    RestorePointArchiveFormat,
    RestorePointOrigin,
    RestorePointStatus,
    RestorePointStorage,
)
from api.domains.agents.repository import agent_scope_predicates
from api.domains.events.catalog import EVENT_REGISTRY
from api.domains.events.models import ActorIdentity, EventDelivery, SubjectIdentity, SubjectIdentityType
from api.domains.events.repository import OutboxMessageRepository
from api.domains.rbac.policy import AuthorizationScope
from api.domains.restore_points.models import (
    ACTIVE_CAPTURE_STATUSES,
    AGENT_VOLUME_BUSY_STATUSES,
    AUTOMATIC_BACKUP_ORIGINS,
    MANUAL_GROUP_ORIGINS,
    NON_TERMINAL_STATUSES,
    AgentRestorePointRead,
    ContentMeasurement,
    OverdueScheduledBackup,
    ScheduledBackupFailures,
)
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.infrastructure.shared.models import PaginatedItems, Pagination


def _holds_garage_archive() -> ColumnElement[bool]:
    """Rows whose archive is in Garage. A failed restore target's is: it is kept for a retry."""
    return and_(
        col(AgentRestorePoint.storage_backend) == RestorePointStorage.GARAGE,
        or_(
            col(AgentRestorePoint.status).in_(
                (RestorePointStatus.READY, RestorePointStatus.RESTORING, RestorePointStatus.DELETING)
            ),
            and_(
                col(AgentRestorePoint.status) == RestorePointStatus.FAILED,
                col(AgentRestorePoint.verified_at).is_not(None),
            ),
        ),
    )


def _archive_vouched_for() -> ColumnElement[bool]:
    """Rows at rest whose archive in Garage has not been found missing."""
    return or_(
        col(AgentRestorePoint.status) == RestorePointStatus.READY,
        and_(
            col(AgentRestorePoint.status) == RestorePointStatus.FAILED,
            col(AgentRestorePoint.verified_at).is_not(None),
        ),
    )


@dataclass
class RestorePointEventResult:
    restore_point: AgentRestorePoint
    delivery_ids: list[UUID]


@inject
@singleton
@dataclass
class RestorePointRepository:
    delegate: PostgresRepositoryDelegate
    outbox_repository: OutboxMessageRepository

    def find_by_agent(
        self,
        agent_id: UUID,
        pagination: Pagination,
        authorization_scope: AuthorizationScope,
    ) -> PaginatedItems[AgentRestorePointRead]:
        with Session(self.delegate.engine) as session:
            visibility = agent_scope_predicates(authorization_scope)
            predicates = (col(AgentRestorePoint.agent_id) == agent_id, *visibility)

            count_query = (
                select(func.count())
                .select_from(AgentRestorePoint)
                .join(Agent, col(Agent.id) == col(AgentRestorePoint.agent_id))
                .where(*predicates)
            )
            total = session.scalar(count_query) or 0

            query = (
                select(AgentRestorePoint)
                .join(Agent, col(Agent.id) == col(AgentRestorePoint.agent_id))
                .where(*predicates)
                .order_by(col(AgentRestorePoint.created_at).desc())
                .offset((pagination.page - 1) * pagination.size)
                .limit(pagination.size)
            )
            rows = list(session.exec(query).all())

        return PaginatedItems[AgentRestorePointRead](
            page=pagination.page,
            page_size=pagination.size,
            total=total,
            items=[AgentRestorePointRead.model_validate(row) for row in rows],
        )

    def get_by_id(self, restore_point_id: UUID) -> AgentRestorePoint | None:
        """The row itself, with no authorization scope.

        Callers that already hold the Agent — the orchestrator waiting on a row
        it just requested — need the row, not a scoped read.
        """
        with Session(self.delegate.engine) as session:
            return session.get(AgentRestorePoint, restore_point_id)

    def get_in_scope(
        self,
        restore_point_id: UUID,
        agent_id: UUID,
        authorization_scope: AuthorizationScope,
    ) -> AgentRestorePoint | None:
        with Session(self.delegate.engine) as session:
            query = (
                select(AgentRestorePoint)
                .join(Agent, col(Agent.id) == col(AgentRestorePoint.agent_id))
                .where(
                    col(AgentRestorePoint.id) == restore_point_id,
                    col(AgentRestorePoint.agent_id) == agent_id,
                    *agent_scope_predicates(authorization_scope),
                )
            )
            return session.exec(query).first()

    def count_manual_for_agent(self, agent_id: UUID) -> int:
        """Restore points a user took that still hold a volume."""
        return self.count_holding_a_volume(agent_id, (RestorePointOrigin.MANUAL,))

    def count_holding_a_volume(self, agent_id: UUID, origins: tuple[RestorePointOrigin, ...]) -> int:
        """Restore points of these origins that still hold a volume.

        FAILED ones released theirs when they failed, so counting them would let a run
        of failures block an Agent from ever taking another.
        """
        with Session(self.delegate.engine) as session:
            query = (
                select(func.count())
                .select_from(AgentRestorePoint)
                .where(
                    col(AgentRestorePoint.agent_id) == agent_id,
                    col(AgentRestorePoint.origin).in_(origins),
                    col(AgentRestorePoint.status) != RestorePointStatus.FAILED,
                )
            )
            return session.scalar(query) or 0

    def find_for_agent_by_origin(
        self,
        agent_id: UUID,
        origins: tuple[RestorePointOrigin, ...],
        statuses: tuple[RestorePointStatus, ...],
    ) -> list[AgentRestorePoint]:
        """Oldest first."""
        with Session(self.delegate.engine) as session:
            query = (
                select(AgentRestorePoint)
                .where(
                    col(AgentRestorePoint.agent_id) == agent_id,
                    col(AgentRestorePoint.origin).in_(origins),
                    col(AgentRestorePoint.status).in_(statuses),
                )
                .order_by(col(AgentRestorePoint.created_at))
            )
            return list(session.exec(query).all())

    def latest_content_measurement(self, agent_id: UUID) -> ContentMeasurement | None:
        """`content_bytes` of the Agent's most recently captured ready restore point that has it,
        and when it was captured."""
        with Session(self.delegate.engine) as session:
            query = (
                select(AgentRestorePoint.content_bytes, AgentRestorePoint.captured_at)
                .where(
                    col(AgentRestorePoint.agent_id) == agent_id,
                    col(AgentRestorePoint.status) == RestorePointStatus.READY,
                    col(AgentRestorePoint.content_bytes).is_not(None),
                )
                .order_by(col(AgentRestorePoint.captured_at).desc().nulls_last())
                .limit(1)
            )
            row = session.exec(query).first()
            if row is None or row[0] is None:
                return None
            return ContentMeasurement(content_bytes=row[0], measured_at=row[1])

    def find_in_flight_scheduled(self) -> list[AgentRestorePoint]:
        with Session(self.delegate.engine) as session:
            query = select(AgentRestorePoint).where(
                col(AgentRestorePoint.origin) == RestorePointOrigin.SCHEDULED,
                col(AgentRestorePoint.status).in_(NON_TERMINAL_STATUSES),
            )
            return list(session.exec(query).all())

    def find_agent_ids_due_a_snapshot(self, *, last_taken_before: datetime) -> list[UUID]:
        """Running Agents whose newest scheduled snapshot, in any status, is older than the cutoff.

        Any status, so a failed attempt waits a full interval before the next one. The
        Agents that never had one come first, then the longest waiting.
        """
        newest = (
            select(
                col(AgentRestorePoint.agent_id).label("agent_id"),
                func.max(AgentRestorePoint.created_at).label("taken_at"),
            )
            .where(col(AgentRestorePoint.origin) == RestorePointOrigin.SCHEDULED)
            .group_by(col(AgentRestorePoint.agent_id))
            .subquery()
        )
        with Session(self.delegate.engine) as session:
            query = (
                select(col(Agent.id))
                .outerjoin(newest, newest.c.agent_id == col(Agent.id))
                .where(
                    col(Agent.status) == AgentStatus.RUNNING,
                    col(Agent.deleted_at).is_(None),
                    or_(newest.c.taken_at.is_(None), newest.c.taken_at < last_taken_before),
                )
                .order_by(newest.c.taken_at.asc().nulls_first())
            )
            return list(session.exec(query).all())

    def find_scheduled_failures_since(self, since: datetime) -> list[ScheduledBackupFailures]:
        """Per running Agent, the scheduled backups that failed since `since` and since its last good one.

        Only Agents still running and not deleted, as `find_overdue_scheduled_backups` reads
        them, and only while failing: a failure older than the Agent's newest READY scheduled
        backup is over, so an Agent that has recovered is left out, and one that failed again
        since counts only the failures after it recovered. Most failures first.
        """
        newest_ready = (
            select(
                col(AgentRestorePoint.agent_id).label("agent_id"),
                func.max(AgentRestorePoint.created_at).label("taken_at"),
            )
            .where(
                col(AgentRestorePoint.origin) == RestorePointOrigin.SCHEDULED,
                col(AgentRestorePoint.status) == RestorePointStatus.READY,
            )
            .group_by(col(AgentRestorePoint.agent_id))
            .subquery()
        )
        last_failed = func.max(AgentRestorePoint.created_at)
        with Session(self.delegate.engine) as session:
            query = (
                select(col(AgentRestorePoint.agent_id), func.count(), last_failed)
                .join(Agent, col(Agent.id) == col(AgentRestorePoint.agent_id))
                .outerjoin(newest_ready, newest_ready.c.agent_id == col(AgentRestorePoint.agent_id))
                .where(
                    col(AgentRestorePoint.origin) == RestorePointOrigin.SCHEDULED,
                    col(AgentRestorePoint.status) == RestorePointStatus.FAILED,
                    col(AgentRestorePoint.created_at) >= since,
                    col(Agent.status) == AgentStatus.RUNNING,
                    col(Agent.deleted_at).is_(None),
                    or_(
                        newest_ready.c.taken_at.is_(None),
                        col(AgentRestorePoint.created_at) > newest_ready.c.taken_at,
                    ),
                )
                .group_by(col(AgentRestorePoint.agent_id))
                .order_by(func.count().desc(), last_failed.desc())
            )
            return [
                ScheduledBackupFailures(agent_id=agent_id, failures=failures, last_failed_at=last_failed_at)
                for agent_id, failures, last_failed_at in session.exec(query).all()
            ]

    def find_overdue_scheduled_backups(self, *, last_ready_before: datetime) -> list[OverdueScheduledBackup]:
        """Running Agents whose newest READY scheduled backup is older than the cutoff, or missing.

        Only READY counts, unlike `find_agent_ids_due_a_snapshot`: a failed attempt is not a
        backup. An Agent created after the cutoff has not had its turn yet, so it is left out.
        The longest without one first.
        """
        newest = (
            select(
                col(AgentRestorePoint.agent_id).label("agent_id"),
                func.max(AgentRestorePoint.created_at).label("taken_at"),
            )
            .where(
                col(AgentRestorePoint.origin) == RestorePointOrigin.SCHEDULED,
                col(AgentRestorePoint.status) == RestorePointStatus.READY,
            )
            .group_by(col(AgentRestorePoint.agent_id))
            .subquery()
        )
        with Session(self.delegate.engine) as session:
            query = (
                select(col(Agent.id), newest.c.taken_at)
                .outerjoin(newest, newest.c.agent_id == col(Agent.id))
                .where(
                    col(Agent.status) == AgentStatus.RUNNING,
                    col(Agent.deleted_at).is_(None),
                    col(Agent.created_at) < last_ready_before,
                    or_(newest.c.taken_at.is_(None), newest.c.taken_at < last_ready_before),
                )
                .order_by(newest.c.taken_at.asc().nulls_first())
            )
            return [
                OverdueScheduledBackup(agent_id=agent_id, last_backup_at=taken_at)
                for agent_id, taken_at in session.exec(query).all()
            ]

    def last_scheduled_backup_at_for_agents(self, agent_ids: list[UUID]) -> dict[UUID, datetime]:
        """When each Agent's newest READY scheduled backup was taken. Agents with none are left out."""
        if not agent_ids:
            return {}
        with Session(self.delegate.engine) as session:
            query = (
                select(col(AgentRestorePoint.agent_id), func.max(AgentRestorePoint.created_at))
                .where(
                    col(AgentRestorePoint.agent_id).in_(agent_ids),
                    col(AgentRestorePoint.origin) == RestorePointOrigin.SCHEDULED,
                    col(AgentRestorePoint.status) == RestorePointStatus.READY,
                )
                .group_by(col(AgentRestorePoint.agent_id))
            )
            return {agent_id: taken_at for agent_id, taken_at in session.exec(query).all() if taken_at is not None}

    def ready_totals_for_agents(self, agent_ids: list[UUID]) -> dict[UUID, tuple[int, int]]:
        """Per Agent, how many READY restore points it keeps and their archive bytes. Platform-wide."""
        if not agent_ids:
            return {}
        with Session(self.delegate.engine) as session:
            query = (
                select(
                    col(AgentRestorePoint.agent_id),
                    func.count(),
                    func.coalesce(func.sum(AgentRestorePoint.archive_bytes), 0),
                )
                .where(
                    col(AgentRestorePoint.agent_id).in_(agent_ids),
                    col(AgentRestorePoint.status) == RestorePointStatus.READY,
                )
                .group_by(col(AgentRestorePoint.agent_id))
            )
            return {agent_id: (count, int(total or 0)) for agent_id, count, total in session.exec(query).all()}

    def find_agent_ids_over_retention(self, *, scheduled_cap: int, manual_cap: int) -> list[UUID]:
        """Agents retention would remove a restore point from, by the rules of `enforce_retention`.

        Over a limit is not enough: a user's captures, the newest automatic backup and a
        restore point owing a replay are never removed, so an Agent over only because of
        those is left out rather than returned on every run.
        """
        ready = col(AgentRestorePoint.status) == RestorePointStatus.READY
        failed = col(AgentRestorePoint.status) == RestorePointStatus.FAILED
        removable = and_(ready, col(AgentRestorePoint.reapply_configuration).is_(False))
        scheduled = col(AgentRestorePoint.origin) == RestorePointOrigin.SCHEDULED
        manual_group = col(AgentRestorePoint.origin).in_(MANUAL_GROUP_ORIGINS)
        automatic = col(AgentRestorePoint.origin).in_(AUTOMATIC_BACKUP_ORIGINS)
        with Session(self.delegate.engine) as session:
            query = (
                select(col(AgentRestorePoint.agent_id))
                .group_by(col(AgentRestorePoint.agent_id))
                .having(
                    or_(
                        and_(
                            func.count().filter(and_(scheduled, ready)) > scheduled_cap,
                            func.count().filter(and_(scheduled, removable)) > 0,
                        ),
                        and_(
                            func.count().filter(and_(manual_group, ready)) > manual_cap,
                            func.count().filter(and_(automatic, removable)) > 1,
                        ),
                        func.count().filter(and_(scheduled, failed)) > 1,
                    )
                )
            )
            return list(session.exec(query).all())

    def mark_deleting(self, restore_point_id: UUID, *, from_statuses: tuple[RestorePointStatus, ...]) -> bool:
        """Never a row being moved into Garage: its transfer Job still reads the volume."""
        return self._conditional_update(
            restore_point_id,
            from_statuses,
            {"status": RestorePointStatus.DELETING},
            not_moving=True,
        )

    def has_active_capture(self, agent_id: UUID) -> bool:
        return self._exists_with_status(agent_id, ACTIVE_CAPTURE_STATUSES)

    def has_agent_volume_operation(self, agent_id: UUID, *, ignoring: tuple[RestorePointOrigin, ...] = ()) -> bool:
        return self._exists_with_status(agent_id, AGENT_VOLUME_BUSY_STATUSES, ignoring=ignoring)

    def find_owing_replay_for_agent(self, agent_id: UUID) -> list[AgentRestorePoint]:
        """Rows whose volume is back but whose recorded configuration is not written.

        READY only, never FAILED: a restore that did not succeed must not have its
        configuration applied. The flag outlives the status, so a process that stops
        between marking the restore done and writing the configuration leaves work
        the next read finds.
        """
        with Session(self.delegate.engine) as session:
            query = select(AgentRestorePoint).where(
                col(AgentRestorePoint.agent_id) == agent_id,
                col(AgentRestorePoint.reapply_configuration).is_(True),
                col(AgentRestorePoint.status) == RestorePointStatus.READY,
            )
            return list(session.exec(query).all())

    def claim_reconciliation_candidates(
        self,
        *,
        stale_before: datetime,
        limit: int,
        skip_locked: bool = True,
        claimed_at: datetime | None = None,
    ) -> list[AgentRestorePoint]:
        claimed_at = claimed_at or datetime.now(UTC)
        statement = (
            select(AgentRestorePoint)
            .where(
                col(AgentRestorePoint.updated_at) <= stale_before,
                or_(
                    col(AgentRestorePoint.status).in_(NON_TERMINAL_STATUSES),
                    and_(
                        col(AgentRestorePoint.status) == RestorePointStatus.READY,
                        col(AgentRestorePoint.reapply_configuration).is_(True),
                    ),
                ),
            )
            .order_by(col(AgentRestorePoint.updated_at))
            .limit(limit)
            .with_for_update(skip_locked=skip_locked)
        )
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            rows = list(session.exec(statement))
            for row in rows:
                row.updated_at = claimed_at
                session.add(row)
            session.commit()
            return rows

    def find_ready_rows_missing_volumes(self, live_pvc_names: set[str], limit: int) -> list[AgentRestorePoint]:
        with Session(self.delegate.engine) as session:
            query = (
                select(AgentRestorePoint)
                .where(
                    col(AgentRestorePoint.status) == RestorePointStatus.READY,
                    col(AgentRestorePoint.storage_backend) == RestorePointStorage.PVC,
                    col(AgentRestorePoint.pvc_name).not_in(live_pvc_names),
                )
                .order_by(col(AgentRestorePoint.created_at))
                .limit(limit)
            )
            return list(session.exec(query).all())

    def find_garage_rows_to_verify(self, limit: int) -> list[AgentRestorePoint]:
        """READY archives in Garage, the longest unchecked first."""
        with Session(self.delegate.engine) as session:
            query = (
                select(AgentRestorePoint)
                .where(
                    col(AgentRestorePoint.status) == RestorePointStatus.READY,
                    col(AgentRestorePoint.storage_backend) == RestorePointStorage.GARAGE,
                    col(AgentRestorePoint.object_key).is_not(None),
                )
                .order_by(col(AgentRestorePoint.verified_at).asc().nulls_first(), col(AgentRestorePoint.created_at))
                .limit(limit)
            )
            return list(session.exec(query).all())

    def mark_verified(self, restore_point_id: UUID) -> None:
        with Session(self.delegate.engine) as session:
            session.exec(
                update(AgentRestorePoint)
                .where(col(AgentRestorePoint.id) == restore_point_id)
                .values(verified_at=datetime.now(UTC))
            )
            session.commit()

    def last_ready_archive_bytes(self, agent_id: UUID) -> int | None:
        """The size of the Agent's newest archive, which the next one is estimated from."""
        with Session(self.delegate.engine) as session:
            return session.exec(
                select(AgentRestorePoint.archive_bytes)
                .where(
                    col(AgentRestorePoint.agent_id) == agent_id,
                    col(AgentRestorePoint.status) == RestorePointStatus.READY,
                    col(AgentRestorePoint.archive_bytes).is_not(None),
                )
                .order_by(col(AgentRestorePoint.captured_at).desc().nulls_last())
                .limit(1)
            ).first()

    def garage_stored_bytes(self, agent_id: UUID) -> int:
        """What the Agent's archives in Garage hold, as far as the rows know.

        A failed restore target counts while its archive is there: it keeps it for a retry.
        """
        with Session(self.delegate.engine) as session:
            total = session.scalar(
                select(func.coalesce(func.sum(AgentRestorePoint.archive_bytes), 0)).where(
                    col(AgentRestorePoint.agent_id) == agent_id,
                    _holds_garage_archive(),
                )
            )
            return int(total or 0)

    def garage_stored_bytes_for_agents(self, agent_ids: list[UUID]) -> dict[UUID, int]:
        """`garage_stored_bytes` of many Agents at once. Agents with none are left out."""
        if not agent_ids:
            return {}
        with Session(self.delegate.engine) as session:
            query = (
                select(
                    col(AgentRestorePoint.agent_id),
                    func.coalesce(func.sum(AgentRestorePoint.archive_bytes), 0),
                )
                .where(
                    col(AgentRestorePoint.agent_id).in_(agent_ids),
                    _holds_garage_archive(),
                )
                .group_by(col(AgentRestorePoint.agent_id))
            )
            return {agent_id: int(total or 0) for agent_id, total in session.exec(query).all()}

    def last_ready_archive_bytes_for_agents(self, agent_ids: list[UUID]) -> dict[UUID, int]:
        """`last_ready_archive_bytes` of many Agents at once. Agents with no archive are left out."""
        if not agent_ids:
            return {}
        with Session(self.delegate.engine) as session:
            query = (
                select(col(AgentRestorePoint.agent_id), col(AgentRestorePoint.archive_bytes))
                .where(
                    col(AgentRestorePoint.agent_id).in_(set(agent_ids)),
                    col(AgentRestorePoint.status) == RestorePointStatus.READY,
                    col(AgentRestorePoint.archive_bytes).is_not(None),
                )
                .distinct(col(AgentRestorePoint.agent_id))
                .order_by(col(AgentRestorePoint.agent_id), col(AgentRestorePoint.captured_at).desc().nulls_last())
            )
            return {agent_id: size for agent_id, size in session.exec(query).all() if size is not None}

    def garage_totals(self) -> tuple[int, int]:
        """How many archives Garage holds across every Agent, and their bytes, as the rows know them."""
        with Session(self.delegate.engine) as session:
            count, total = session.exec(
                select(func.count(), func.coalesce(func.sum(AgentRestorePoint.archive_bytes), 0)).where(
                    _holds_garage_archive(),
                )
            ).one()
            return int(count), int(total or 0)

    def garage_reserved_bytes_by_agent(self) -> dict[UUID, int]:
        """The most each Agent's captures into Garage still running may write. Agents with none are left out."""
        with Session(self.delegate.engine) as session:
            query = (
                select(
                    col(AgentRestorePoint.agent_id),
                    func.coalesce(func.sum(AgentRestorePoint.archive_reserved_bytes), 0),
                )
                .where(
                    col(AgentRestorePoint.storage_backend) == RestorePointStorage.GARAGE,
                    col(AgentRestorePoint.status).in_(ACTIVE_CAPTURE_STATUSES),
                )
                .group_by(col(AgentRestorePoint.agent_id))
            )
            return {agent_id: int(total or 0) for agent_id, total in session.exec(query).all()}

    def find_ids_keeping_archives(self, restore_point_ids: set[UUID]) -> set[UUID]:
        """Which of these restore points an archive in Garage may still belong to.

        A capture that failed without storing one keeps nothing, so what its Job left behind
        can go. A failed safety copy is kept: its restore may have emptied the volume.
        """
        if not restore_point_ids:
            return set()
        with Session(self.delegate.engine) as session:
            query = select(col(AgentRestorePoint.id)).where(
                col(AgentRestorePoint.id).in_(restore_point_ids),
                or_(
                    col(AgentRestorePoint.status) != RestorePointStatus.FAILED,
                    col(AgentRestorePoint.archive_bytes).is_not(None),
                    col(AgentRestorePoint.origin) == RestorePointOrigin.PRE_RESTORE,
                ),
            )
            return set(session.exec(query).all())

    def find_existing_ids(self, restore_point_ids: set[UUID]) -> set[UUID]:
        if not restore_point_ids:
            return set()
        with Session(self.delegate.engine) as session:
            query = select(col(AgentRestorePoint.id)).where(col(AgentRestorePoint.id).in_(restore_point_ids))
            return set(session.exec(query).all())

    def mark_ready_row_failed(self, restore_point_id: UUID, reason: str) -> bool:
        return self._conditional_update(
            restore_point_id,
            (RestorePointStatus.READY,),
            {
                "status": RestorePointStatus.FAILED,
                "failure_reason": reason,
                "job_name": None,
                "reapply_configuration": False,
                "verified_at": None,
            },
        )

    def find_non_terminal_for_agent(self, agent_id: UUID) -> list[AgentRestorePoint]:
        with Session(self.delegate.engine) as session:
            query = select(AgentRestorePoint).where(
                col(AgentRestorePoint.agent_id) == agent_id,
                col(AgentRestorePoint.status).in_(NON_TERMINAL_STATUSES),
            )
            return list(session.exec(query).all())

    def update_status(
        self,
        restore_point_id: UUID,
        new_status: RestorePointStatus,
        *,
        from_statuses: tuple[RestorePointStatus, ...],
    ) -> bool:
        return self._conditional_update(restore_point_id, from_statuses, {"status": new_status})

    def mark_ready(
        self,
        restore_point_id: UUID,
        *,
        archive_bytes: int | None,
        file_count: int | None,
        changed_file_count: int | None,
        skipped_file_count: int | None,
        content_bytes: int | None = None,
        archive_sha256: str | None = None,
        verified: bool = False,
    ) -> bool:
        return self._conditional_update(
            restore_point_id,
            NON_TERMINAL_STATUSES,
            {
                "status": RestorePointStatus.READY,
                "archive_bytes": archive_bytes,
                "archive_sha256": archive_sha256,
                "verified_at": datetime.now(UTC) if verified else None,
                "file_count": file_count,
                "changed_file_count": changed_file_count,
                "skipped_file_count": skipped_file_count,
                "content_bytes": content_bytes,
                "captured_at": datetime.now(UTC),
                "failure_reason": None,
                "job_name": None,
            },
        )

    def mark_restored(self, restore_point_id: UUID, *, cancel_replay: bool = False) -> bool:
        return self._conditional_update(
            restore_point_id,
            (RestorePointStatus.RESTORING,),
            {
                "status": RestorePointStatus.READY,
                "failure_reason": None,
                "job_name": None,
                **({"reapply_configuration": False, "configuration_error": None} if cancel_replay else {}),
            },
        )

    def mark_restore_retryable(self, restore_point_id: UUID, reason: str) -> bool:
        return self._conditional_update(
            restore_point_id,
            (RestorePointStatus.RESTORING,),
            {"status": RestorePointStatus.READY, "failure_reason": reason, "job_name": None},
        )

    def mark_failed_restore_target_ready(self, restore_point_id: UUID) -> bool:
        return self._conditional_update(
            restore_point_id,
            (RestorePointStatus.FAILED,),
            {"status": RestorePointStatus.READY, "failure_reason": None},
        )

    def mark_configuration_failed(self, restore_point_id: UUID, reason: str) -> None:
        """Record why replay could not complete and clear its pending intent."""
        with Session(self.delegate.engine) as session:
            session.exec(
                update(AgentRestorePoint)
                .where(col(AgentRestorePoint.id) == restore_point_id)
                .values(reapply_configuration=False, configuration_error=reason)
            )
            session.commit()

    def mark_failed(self, restore_point_id: UUID, reason: str) -> bool:
        return self._conditional_update(
            restore_point_id,
            NON_TERMINAL_STATUSES,
            {
                "status": RestorePointStatus.FAILED,
                "failure_reason": reason,
                "job_name": None,
                "reapply_configuration": False,
            },
        )

    def _conditional_update(
        self,
        restore_point_id: UUID,
        from_statuses: tuple[RestorePointStatus, ...],
        values: dict,
        *extra: ColumnElement[bool],
        not_moving: bool = False,
    ) -> bool:
        conditions = [
            col(AgentRestorePoint.id) == restore_point_id,
            col(AgentRestorePoint.status).in_(from_statuses),
            *extra,
        ]
        if not_moving:
            conditions.append(col(AgentRestorePoint.transfer_job_name).is_(None))
        with Session(self.delegate.engine) as session:
            result = session.exec(
                update(AgentRestorePoint).where(*conditions).values(**values, updated_at=datetime.now(UTC))
            )
            session.commit()
            return bool(result.rowcount)

    def delete(self, restore_point_id: UUID) -> bool:
        return self.delegate.delete_one(AgentRestorePoint, restore_point_id)

    # --- moving restore points from their volumes into Garage -------------------

    def find_transfer_candidates(self, *, max_attempts: int) -> list[AgentRestorePoint]:
        """Restore points still on a volume whose archive can move into Garage, in the order
        they should move: what a person took or an update relies on first, then scheduled
        snapshots, oldest first. A failed restore target counts too, since it keeps an
        intact archive; a failed capture never recorded a size and has none. Rows of
        deleted Agents are purged, not moved. Backoff between attempts is the caller's.

        Every one is listed: a pass skips those it can't move yet at no cost to them, so a
        limit here would let enough of them at the front hold up all the others for good.
        """
        order = case(
            (col(AgentRestorePoint.origin) == RestorePointOrigin.MANUAL, 0),
            (col(AgentRestorePoint.origin) == RestorePointOrigin.PRE_UPGRADE, 1),
            (col(AgentRestorePoint.origin) == RestorePointOrigin.PRE_RESTORE, 2),
            (col(AgentRestorePoint.origin) == RestorePointOrigin.PRE_RESET, 3),
            else_=4,
        )
        with Session(self.delegate.engine) as session:
            query = (
                select(AgentRestorePoint)
                .join(Agent, col(Agent.id) == col(AgentRestorePoint.agent_id))
                .where(
                    col(Agent.deleted_at).is_(None),
                    col(AgentRestorePoint.storage_backend) == RestorePointStorage.PVC,
                    col(AgentRestorePoint.pvc_name).is_not(None),
                    col(AgentRestorePoint.transfer_job_name).is_(None),
                    col(AgentRestorePoint.transfer_attempts) < max_attempts,
                    or_(
                        col(AgentRestorePoint.status) == RestorePointStatus.READY,
                        and_(
                            col(AgentRestorePoint.status) == RestorePointStatus.FAILED,
                            col(AgentRestorePoint.archive_bytes).is_not(None),
                        ),
                    ),
                )
                .order_by(order, col(AgentRestorePoint.created_at))
            )
            return list(session.exec(query).all())

    def find_transferring(self) -> list[AgentRestorePoint]:
        with Session(self.delegate.engine) as session:
            return list(
                session.exec(
                    select(AgentRestorePoint).where(col(AgentRestorePoint.transfer_job_name).is_not(None))
                ).all()
            )

    def transferring_bytes(self) -> int:
        """What the transfers into Garage still running will write: each copies its archive as it is."""
        with Session(self.delegate.engine) as session:
            total = session.scalar(
                select(func.coalesce(func.sum(AgentRestorePoint.archive_bytes), 0)).where(
                    col(AgentRestorePoint.transfer_job_name).is_not(None)
                )
            )
            return int(total or 0)

    def claim_transfer(self, restore_point_id: UUID, job_name: str) -> bool:
        """Mark a restore point as being moved by `job_name`. Only a settled row still on its
        volume, and only one transfer at a time."""
        now = datetime.now(UTC)
        with Session(self.delegate.engine) as session:
            result = session.exec(
                update(AgentRestorePoint)
                .where(
                    col(AgentRestorePoint.id) == restore_point_id,
                    col(AgentRestorePoint.storage_backend) == RestorePointStorage.PVC,
                    col(AgentRestorePoint.transfer_job_name).is_(None),
                    col(AgentRestorePoint.status).in_((RestorePointStatus.READY, RestorePointStatus.FAILED)),
                )
                .values(transfer_job_name=job_name, transfer_attempted_at=now, updated_at=now)
            )
            session.commit()
            return bool(result.rowcount)

    def complete_transfer(self, restore_point_id: UUID, job_name: str, *, object_key: str, archive_sha256: str) -> bool:
        """Point the row at its copy in Garage. It keeps its volume's name for the grace period."""
        now = datetime.now(UTC)
        with Session(self.delegate.engine) as session:
            result = session.exec(
                update(AgentRestorePoint)
                .where(
                    col(AgentRestorePoint.id) == restore_point_id,
                    col(AgentRestorePoint.storage_backend) == RestorePointStorage.PVC,
                    col(AgentRestorePoint.transfer_job_name) == job_name,
                )
                .values(
                    storage_backend=RestorePointStorage.GARAGE,
                    object_key=object_key,
                    archive_format=RestorePointArchiveFormat.TAR_GZ,
                    archive_sha256=archive_sha256,
                    transfer_job_name=None,
                    transfer_error=None,
                    transferred_at=now,
                    verified_at=now,
                    updated_at=now,
                )
            )
            session.commit()
            return bool(result.rowcount)

    def fail_transfer(self, restore_point_id: UUID, job_name: str, error: str) -> bool:
        with Session(self.delegate.engine) as session:
            result = session.exec(
                update(AgentRestorePoint)
                .where(
                    col(AgentRestorePoint.id) == restore_point_id,
                    col(AgentRestorePoint.transfer_job_name) == job_name,
                )
                .values(
                    transfer_job_name=None,
                    transfer_attempts=col(AgentRestorePoint.transfer_attempts) + 1,
                    transfer_error=error[:500],
                    updated_at=datetime.now(UTC),
                )
            )
            session.commit()
            return bool(result.rowcount)

    def note_transfer_waiting(self, restore_point_id: UUID, reason: str) -> None:
        """Record why a restore point was left on its volume for now. It costs no attempt."""
        with Session(self.delegate.engine) as session:
            session.exec(
                update(AgentRestorePoint)
                .where(
                    col(AgentRestorePoint.id) == restore_point_id,
                    col(AgentRestorePoint.storage_backend) == RestorePointStorage.PVC,
                    col(AgentRestorePoint.transfer_job_name).is_(None),
                )
                .values(transfer_error=reason[:500])
            )
            session.commit()

    def stop_transfer_without_volume(self, restore_point_id: UUID, pvc_name: str, *, attempts: int, error: str) -> bool:
        """Stop trying to move a failed restore point whose volume is gone, so it is reported
        with the other stopped moves. A ready one is failed by reconciliation first."""
        return self._conditional_update(
            restore_point_id,
            (RestorePointStatus.FAILED,),
            {"transfer_attempts": attempts, "transfer_error": error[:500]},
            col(AgentRestorePoint.storage_backend) == RestorePointStorage.PVC,
            col(AgentRestorePoint.pvc_name) == pvc_name,
            not_moving=True,
        )

    def return_to_volume(self, restore_point_id: UUID, error: str) -> bool:
        """Point a moved restore point back at the old volume it still holds, because its copy
        in Garage is lost or damaged. It counts as a failed attempt, so the move is tried
        again and stops like any other. False once the volume's release has begun."""
        now = datetime.now(UTC)
        return self._conditional_update(
            restore_point_id,
            (RestorePointStatus.READY, RestorePointStatus.FAILED),
            {
                "storage_backend": RestorePointStorage.PVC,
                "transferred_at": None,
                "verified_at": None,
                "transfer_attempts": col(AgentRestorePoint.transfer_attempts) + 1,
                "transfer_attempted_at": now,
                "transfer_error": error[:500],
            },
            col(AgentRestorePoint.storage_backend) == RestorePointStorage.GARAGE,
            col(AgentRestorePoint.transferred_at).is_not(None),
            col(AgentRestorePoint.pvc_name).is_not(None),
            col(AgentRestorePoint.pvc_released_at).is_(None),
        )

    def find_moved_volumes_due(self, *, moved_before: datetime) -> list[AgentRestorePoint]:
        """Restore points moved into Garage before `moved_before` that still hold their old
        volume. Not one failed because its archive is missing: that volume is the last copy."""
        with Session(self.delegate.engine) as session:
            return list(
                session.exec(
                    select(AgentRestorePoint)
                    .where(
                        col(AgentRestorePoint.storage_backend) == RestorePointStorage.GARAGE,
                        col(AgentRestorePoint.pvc_name).is_not(None),
                        col(AgentRestorePoint.transferred_at) < moved_before,
                        _archive_vouched_for(),
                    )
                    .order_by(col(AgentRestorePoint.transferred_at))
                ).all()
            )

    def claim_volume_release(self, row: AgentRestorePoint) -> bool:
        """Record that the old volume of a moved restore point is about to be deleted.

        From here nothing points the row back at that volume. False when the row changed since
        it was read, such as one an operator returned to its volume meanwhile. A release cut
        short keeps the claim and the volume's name, and the next pass claims it again."""
        now = datetime.now(UTC)
        with Session(self.delegate.engine) as session:
            result = session.exec(
                update(AgentRestorePoint)
                .where(
                    col(AgentRestorePoint.id) == row.id,
                    col(AgentRestorePoint.storage_backend) == RestorePointStorage.GARAGE,
                    col(AgentRestorePoint.pvc_name) == row.pvc_name,
                    col(AgentRestorePoint.transferred_at) == row.transferred_at,
                    _archive_vouched_for(),
                )
                .values(pvc_released_at=now, updated_at=now)
            )
            session.commit()
            return bool(result.rowcount)

    def finish_volume_release(self, restore_point_id: UUID, pvc_name: str) -> bool:
        now = datetime.now(UTC)
        with Session(self.delegate.engine) as session:
            result = session.exec(
                update(AgentRestorePoint)
                .where(
                    col(AgentRestorePoint.id) == restore_point_id,
                    col(AgentRestorePoint.storage_backend) == RestorePointStorage.GARAGE,
                    col(AgentRestorePoint.pvc_name) == pvc_name,
                    col(AgentRestorePoint.pvc_released_at).is_not(None),
                )
                .values(pvc_name=None, pvc_released_at=now, updated_at=now)
            )
            session.commit()
            return bool(result.rowcount)

    def return_moved_to_volumes(self, live_pvc_names: set[str]) -> tuple[int, int]:
        """Point every moved restore point whose old volume is in `live_pvc_names` back at it.

        The rollback while the grace period lasts. The copy in Garage keeps its `object_key`,
        so deleting the row still removes it and a later move overwrites it. Returns how many
        went back, and how many that name an old volume stay in Garage: the volume is gone or
        being deleted, or the restore point is in use.
        """
        named = and_(
            col(AgentRestorePoint.storage_backend) == RestorePointStorage.GARAGE,
            col(AgentRestorePoint.transferred_at).is_not(None),
            col(AgentRestorePoint.pvc_name).is_not(None),
        )
        now = datetime.now(UTC)
        with Session(self.delegate.engine) as session:
            result = session.exec(
                update(AgentRestorePoint)
                .where(
                    named,
                    col(AgentRestorePoint.pvc_name).in_(live_pvc_names),
                    col(AgentRestorePoint.pvc_released_at).is_(None),
                    col(AgentRestorePoint.status).in_((RestorePointStatus.READY, RestorePointStatus.FAILED)),
                )
                .values(storage_backend=RestorePointStorage.PVC, transferred_at=None, updated_at=now)
            )
            session.commit()
            left = session.scalar(select(func.count()).select_from(AgentRestorePoint).where(named))
            return int(result.rowcount or 0), int(left or 0)

    def transfer_totals(self, *, max_attempts: int) -> tuple[int, int, int, int]:
        """(still on a volume, being moved, given up after `max_attempts`, moved but still holding
        the old volume), across every Agent. A failed capture recorded no archive, so it is
        nothing to move and is not counted."""
        on_volume = and_(
            col(AgentRestorePoint.storage_backend) == RestorePointStorage.PVC,
            or_(
                col(AgentRestorePoint.status) != RestorePointStatus.FAILED,
                col(AgentRestorePoint.archive_bytes).is_not(None),
            ),
        )
        with Session(self.delegate.engine) as session:
            row = session.exec(
                select(
                    func.count().filter(on_volume),
                    func.count().filter(col(AgentRestorePoint.transfer_job_name).is_not(None)),
                    func.count().filter(and_(on_volume, col(AgentRestorePoint.transfer_attempts) >= max_attempts)),
                    func.count().filter(
                        and_(
                            col(AgentRestorePoint.storage_backend) == RestorePointStorage.GARAGE,
                            col(AgentRestorePoint.pvc_name).is_not(None),
                        )
                    ),
                )
            ).one()
            return int(row[0]), int(row[1]), int(row[2]), int(row[3])

    def delete_for_agent(self, agent_id: UUID) -> None:
        with Session(self.delegate.engine) as session:
            query = select(AgentRestorePoint).where(col(AgentRestorePoint.agent_id) == agent_id)
            rows = list(session.exec(query).all())
        if rows:
            self.delegate.delete_many(rows)

    def save(self, restore_point: AgentRestorePoint) -> AgentRestorePoint:
        self.delegate.save(restore_point)
        return restore_point

    def save_with_event(
        self,
        restore_point: AgentRestorePoint,
        *,
        event_name: str,
        actor: ActorIdentity,
        payload: dict,
    ) -> RestorePointEventResult:
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            session.add(restore_point)
            session.flush()
            delivery_ids = self._stage(session, restore_point, event_name, actor, payload)
            session.commit()
            return RestorePointEventResult(restore_point=restore_point, delivery_ids=delivery_ids)

    def update_status_with_event(
        self,
        restore_point_id: UUID,
        new_status: RestorePointStatus,
        *,
        from_statuses: tuple[RestorePointStatus, ...],
        job_name: str | None,
        event_name: str,
        actor: ActorIdentity,
        payload: dict,
        reapply_configuration: bool = False,
        backup_skipped_by_user: bool = False,
        restored_by_user_id: UUID | None = None,
        restored_by_display: str | None = None,
    ) -> RestorePointEventResult | None:
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            row = session.exec(
                select(AgentRestorePoint)
                .where(
                    col(AgentRestorePoint.id) == restore_point_id,
                    col(AgentRestorePoint.status).in_(from_statuses),
                    # A row being moved into Garage stays put until its transfer Job is done.
                    col(AgentRestorePoint.transfer_job_name).is_(None),
                )
                .with_for_update()
            ).first()
            if row is None:
                return None
            row.status = new_status
            row.job_name = job_name
            # Stored with the transition so the intent and the operation it belongs to
            # are written together, and reconciliation can find it later.
            row.reapply_configuration = reapply_configuration
            row.configuration_error = None
            row.backup_skipped_by_user = backup_skipped_by_user
            row.restored_by_user_id = restored_by_user_id
            row.restored_by_display = restored_by_display
            row.updated_at = datetime.now(UTC)
            session.add(row)
            session.flush()
            delivery_ids = self._stage(session, row, event_name, actor, payload)
            session.commit()
            return RestorePointEventResult(restore_point=row, delivery_ids=delivery_ids)

    def delete_with_event(
        self,
        restore_point: AgentRestorePoint,
        *,
        event_name: str,
        actor: ActorIdentity,
        payload: dict,
    ) -> list[UUID]:
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            delivery_ids = self._stage(session, restore_point, event_name, actor, payload)
            row = session.get(AgentRestorePoint, restore_point.id)
            if row is not None:
                session.delete(row)
            session.commit()
            return delivery_ids

    def _stage(
        self,
        session: Session,
        restore_point: AgentRestorePoint,
        event_name: str,
        actor: ActorIdentity,
        payload: dict,
    ) -> list[UUID]:
        organization_id = payload["organization_id"]
        event = EVENT_REGISTRY.build_event(
            event_name=event_name,
            schema_version=1,
            occurred_at=datetime.now(UTC),
            organization_id=organization_id,
            actor=actor,
            subject=SubjectIdentity(
                type=SubjectIdentityType.AGENT,
                id=restore_point.agent_id,
                organization_id=organization_id,
            ),
            correlation_id=uuid4(),
            payload=payload,
        )
        self.outbox_repository.stage(session=session, registry=EVENT_REGISTRY, event=event)
        return list(session.exec(select(EventDelivery.id).where(EventDelivery.event_id == event.event_id)))

    def _exists_with_status(
        self,
        agent_id: UUID,
        statuses: tuple[RestorePointStatus, ...],
        *,
        ignoring: tuple[RestorePointOrigin, ...] = (),
    ) -> bool:
        with Session(self.delegate.engine) as session:
            query = (
                select(col(AgentRestorePoint.id))
                .where(
                    col(AgentRestorePoint.agent_id) == agent_id,
                    col(AgentRestorePoint.status).in_(statuses),
                    col(AgentRestorePoint.origin).not_in(ignoring),
                )
                .limit(1)
            )
            return session.exec(query).first() is not None
