import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

import sqlalchemy as sa
from injector import inject, singleton
from sqlalchemy import or_, text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from api.domains.agents.models import Agent, AgentType
from api.domains.agents.repository import agent_scope_predicates
from api.domains.events import ActorIdentity, EventDelivery, SubjectIdentity, SubjectIdentityType
from api.domains.events.catalog import AGENT_FILE_SYNC_DISABLED, AGENT_FILE_SYNC_ENABLED, EVENT_REGISTRY
from api.domains.events.repository import OutboxMessageRepository
from api.domains.file_sync.models import (
    AgentFileSyncActivityRead,
    SyncActivity,
    SyncActivityKind,
    SyncAgentFolder,
    SyncFile,
    SyncFolderStatus,
    SyncLockedItem,
    SyncPendingAction,
)
from api.domains.rbac.policy import AuthorizationScope
from api.domains.sync_provider.models import SyncProviderConnection, SyncProviderStatus
from api.domains.sync_provider.plugins.base import RemoteItem
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.infrastructure.shared.models import PaginatedItems, Pagination

LOCK_POLL_SECONDS = 0.1


@inject
@singleton
@dataclass
class FileSyncRepository:
    delegate: PostgresRepositoryDelegate

    def due_connections(self, now: datetime) -> list[SyncProviderConnection]:
        with Session(self.delegate.engine) as session:
            return list(
                session.exec(
                    select(SyncProviderConnection)
                    .where(
                        col(SyncProviderConnection.status) == SyncProviderStatus.ACTIVE,
                        col(SyncProviderConnection.folder_id).is_not(None),
                        or_(
                            col(SyncProviderConnection.sync_retry_at).is_(None),
                            col(SyncProviderConnection.sync_retry_at) <= now,
                        ),
                    )
                    .order_by(col(SyncProviderConnection.connected_at), col(SyncProviderConnection.id))
                )
            )

    def postpone(self, connection_id: UUID, until: datetime) -> None:
        with Session(self.delegate.engine) as session:
            session.exec(
                sa.update(SyncProviderConnection)
                .where(col(SyncProviderConnection.id) == connection_id)
                .values(sync_retry_at=until)
            )
            session.commit()

    @contextmanager
    def connection_lock(self, connection_id: UUID, wait_seconds: float = 0) -> Iterator[bool]:
        lock_key = f"file-sync-connection:{connection_id}"
        deadline = time.monotonic() + wait_seconds
        # A transaction-level lock in a transaction this session holds open until the
        # block ends, so a transaction-pooling proxy keeps it on one server connection.
        with Session(self.delegate.engine) as session:
            acquired = False
            while True:
                acquired = bool(
                    session.scalar(
                        text("SELECT pg_try_advisory_xact_lock(hashtext(:lock_key))"), {"lock_key": lock_key}
                    )
                )
                if acquired or time.monotonic() >= deadline:
                    break
                time.sleep(LOCK_POLL_SECONDS)
            yield acquired

    def agent_including_deleted(self, agent_id: UUID) -> Agent | None:
        with Session(self.delegate.engine) as session:
            return session.exec(select(Agent).where(col(Agent.id) == agent_id)).first()

    def agent_sync_target(
        self, organization_id: UUID, agent_id: UUID
    ) -> tuple[SyncProviderConnection | None, SyncAgentFolder | None]:
        with Session(self.delegate.engine) as session:
            connection = session.exec(
                select(SyncProviderConnection).where(
                    col(SyncProviderConnection.organization_id) == organization_id,
                    col(SyncProviderConnection.status) == SyncProviderStatus.ACTIVE,
                )
            ).first()
            if connection is None:
                return None, None
            folder = session.exec(
                select(SyncAgentFolder).where(
                    col(SyncAgentFolder.connection_id) == connection.id,
                    col(SyncAgentFolder.agent_id) == agent_id,
                )
            ).first()
            return connection, folder

    def touch_folder(self, folder_id: UUID, now: datetime) -> None:
        with Session(self.delegate.engine) as session:
            session.exec(
                sa.update(SyncAgentFolder).where(col(SyncAgentFolder.id) == folder_id).values(last_contact_at=now)
            )
            session.commit()

    def files(self, folder_id: UUID) -> list[SyncFile]:
        with Session(self.delegate.engine) as session:
            return list(session.exec(select(SyncFile).where(col(SyncFile.folder_id) == folder_id)))

    def file_at(self, folder_id: UUID, path: str) -> SyncFile | None:
        with Session(self.delegate.engine) as session:
            return session.exec(self._file_at(folder_id, path)).first()

    def start_upload(self, folder_id: UUID, path: str, *, sha256: str, size: int, now: datetime) -> None:
        with Session(self.delegate.engine) as session:
            row = session.exec(self._file_at(folder_id, path)).first()
            row = row or SyncFile(folder_id=folder_id, path=path, local_sha256=sha256, size=size)
            row.local_sha256 = sha256
            row.size = size
            row.upload_started_at = now
            session.add(row)
            session.commit()

    def record_synced(
        self, folder_id: UUID, path: str, item: RemoteItem, *, sha256: str, size: int, now: datetime
    ) -> None:
        with Session(self.delegate.engine) as session:
            row = session.exec(self._file_at(folder_id, path)).first()
            row = row or SyncFile(folder_id=folder_id, path=path, local_sha256=sha256, size=size)
            row.item_id = item.id
            row.etag = item.version
            row.ctag = item.content_version
            row.remote_hash = item.content_hash
            row.local_sha256 = sha256
            row.size = size
            row.synced_at = now
            row.upload_started_at = None
            row.pending = None
            row.pending_activity = None
            row.lease_until = None
            row.attempts = 0
            row.retry_at = None
            session.add(row)
            session.commit()

    def claim_operations(self, folder_id: UUID, now: datetime, lease_until: datetime) -> list[SyncFile]:
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            rows = list(
                session.exec(
                    select(SyncFile)
                    .where(
                        col(SyncFile.folder_id) == folder_id,
                        col(SyncFile.pending).is_not(None),
                        or_(col(SyncFile.lease_until).is_(None), col(SyncFile.lease_until) < now),
                        or_(col(SyncFile.retry_at).is_(None), col(SyncFile.retry_at) <= now),
                    )
                    .order_by(col(SyncFile.path))
                    .with_for_update(skip_locked=True)
                )
            )
            for row in rows:
                row.lease_until = lease_until
                row.attempts += 1
                session.add(row)
            session.commit()
            return rows

    def remember_locked_item(self, connection_id: UUID, item_id: str) -> None:
        from sqlalchemy.dialects.postgresql import insert

        with Session(self.delegate.engine) as session:
            session.exec(
                insert(SyncLockedItem)
                .values(connection_id=connection_id, item_id=item_id)
                .on_conflict_do_update(constraint="uq_sync_locked_item", set_={"updated_at": datetime.now(UTC)})
            )
            session.commit()

    def locked_items(self, connection_id: UUID) -> list[str]:
        with Session(self.delegate.engine) as session:
            return list(
                session.exec(
                    select(SyncLockedItem.item_id)
                    .where(col(SyncLockedItem.connection_id) == connection_id)
                    .order_by(col(SyncLockedItem.updated_at), col(SyncLockedItem.id))
                    .limit(100)
                )
            )

    def forget_locked_item(self, connection_id: UUID, item_id: str) -> None:
        with Session(self.delegate.engine) as session:
            session.exec(
                sa.delete(SyncLockedItem).where(
                    col(SyncLockedItem.connection_id) == connection_id, col(SyncLockedItem.item_id) == item_id
                )
            )
            session.commit()

    def save_cursor(self, connection_id: UUID, cursor: str) -> None:
        with Session(self.delegate.engine) as session:
            session.exec(
                sa.update(SyncProviderConnection)
                .where(col(SyncProviderConnection.id) == connection_id)
                .values(sync_cursor=cursor)
            )
            session.commit()

    def folders_with_runtime(self, connection_id: UUID) -> list[tuple[SyncAgentFolder, str]]:
        with Session(self.delegate.engine) as session:
            rows = session.exec(
                select(SyncAgentFolder, Agent.agent_type)
                .join(Agent, col(Agent.id) == col(SyncAgentFolder.agent_id))
                .where(col(SyncAgentFolder.connection_id) == connection_id)
            )
            return [(folder, AgentType(agent_type).value) for folder, agent_type in rows]

    def file_by_item_in_connection(self, connection_id: UUID, item_id: str) -> tuple[SyncFile, SyncAgentFolder] | None:
        with Session(self.delegate.engine) as session:
            row = session.exec(
                select(SyncFile, SyncAgentFolder)
                .join(SyncAgentFolder, col(SyncAgentFolder.id) == col(SyncFile.folder_id))
                .where(col(SyncAgentFolder.connection_id) == connection_id, col(SyncFile.item_id) == item_id)
            ).first()
            return (row[0], row[1]) if row is not None else None

    def synced_files_in_connection(self, connection_id: UUID) -> list[tuple[SyncFile, SyncAgentFolder]]:
        with Session(self.delegate.engine) as session:
            rows = session.exec(
                select(SyncFile, SyncAgentFolder)
                .join(SyncAgentFolder, col(SyncAgentFolder.id) == col(SyncFile.folder_id))
                .where(col(SyncAgentFolder.connection_id) == connection_id, col(SyncFile.item_id).is_not(None))
            )
            return [(row, folder) for row, folder in rows]

    def restore_from_agent(self, file_id: UUID) -> None:
        self._update_file(file_id, **self._restore_values(), pending_activity=SyncActivityKind.RESTORED)

    def restore_folder_files(self, folder_id: UUID) -> None:
        with Session(self.delegate.engine) as session:
            session.exec(
                sa.update(SyncFile).where(col(SyncFile.folder_id) == folder_id).values(**self._restore_values())
            )
            session.commit()

    def adopt_item(self, file_id: UUID, item_id: str) -> None:
        self._update_file(
            file_id,
            item_id=item_id,
            pending=None,
            pending_activity=None,
            lease_until=None,
            attempts=0,
            retry_at=None,
        )

    def forget_folder_item(self, folder_id: UUID) -> None:
        with Session(self.delegate.engine) as session:
            session.exec(
                sa.update(SyncAgentFolder)
                .where(col(SyncAgentFolder.id) == folder_id)
                .values(folder_item_id=None, folder_web_url=None, folder_path=None)
            )
            session.commit()

    @staticmethod
    def _restore_values() -> dict:
        return {
            "pending": SyncPendingAction.REUPLOAD,
            "item_id": None,
            "etag": None,
            "ctag": None,
            "remote_hash": None,
            "synced_at": None,
            "upload_started_at": None,
            "lease_until": None,
            "attempts": 0,
            "retry_at": None,
        }

    def mark_remote_change(
        self,
        file_id: UUID,
        action: SyncPendingAction,
        retry_at: datetime,
        note: SyncActivityKind | None = None,
    ) -> bool:
        values: dict = {"pending": action, "retry_at": retry_at}
        if note is not None:
            values["pending_activity"] = note
        with Session(self.delegate.engine) as session:
            result = session.exec(
                sa.update(SyncFile)
                .where(
                    col(SyncFile.id) == file_id,
                    or_(col(SyncFile.pending).is_(None), col(SyncFile.pending) == action),
                )
                .values(**values)
            )
            session.commit()
            return result.rowcount > 0

    def clear_pending(self, file_id: UUID) -> None:
        self._update_file(file_id, pending=None, pending_activity=None, lease_until=None, attempts=0, retry_at=None)

    def release(self, file_id: UUID, retry_at: datetime | None) -> None:
        self._update_file(file_id, lease_until=None, retry_at=retry_at)

    def requeue_download(self, file_id: UUID) -> None:
        self._update_file(file_id, pending=SyncPendingAction.DOWNLOAD, lease_until=None, retry_at=None)

    def _update_file(self, file_id: UUID, **values) -> None:
        with Session(self.delegate.engine) as session:
            session.exec(sa.update(SyncFile).where(col(SyncFile.id) == file_id).values(**values))
            session.commit()

    def remove_file(self, file_id: UUID) -> None:
        with Session(self.delegate.engine) as session:
            session.exec(sa.delete(SyncFile).where(col(SyncFile.id) == file_id))
            session.commit()

    def record_activity(self, folder: SyncAgentFolder, kind: SyncActivityKind, path: str | None, now: datetime) -> None:
        with Session(self.delegate.engine) as session:
            session.add(
                SyncActivity(
                    organization_id=folder.organization_id,
                    agent_id=folder.agent_id,
                    folder_id=folder.id,
                    kind=kind,
                    path=path,
                    occurred_at=now,
                )
            )
            session.commit()

    @staticmethod
    def _file_at(folder_id: UUID, path: str):
        return select(SyncFile).where(
            col(SyncFile.folder_id) == folder_id, sa.func.lower(col(SyncFile.path)) == path.lower()
        )

    def record_activity_once(
        self, folder: SyncAgentFolder, kind: SyncActivityKind, path: str, detail: str, now: datetime
    ) -> None:
        with Session(self.delegate.engine) as session:
            existing = session.exec(
                select(SyncActivity.id).where(
                    col(SyncActivity.folder_id) == folder.id,
                    col(SyncActivity.kind) == kind,
                    col(SyncActivity.path) == path,
                    col(SyncActivity.detail) == detail,
                )
            ).first()
            if existing is not None:
                return
            session.add(
                SyncActivity(
                    organization_id=folder.organization_id,
                    agent_id=folder.agent_id,
                    folder_id=folder.id,
                    kind=kind,
                    path=path,
                    detail=detail,
                    occurred_at=now,
                )
            )
            session.commit()

    def live_agent_names(self, organization_id: UUID) -> list[tuple[UUID, str, bool]]:
        with Session(self.delegate.engine) as session:
            rows = session.exec(
                select(Agent.id, Agent.name, Agent.file_sync_enabled)
                .where(col(Agent.organization_id) == organization_id, col(Agent.deleted_at).is_(None))
                .order_by(col(Agent.created_at), col(Agent.id))
            )
            return [(agent_id, name, sync_enabled) for agent_id, name, sync_enabled in rows]

    def folders(self, connection_id: UUID) -> list[SyncAgentFolder]:
        with Session(self.delegate.engine) as session:
            return list(
                session.exec(select(SyncAgentFolder).where(col(SyncAgentFolder.connection_id) == connection_id))
            )

    def reserve_folder(
        self, connection: SyncProviderConnection, agent_id: UUID, folder_name: str
    ) -> SyncAgentFolder | None:
        folder = SyncAgentFolder(
            organization_id=connection.organization_id,
            connection_id=connection.id,
            agent_id=agent_id,
            folder_name=folder_name,
            status=SyncFolderStatus.ACTIVE,
        )
        try:
            with Session(self.delegate.engine, expire_on_commit=False) as session:
                session.add(folder)
                session.commit()
                return folder
        except IntegrityError:
            return None

    def record_folder(self, folder_id: UUID, *, item_id: str, web_url: str | None, path: str | None) -> None:
        with Session(self.delegate.engine) as session:
            session.exec(
                sa.update(SyncAgentFolder)
                .where(col(SyncAgentFolder.id) == folder_id)
                .values(folder_item_id=item_id, folder_web_url=web_url, folder_path=path)
            )
            session.commit()

    def rename_folder(self, folder_id: UUID, folder_name: str) -> bool:
        try:
            with Session(self.delegate.engine) as session:
                session.exec(
                    sa.update(SyncAgentFolder)
                    .where(col(SyncAgentFolder.id) == folder_id)
                    .values(folder_name=folder_name)
                )
                session.commit()
                return True
        except IntegrityError:
            return False

    def remove_folder(self, folder_id: UUID) -> None:
        with Session(self.delegate.engine) as session:
            session.exec(sa.delete(SyncAgentFolder).where(col(SyncAgentFolder.id) == folder_id))
            session.commit()

    def clear_resync(self, requested: dict[UUID, datetime]) -> None:
        if not requested:
            return
        with Session(self.delegate.engine) as session:
            for folder_id, requested_at in requested.items():
                session.exec(
                    sa.update(SyncAgentFolder)
                    .where(
                        col(SyncAgentFolder.id) == folder_id,
                        col(SyncAgentFolder.resync_requested_at) == requested_at,
                    )
                    .values(resync_requested_at=None)
                )
            session.commit()

    def set_folder_status(self, folder_id: UUID, folder_status: SyncFolderStatus) -> None:
        with Session(self.delegate.engine) as session:
            session.exec(
                sa.update(SyncAgentFolder).where(col(SyncAgentFolder.id) == folder_id).values(status=folder_status)
            )
            session.commit()

    def resume_folder(self, folder_id: UUID, now: datetime) -> None:
        with Session(self.delegate.engine) as session:
            session.exec(
                sa.update(SyncAgentFolder)
                .where(col(SyncAgentFolder.id) == folder_id)
                .values(status=SyncFolderStatus.ACTIVE, resync_requested_at=now)
            )
            session.commit()

    def retire_folders(self, folder_ids: list[UUID]) -> None:
        if not folder_ids:
            return
        with Session(self.delegate.engine) as session:
            session.exec(
                sa.update(SyncAgentFolder)
                .where(col(SyncAgentFolder.id).in_(folder_ids))
                .values(status=SyncFolderStatus.RETIRED)
            )
            session.commit()


@inject
@singleton
@dataclass
class AgentFileSyncRepository:
    delegate: PostgresRepositoryDelegate
    outbox_repository: OutboxMessageRepository

    def set_enabled_with_event(
        self,
        agent_id: UUID,
        organization_id: UUID,
        enabled: bool,
        *,
        actor: ActorIdentity,
        actor_display: str,
        now: datetime,
    ) -> list[UUID] | None:
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            agent = session.exec(
                select(Agent)
                .where(
                    col(Agent.id) == agent_id,
                    col(Agent.organization_id) == organization_id,
                    col(Agent.deleted_at).is_(None),
                )
                .with_for_update()
            ).one_or_none()
            if agent is None:
                return None
            if agent.file_sync_enabled == enabled:
                return []
            agent.file_sync_enabled = enabled
            session.add(agent)
            folder_state = (
                {"status": SyncFolderStatus.ACTIVE, "resync_requested_at": now}
                if enabled
                else {"status": SyncFolderStatus.DISABLED}
            )
            session.exec(
                sa.update(SyncAgentFolder)
                .where(
                    col(SyncAgentFolder.agent_id) == agent_id,
                    col(SyncAgentFolder.connection_id).in_(
                        select(SyncProviderConnection.id).where(
                            col(SyncProviderConnection.organization_id) == organization_id,
                            col(SyncProviderConnection.status) == SyncProviderStatus.ACTIVE,
                        )
                    ),
                )
                .values(**folder_state)
            )
            session.flush()
            event = EVENT_REGISTRY.build_event(
                event_name=AGENT_FILE_SYNC_ENABLED if enabled else AGENT_FILE_SYNC_DISABLED,
                schema_version=1,
                occurred_at=now,
                organization_id=organization_id,
                actor=actor,
                subject=SubjectIdentity(type=SubjectIdentityType.AGENT, id=agent_id, organization_id=organization_id),
                correlation_id=uuid4(),
                payload={
                    "organization_id": organization_id,
                    "agent_id": agent_id,
                    "actor_display": actor_display,
                    "subject_display": agent.name,
                },
            )
            self.outbox_repository.stage(session=session, registry=EVENT_REGISTRY, event=event)
            delivery_ids = list(session.exec(select(EventDelivery.id).where(EventDelivery.event_id == event.event_id)))
            session.commit()
            return delivery_ids

    def status_inputs(
        self, agent_id: UUID, scope: AuthorizationScope
    ) -> tuple[Agent, SyncProviderConnection | None, SyncAgentFolder | None] | None:
        with Session(self.delegate.engine) as session:
            agent = session.exec(select(Agent).where(col(Agent.id) == agent_id, *agent_scope_predicates(scope))).first()
            if agent is None:
                return None
            connection = session.exec(
                select(SyncProviderConnection).where(
                    col(SyncProviderConnection.organization_id) == agent.organization_id,
                    col(SyncProviderConnection.status) == SyncProviderStatus.ACTIVE,
                )
            ).first()
            folder = (
                session.exec(
                    select(SyncAgentFolder).where(
                        col(SyncAgentFolder.connection_id) == connection.id,
                        col(SyncAgentFolder.agent_id) == agent.id,
                    )
                ).first()
                if connection is not None
                else None
            )
            return agent, connection, folder

    def activity_page(
        self, agent_id: UUID, pagination: Pagination, scope: AuthorizationScope
    ) -> PaginatedItems[AgentFileSyncActivityRead]:
        predicates = (
            col(SyncActivity.agent_id) == agent_id,
            col(SyncActivity.kind) != SyncActivityKind.DELETED_BY_AGENT,
            *agent_scope_predicates(scope),
        )
        with Session(self.delegate.engine) as session:
            total = (
                session.scalar(
                    select(sa.func.count())
                    .select_from(SyncActivity)
                    .join(Agent, col(Agent.id) == col(SyncActivity.agent_id))
                    .where(*predicates)
                )
                or 0
            )
            rows = session.exec(
                select(SyncActivity)
                .join(Agent, col(Agent.id) == col(SyncActivity.agent_id))
                .where(*predicates)
                .order_by(col(SyncActivity.occurred_at).desc(), col(SyncActivity.id).desc())
                .offset((pagination.page - 1) * pagination.size)
                .limit(pagination.size)
            ).all()
        return PaginatedItems[AgentFileSyncActivityRead](
            page=pagination.page,
            page_size=pagination.size,
            total=total,
            items=[
                AgentFileSyncActivityRead(id=row.id, kind=row.kind, path=row.path, occurred_at=row.occurred_at)
                for row in rows
            ],
        )
