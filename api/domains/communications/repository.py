from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from injector import inject, singleton
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select, update

from api.domains.agents.models import Agent
from api.domains.agents.repository import agent_scope_predicates
from api.domains.communications.email_address_repository import release_agent_email_addresses
from api.domains.communications.error_details import error_code_from_details
from api.domains.communications.models import (
    AgentEmailAddress,
    CommunicationConnection,
    CommunicationDelivery,
    CommunicationDeliveryStatus,
    CommunicationErrorDetails,
    CommunicationJournalStage,
    CommunicationPlatform,
    ConnectionObservedStatus,
)
from api.domains.communications.operations import CommunicationOperationalRepository
from api.domains.events.catalog import COMMUNICATION_CONNECTION_CREATED, COMMUNICATION_CONNECTION_HEALTH_CHANGED
from api.domains.events.models import ActorIdentity, ActorIdentityType, SubjectIdentity, SubjectIdentityType
from api.domains.rbac.policy import AuthorizationScope
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate

ADDRESS_CLAIM_ATTEMPTS = 5


class CommunicationConnectionConflictError(RuntimeError):
    pass


@dataclass(frozen=True)
class ConnectionCreatedBy:
    """Who connected the Agent, for the Connection's `communication.connection.created` Event."""

    actor: ActorIdentity
    runtime: str


# Observed statuses that represent a stable failure. Repeated retries cycle
# ERROR -> CONNECTING -> ERROR without leaving the failure state; the health
# Domain Event fires only when that boundary is actually crossed (ticket
# AF-273: retries and intermediate timing belong in the journal and metrics).
_FAILURE_STATUSES = {ConnectionObservedStatus.DEGRADED, ConnectionObservedStatus.ERROR}


def _emits_health_event(previous: ConnectionObservedStatus | None, new: ConnectionObservedStatus) -> bool:
    """Debounce health events to entry/exit of a failure state."""
    if new in _FAILURE_STATUSES:
        return (
            previous is not None
            and previous not in _FAILURE_STATUSES
            and previous != ConnectionObservedStatus.CONNECTING
        )
    if new is ConnectionObservedStatus.CONNECTED:
        return previous is None or previous in _FAILURE_STATUSES
    return False


@inject
@singleton
@dataclass
class CommunicationConnectionRepository:
    delegate: PostgresRepositoryDelegate
    operations: CommunicationOperationalRepository | None = None

    def list_active_for_agent(
        self,
        agent_id: UUID,
        authorization_scope: AuthorizationScope,
    ) -> list[CommunicationConnection]:
        with Session(self.delegate.engine) as session:
            query = (
                select(CommunicationConnection)
                .join(Agent, col(Agent.id) == col(CommunicationConnection.agent_id))
                .where(
                    col(CommunicationConnection.agent_id) == agent_id,
                    col(CommunicationConnection.retired_at).is_(None),
                    *agent_scope_predicates(authorization_scope),
                )
                .order_by(
                    col(CommunicationConnection.display_name).asc(),
                    col(CommunicationConnection.id).asc(),
                )
            )
            return list(session.exec(query).all())

    def get_active_in_scope(
        self,
        connection_id: UUID,
        agent_id: UUID,
        authorization_scope: AuthorizationScope,
    ) -> CommunicationConnection | None:
        with Session(self.delegate.engine) as session:
            query = (
                select(CommunicationConnection)
                .join(Agent, col(Agent.id) == col(CommunicationConnection.agent_id))
                .where(
                    col(CommunicationConnection.id) == connection_id,
                    col(CommunicationConnection.agent_id) == agent_id,
                    col(CommunicationConnection.retired_at).is_(None),
                    *agent_scope_predicates(authorization_scope),
                )
            )
            return session.exec(query).one_or_none()

    def first_connection_id_for_identity(
        self,
        organization_id: UUID,
        platform_key: str,
        external_identity: str,
    ) -> UUID | None:
        """The organization's earliest Connection, retired or not, for one provider identity."""
        with Session(self.delegate.engine) as session:
            return session.exec(
                select(CommunicationConnection.id)
                .where(
                    col(CommunicationConnection.organization_id) == organization_id,
                    col(CommunicationConnection.platform_key) == platform_key,
                    col(CommunicationConnection.external_identity) == external_identity,
                )
                .order_by(col(CommunicationConnection.created_at), col(CommunicationConnection.id))
                .limit(1)
            ).one_or_none()

    def get_for_agent(self, connection_id: UUID, agent_id: UUID) -> CommunicationConnection | None:
        """One of an Agent's Connections, retired or not: its history stays readable."""
        with Session(self.delegate.engine) as session:
            return session.exec(
                select(CommunicationConnection).where(
                    col(CommunicationConnection.id) == connection_id,
                    col(CommunicationConnection.agent_id) == agent_id,
                )
            ).one_or_none()

    def get_active(self, connection_id: UUID) -> CommunicationConnection | None:
        with Session(self.delegate.engine) as session:
            return session.exec(
                select(CommunicationConnection).where(
                    col(CommunicationConnection.id) == connection_id,
                    col(CommunicationConnection.retired_at).is_(None),
                )
            ).one_or_none()

    def remember_workspace(self, connection_id: UUID, team_id: str) -> None:
        """Keeps the workspace Slack reported for a Connection; a credential change clears it."""
        with Session(self.delegate.engine) as session:
            session.exec(
                update(CommunicationConnection)
                .where(
                    col(CommunicationConnection.id) == connection_id,
                    col(CommunicationConnection.external_workspace_id).is_(None),
                )
                .values(external_workspace_id=team_id)
            )
            session.commit()

    def related_bot_platform_keys(self, agent: Agent) -> set[str]:
        relation = (
            col(Agent.id) == agent.parent_agent_id
            if agent.parent_agent_id is not None
            else col(Agent.parent_agent_id) == agent.id
        )
        with Session(self.delegate.engine) as session:
            return set(
                session.exec(
                    select(CommunicationConnection.platform_key)
                    .join(Agent, col(Agent.id) == col(CommunicationConnection.agent_id))
                    .where(relation, col(Agent.deleted_at).is_(None), col(CommunicationConnection.retired_at).is_(None))
                ).all()
            )

    def enabled_in_pod(self, agent: Agent) -> list[CommunicationConnection]:
        """The enabled Connections of every Agent sharing this Agent's runtime: its Parent Agent and their Bots."""
        root = agent.parent_agent_id or agent.id
        with Session(self.delegate.engine) as session:
            return list(
                session.exec(
                    select(CommunicationConnection)
                    .join(Agent, col(Agent.id) == col(CommunicationConnection.agent_id))
                    .where(
                        sa.or_(col(Agent.id) == root, col(Agent.parent_agent_id) == root),
                        col(Agent.deleted_at).is_(None),
                        col(CommunicationConnection.enabled).is_(True),
                        col(CommunicationConnection.retired_at).is_(None),
                    )
                ).all()
            )

    def get_active_by_platform_key(self, agent_id: UUID, platform_key: str) -> CommunicationConnection | None:
        with Session(self.delegate.engine) as session:
            return session.exec(
                select(CommunicationConnection).where(
                    col(CommunicationConnection.agent_id) == agent_id,
                    col(CommunicationConnection.platform_key) == platform_key,
                    col(CommunicationConnection.retired_at).is_(None),
                )
            ).one_or_none()

    def list_enabled_by_platform_in_scope(
        self, platform_key: str, authorization_scope: AuthorizationScope
    ) -> list[tuple[CommunicationConnection, str]]:
        """Turned-on Connections of one Platform on the Agents in scope, with each Agent's name."""
        with Session(self.delegate.engine) as session:
            rows = session.exec(
                select(CommunicationConnection, Agent.name)
                .join(Agent, col(Agent.id) == col(CommunicationConnection.agent_id))
                .where(
                    col(CommunicationConnection.platform_key) == platform_key,
                    col(CommunicationConnection.enabled).is_(True),
                    col(CommunicationConnection.retired_at).is_(None),
                    *agent_scope_predicates(authorization_scope),
                )
                .order_by(col(Agent.name).asc(), col(CommunicationConnection.id).asc())
            ).all()
            return [(connection, name) for connection, name in rows]

    def list_enabled_email_page(
        self, *, after_id: UUID | None = None, limit: int = 100
    ) -> list[CommunicationConnection]:
        """Scan only active Email configuration in bounded, stable pages."""
        if limit < 1:
            raise ValueError("Email page size must be positive")
        with Session(self.delegate.engine) as session:
            query = select(CommunicationConnection).where(
                col(CommunicationConnection.platform_key) == "email",
                col(CommunicationConnection.enabled).is_(True),
                col(CommunicationConnection.retired_at).is_(None),
            )
            if after_id is not None:
                query = query.where(col(CommunicationConnection.id) > after_id)
            return list(session.exec(query.order_by(col(CommunicationConnection.id)).limit(limit)).all())

    def record_health(
        self,
        connection_id: UUID,
        status: ConnectionObservedStatus,
        *,
        expected_revision: int | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
        error_details: CommunicationErrorDetails | dict[str, Any] | None = None,
    ) -> None:
        """Record observer health, or revision-guarded active Email configuration health."""
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            if expected_revision is None:
                connection = session.get(CommunicationConnection, connection_id)
            else:
                # Serialize maintenance replicas and ignore configuration changed
                # or disabled while its validation was in flight.
                connection = session.exec(
                    select(CommunicationConnection)
                    .where(
                        col(CommunicationConnection.id) == connection_id,
                        col(CommunicationConnection.platform_key) == "email",
                        col(CommunicationConnection.enabled).is_(True),
                        col(CommunicationConnection.retired_at).is_(None),
                        col(CommunicationConnection.revision) == expected_revision,
                    )
                    .with_for_update()
                ).one_or_none()
            if connection is None or connection.retired_at is not None:
                return
            previous_status = connection.observed_status
            safe_details = CommunicationOperationalRepository.safe_error_details(error_details)
            safe_code = CommunicationOperationalRepository.safe_error_code(error_code) or error_code_from_details(
                safe_details
            )
            safe_message = CommunicationOperationalRepository.safe_error_summary(error_message, details=safe_details)
            serialized_details = safe_details.model_dump(mode="json", exclude_none=True) if safe_details else None
            if (
                expected_revision is not None
                and connection.observed_status == status
                and connection.last_error_code == safe_code
                and connection.last_error_message == safe_message
                and connection.last_error_details == serialized_details
            ):
                # Email configuration health is stable until configuration changes.
                # Keep native observer heartbeat timestamps refreshing independently.
                return
            connection.observed_status = status
            connection.last_health_at = datetime.now(UTC)
            connection.last_error_code = safe_code
            connection.last_error_message = safe_message
            connection.last_error_details = serialized_details
            session.add(connection)
            if previous_status != status and self.operations is not None:
                stage_by_status = {
                    ConnectionObservedStatus.PENDING: CommunicationJournalStage.CONNECTION_CONNECTING,
                    ConnectionObservedStatus.CONNECTING: CommunicationJournalStage.CONNECTION_CONNECTING,
                    ConnectionObservedStatus.CONNECTED: CommunicationJournalStage.CONNECTION_CONNECTED,
                    ConnectionObservedStatus.DEGRADED: CommunicationJournalStage.CONNECTION_DEGRADED,
                    ConnectionObservedStatus.ERROR: CommunicationJournalStage.CONNECTION_ERROR,
                }
                self.operations.stage_journal(
                    session=session,
                    organization_id=connection.organization_id,
                    agent_id=connection.agent_id,
                    connection_id=connection.id,
                    stage=stage_by_status[status],
                    error_code=safe_code,
                    error_summary=safe_message,
                    error_details=safe_details,
                )
                if _emits_health_event(previous_status, status):
                    self.operations.stage_event(
                        session=session,
                        event_name=COMMUNICATION_CONNECTION_HEALTH_CHANGED,
                        organization_id=connection.organization_id,
                        actor=ActorIdentity(
                            type=ActorIdentityType.SYSTEM,
                            id="communications-maintenance" if expected_revision is not None else "runtime-observer",
                        ),
                        subject=SubjectIdentity(
                            type=SubjectIdentityType.AGENT,
                            id=connection.agent_id,
                            organization_id=connection.organization_id,
                        ),
                        payload={
                            "organization_id": connection.organization_id,
                            "agent_id": connection.agent_id,
                            "connection_id": connection.id,
                            "previous_status": self._status_value(previous_status),
                            "new_status": status.value,
                            "error_code": safe_code,
                            "error_summary": safe_message,
                            "error_details": safe_details.model_dump(mode="json", exclude_none=True)
                            if safe_details is not None
                            else None,
                            "actor_display": "Communications Maintenance"
                            if expected_revision is not None
                            else "Runtime Observer",
                            "subject_display": connection.display_name,
                        },
                    )
            session.commit()

    def create(
        self,
        connection: CommunicationConnection,
        *,
        allocate_address: Callable[[UUID], AgentEmailAddress] | None = None,
        created_by: ConnectionCreatedBy | None = None,
    ) -> CommunicationConnection:
        """`created_by` is given when a member connects the Agent to a channel, which records a
        `communication.connection.created` Event; Web Chat's built-in Connection gives none."""
        try:
            with Session(self.delegate.engine) as session:
                first_in_organization = created_by is not None and not self._organization_has_connection(
                    session, connection.organization_id
                )
                session.add(connection)
                session.flush()
                if allocate_address is not None:
                    self._claim_address(session, allocate_address, connection.id)
                if created_by is not None and self.operations is not None:
                    self.operations.stage_event(
                        session=session,
                        event_name=COMMUNICATION_CONNECTION_CREATED,
                        organization_id=connection.organization_id,
                        actor=created_by.actor,
                        subject=SubjectIdentity(
                            type=SubjectIdentityType.AGENT,
                            id=connection.agent_id,
                            organization_id=connection.organization_id,
                        ),
                        payload={
                            "organization_id": connection.organization_id,
                            "agent_id": connection.agent_id,
                            "connection_id": connection.id,
                            "platform_key": connection.platform_key,
                            "runtime": created_by.runtime,
                            "first_in_organization": first_in_organization,
                            "subject_display": connection.display_name,
                        },
                    )
                session.commit()
                session.refresh(connection)
                return connection
        except IntegrityError as exc:
            raise CommunicationConnectionConflictError(self._conflict_detail(exc)) from exc

    @staticmethod
    def _organization_has_connection(session: Session, organization_id: UUID) -> bool:
        """Any Connection the Organization ever made, retired ones included, Web Chat aside."""
        return (
            session.exec(
                select(CommunicationConnection.id)
                .where(
                    col(CommunicationConnection.organization_id) == organization_id,
                    col(CommunicationConnection.platform_key) != CommunicationPlatform.WEB.value,
                )
                .limit(1)
            ).first()
            is not None
        )

    @staticmethod
    def _claim_address(
        session: Session,
        allocate_address: Callable[[UUID], AgentEmailAddress],
        connection_id: UUID,
    ) -> None:
        """Claim a generated address inside the Connection's own transaction.

        Each attempt runs in a savepoint so a local-part collision rolls back only
        the address insert, leaving the Connection row and the outer transaction
        intact for the next generated candidate.
        """
        for attempt in range(ADDRESS_CLAIM_ATTEMPTS):
            savepoint = session.begin_nested()
            try:
                session.add(allocate_address(connection_id))
                session.flush()
            except IntegrityError:
                savepoint.rollback()
                if attempt == ADDRESS_CLAIM_ATTEMPTS - 1:
                    raise
            else:
                savepoint.commit()
                return

    def update(
        self,
        connection: CommunicationConnection,
        *,
        expected_revision: int,
        check_entitlement: Callable[[Session], None] | None = None,
    ) -> CommunicationConnection:
        try:
            with Session(self.delegate.engine) as session:
                if check_entitlement is not None:
                    check_entitlement(session)
                persisted = session.exec(
                    select(CommunicationConnection)
                    .where(
                        col(CommunicationConnection.id) == connection.id,
                        col(CommunicationConnection.retired_at).is_(None),
                    )
                    .with_for_update()
                ).one_or_none()
                if persisted is None or persisted.revision != expected_revision:
                    raise CommunicationConnectionConflictError("Communication Connection changed; refresh and retry")
                values = connection.model_dump(
                    exclude={
                        "id",
                        "created_at",
                        "updated_at",
                        "revision",
                    },
                )
                for field, value in values.items():
                    setattr(persisted, field, value)
                persisted.revision += 1
                persisted.updated_at = datetime.now(UTC)
                session.add(persisted)
                session.commit()
                session.refresh(persisted)
                return persisted
        except IntegrityError as exc:
            raise CommunicationConnectionConflictError(self._conflict_detail(exc)) from exc

    def retire(
        self,
        connection_id: UUID,
        *,
        expected_revision: int,
    ) -> bool:
        with Session(self.delegate.engine) as session:
            connection = session.get(CommunicationConnection, connection_id)
            if connection is None or connection.retired_at is not None:
                return False
            if connection.revision != expected_revision:
                raise CommunicationConnectionConflictError("Communication Connection changed; refresh and retry")
            now = datetime.now(UTC)
            connection.enabled = False
            connection.observed_status = None
            connection.credentials_encrypted = ""
            connection.credential_fingerprint = None
            connection.credential_scope_key = None
            connection.retired_at = now
            connection.updated_at = now
            connection.revision += 1
            session.add(connection)
            session.exec(
                sa.update(CommunicationDelivery)
                .where(
                    col(CommunicationDelivery.connection_id) == connection_id,
                    col(CommunicationDelivery.status).in_(
                        [CommunicationDeliveryStatus.PENDING, CommunicationDeliveryStatus.PROCESSING]
                    ),
                )
                .values(
                    status=CommunicationDeliveryStatus.CANCELLED,
                    completed_at=now,
                    lease_expires_at=None,
                    last_error_code="CONNECTION_RETIRED",
                    last_error_message="Communication Connection was retired",
                )
            )
            session.exec(
                release_agent_email_addresses(now).where(col(AgentEmailAddress.connection_id) == connection_id)
            )
            session.commit()
            return True

    @staticmethod
    def _conflict_detail(exc: IntegrityError) -> str:
        message = str(exc).lower()
        if "uq_communication_connection_default_target" in message:
            return "This Agent already has a default delivery target; clear it before selecting another"
        if "uq_communication_connection_active_platform" in message:
            return "This Agent already has a Connection on this platform; remove it before adding another"
        if "uq_communication_connection_active_telegram" in message:
            return "This Agent already has a Telegram connection; remove it before adding another"
        if "uq_communication_connection_active_name" in message:
            return "An active Communication Connection already uses this display name"
        if "uq_communication_connection_credential" in message:
            return "These platform credentials are already assigned within their allowed scope"
        return "Communication Connection conflicts with existing data"

    @staticmethod
    def _status_value(status: ConnectionObservedStatus | None) -> str | None:
        return status.value if status is not None else None

    @staticmethod
    def _actor_display(actor: ActorIdentity) -> str:
        if actor.type == ActorIdentityType.SYSTEM:
            return "Communications Supervisor"
        return str(actor.id)
