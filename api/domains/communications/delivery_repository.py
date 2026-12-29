from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import UUID, uuid7

import sqlalchemy as sa
from injector import inject, singleton
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import aliased
from sqlmodel import Session, col, select

from api.domains.agents.models import Agent, AgentStatus
from api.domains.communications.error_details import (
    AGENT_DOWN,
    AGENT_INTERRUPTED,
    error_code_from_details,
    normalize_communication_error,
)
from api.domains.communications.models import (
    AcceptedCommunicationRead,
    CommunicationConnection,
    CommunicationDelivery,
    CommunicationDeliveryStatus,
    CommunicationDirection,
    CommunicationErrorDetails,
    CommunicationJournalStage,
    CommunicationPlatform,
    ConversationLocation,
    NormalizedCommunicationEnvelope,
    OutboundCommunicationEnvelope,
    RuntimeDeliveryRead,
    RuntimeLeaseRenewal,
    RuntimeReplyCreate,
)
from api.domains.communications.operations import CommunicationOperationalRepository
from api.domains.communications.transport import GATEWAY_PLATFORM_KEYS, require_gateway_transport
from api.domains.conversations.models import (
    AgentChatMessage,
    ConversationType,
    MessageDirection,
)
from api.domains.events.catalog import (
    COMMUNICATION_DELIVERY_DEAD_LETTERED,
    COMMUNICATION_DELIVERY_RECOVERED,
    COMMUNICATION_DELIVERY_RETRY_REQUESTED,
)
from api.domains.events.models import ActorIdentity, ActorIdentityType, SubjectIdentity, SubjectIdentityType
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate


class CommunicationDeliveryRetryError(RuntimeError):
    pass


class CommunicationDeliveryCancelledError(RuntimeError):
    pass


# Where an inbound envelope's provider metadata records the bytes of files it holds
# against its Connection's storage budget.
HELD_FILE_BYTES_KEY = "held_file_bytes"
_UNFINISHED = (CommunicationDeliveryStatus.PENDING, CommunicationDeliveryStatus.PROCESSING)


@dataclass(frozen=True)
class InboundHold:
    """Accept a message whose files are still being stored, without delivering it yet.

    Its place and its bytes are taken in the transaction that holds the Connection
    row: a retry of the same message finds it accepted and stores nothing, and no
    other message to the Connection can count on the same budget. The Runtime
    cannot claim it before `release_held_inbound`, or before `duration` has passed
    since that transaction took the row if release never comes.
    """

    duration: timedelta
    budget_window: timedelta
    # Given the bytes the Connection's messages hold within `budget_window`, the message to hold.
    reserve: Callable[[int], NormalizedCommunicationEnvelope]


@dataclass(frozen=True)
class HeldInbound:
    accepted: AcceptedCommunicationRead
    # Names the hold this acceptance placed, for `release_held_inbound`. None when the
    # message had been accepted before: nothing was held or reserved for it this time.
    until: datetime | None


_BLOCKING_OUTBOUND_STATUSES = (
    CommunicationDeliveryStatus.PENDING,
    CommunicationDeliveryStatus.PROCESSING,
    CommunicationDeliveryStatus.DEAD_LETTERED,
)


@inject
@singleton
@dataclass
class CommunicationDeliveryRepository:
    delegate: PostgresRepositoryDelegate
    operations: CommunicationOperationalRepository | None = None

    def accept_inbound(
        self,
        *,
        connection_id: UUID,
        envelope: NormalizedCommunicationEnvelope,
    ) -> AcceptedCommunicationRead:
        return self._accept_inbound(connection_id, envelope, None).accepted

    def accept_held_inbound(
        self,
        *,
        connection_id: UUID,
        envelope: NormalizedCommunicationEnvelope,
        hold: InboundHold,
    ) -> HeldInbound:
        return self._accept_inbound(connection_id, envelope, hold)

    def _accept_inbound(
        self,
        connection_id: UUID,
        envelope: NormalizedCommunicationEnvelope,
        hold: InboundHold | None,
    ) -> HeldInbound:
        now = datetime.now(UTC)
        with Session(self.delegate.engine) as session:
            connection = session.exec(
                select(CommunicationConnection)
                .where(col(CommunicationConnection.id) == connection_id)
                .with_for_update()
            ).one_or_none()
            if connection is None or connection.retired_at is not None or not connection.enabled:
                raise LookupError("Communication Connection is unavailable")
            agent = session.get(Agent, connection.agent_id)
            if agent is None or agent.deleted_at is not None:
                raise LookupError("Agent is unavailable")

            message_values = self._message_values(
                agent=agent,
                connection_id=connection_id,
                envelope=envelope,
                now=now,
            )
            message_insert = (
                insert(AgentChatMessage)
                .values(message_values)
                .on_conflict_do_nothing(
                    index_elements=["connection_id", "openclaw_msg_id"],
                    index_where=sa.text("connection_id IS NOT NULL"),
                )
                .returning(cast(Any, AgentChatMessage.id))
            )
            inserted_message = session.exec(message_insert).one_or_none()
            duplicate = inserted_message is None
            if inserted_message is None:
                # From here the envelope carries the names the canonical message ended up
                # with, so a delivery backfilled from it can never disagree with the message.
                message_id, envelope = self._backfill_message_names(session, connection_id, envelope)
            else:
                message_id = cast(UUID, inserted_message[0])

            existing = session.exec(
                select(CommunicationDelivery).where(
                    col(CommunicationDelivery.connection_id) == connection_id,
                    col(CommunicationDelivery.direction) == CommunicationDirection.INBOUND,
                    col(CommunicationDelivery.idempotency_key) == envelope.provider_message_id,
                )
            ).one_or_none()
            if existing is not None:
                accepted = AcceptedCommunicationRead(
                    message_id=message_id,
                    delivery_id=existing.id,
                    status=existing.status,
                    duplicate=True,
                )
                adds_names = self._adds_names(existing.envelope, envelope)
                # The delivery row is never waited for while this transaction has the
                # Connection row: a reply being queued holds the delivery and then needs
                # the Connection, and the two would deadlock.
                session.commit()
                if adds_names:
                    self._backfill_delivery(accepted.delivery_id, envelope)
                return HeldInbound(accepted, None)

            available_at = now
            if hold is not None:
                # The hold runs from here, not from when the caller asked: waiting for the
                # Connection row must not use up the time the caller has to store files.
                held_at = datetime.now(UTC)
                # The caller builds the held message from the one it was sent; the names
                # the canonical message already has stay.
                held = hold.reserve(self._held_file_bytes(session, connection_id, held_at - hold.budget_window))
                envelope = held.model_copy(update={"sender": envelope.sender, "location": envelope.location})
                available_at = held_at + hold.duration
            delivery_status = (
                CommunicationDeliveryStatus.PENDING
                if agent.status == AgentStatus.RUNNING
                else CommunicationDeliveryStatus.UNAVAILABLE
            )
            delivery = CommunicationDelivery(
                organization_id=agent.organization_id,
                agent_id=agent.id,
                connection_id=connection_id,
                message_id=message_id,
                direction=CommunicationDirection.INBOUND,
                status=delivery_status,
                idempotency_key=envelope.provider_message_id,
                ordering_key=self.ordering_key(connection_id, envelope),
                available_at=available_at,
                completed_at=now if delivery_status == CommunicationDeliveryStatus.UNAVAILABLE else None,
                last_error_code="AGENT_STOPPED" if delivery_status == CommunicationDeliveryStatus.UNAVAILABLE else None,
                last_error_message="Agent was not running when the message arrived"
                if delivery_status == CommunicationDeliveryStatus.UNAVAILABLE
                else None,
                envelope=envelope.model_dump(mode="json"),
            )
            session.add(delivery)
            if self.operations is not None:
                self.operations.stage_journal(
                    session=session,
                    organization_id=delivery.organization_id,
                    agent_id=delivery.agent_id,
                    connection_id=delivery.connection_id,
                    delivery_id=delivery.id,
                    stage=CommunicationJournalStage.QUEUED,
                    attempt_number=1 if delivery.status == CommunicationDeliveryStatus.PENDING else 0,
                    error_code=delivery.last_error_code,
                    error_summary=delivery.last_error_message,
                )
            session.commit()
            session.refresh(delivery)
            return HeldInbound(
                AcceptedCommunicationRead(
                    message_id=message_id,
                    delivery_id=delivery.id,
                    status=delivery.status,
                    duplicate=duplicate,
                ),
                delivery.available_at if hold is not None else None,
            )

    def claim_next_inbound(
        self,
        *,
        agent_id: UUID,
        lease_seconds: int = 120,
        max_attempts: int = 5,
        reclaim_expired: bool = True,
    ) -> RuntimeDeliveryRead | None:
        if reclaim_expired:
            self.reclaim_expired_inbound(
                agent_id=agent_id,
                max_attempts=max_attempts,
            )
        now = datetime.now(UTC)
        active_ordering = aliased(CommunicationDelivery)
        question = aliased(CommunicationDelivery)
        asked_at = (
            select(sa.func.max(col(question.created_at)))
            .where(
                col(question.ordering_key) == col(active_ordering.ordering_key),
                col(question.direction) == CommunicationDirection.OUTBOUND,
                col(question.envelope)["source_delivery_id"].astext == sa.cast(col(active_ordering.id), sa.Text),
                col(question.envelope)["approval"].astext.is_not(None),
            )
            .correlate(active_ordering)
            .scalar_subquery()
        )
        with Session(self.delegate.engine) as session:
            query = select(CommunicationDelivery).where(
                col(CommunicationDelivery.agent_id) == agent_id,
                col(CommunicationDelivery.direction) == CommunicationDirection.INBOUND,
                col(CommunicationDelivery.status) == CommunicationDeliveryStatus.PENDING,
                col(CommunicationDelivery.available_at) <= now,
                # An in-flight delivery holds its ordering key so a thread
                # never runs two turns at once -- unless its run is parked
                # awaiting a human answer, which can only arrive as a later
                # message on this very thread. Claiming that answer is what
                # unblocks the run, so it must not be blocked by it. A message
                # from before the latest question answers nothing and waits.
                ~sa.exists().where(
                    col(active_ordering.ordering_key) == col(CommunicationDelivery.ordering_key),
                    col(active_ordering.status) == CommunicationDeliveryStatus.PROCESSING,
                    sa.or_(
                        col(active_ordering.awaiting_input).is_(False),
                        asked_at.is_(None),
                        col(CommunicationDelivery.created_at) <= asked_at,
                    ),
                ),
            )
            query = query.join(
                CommunicationConnection,
                col(CommunicationConnection.id) == col(CommunicationDelivery.connection_id),
            ).where(
                col(CommunicationConnection.platform_key).in_(GATEWAY_PLATFORM_KEYS),
            )
            query = (
                query.order_by(
                    col(CommunicationDelivery.available_at).asc(),
                    col(CommunicationDelivery.created_at).asc(),
                    col(CommunicationDelivery.id).asc(),
                )
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            delivery = session.exec(query).one_or_none()
            if delivery is None:
                session.commit()
                return None
            delivery.status = CommunicationDeliveryStatus.PROCESSING
            delivery.claimed_at = now
            delivery.lease_expires_at = now + timedelta(seconds=lease_seconds)
            # A freshly claimed delivery is running, not parked: it re-blocks
            # its ordering key until it completes or reports otherwise.
            delivery.awaiting_input = False
            delivery.attempt_count += 1
            session.add(delivery)
            if self.operations is not None:
                self.operations.stage_journal(
                    session=session,
                    organization_id=delivery.organization_id,
                    agent_id=delivery.agent_id,
                    connection_id=delivery.connection_id,
                    delivery_id=delivery.id,
                    stage=CommunicationJournalStage.AGENT_CLAIMED,
                    attempt_number=delivery.attempt_count,
                )
            session.commit()
            session.refresh(delivery)
            return RuntimeDeliveryRead(
                delivery_id=delivery.id,
                message_id=delivery.message_id,
                connection_id=delivery.connection_id,
                attempt_count=delivery.attempt_count,
                envelope=NormalizedCommunicationEnvelope.model_validate(delivery.envelope),
            )

    def release_held_inbound(
        self, delivery_id: UUID, held_until: datetime, envelope: NormalizedCommunicationEnvelope
    ) -> bool:
        """Deliver a held message as `envelope`, under the names the delivery already has.

        Those are the canonical message's, or one a retry supplied meanwhile. The
        caller's names only fill a gap.

        False once the Runtime has had it: the hold lapsed and it was claimed as it
        stood, so what the Agent was told stays, and so does any retry backoff.
        """
        with Session(self.delegate.engine) as session:
            delivery = session.exec(
                select(CommunicationDelivery)
                .where(
                    col(CommunicationDelivery.id) == delivery_id,
                    col(CommunicationDelivery.direction) == CommunicationDirection.INBOUND,
                    col(CommunicationDelivery.available_at) == held_until,
                    col(CommunicationDelivery.attempt_count) == 0,
                )
                .with_for_update()
            ).one_or_none()
            if delivery is None:
                return False
            released = envelope.model_dump(mode="json")
            for part in ("sender", "location"):
                known = (delivery.envelope.get(part) or {}).get("display_name")
                if known is not None:
                    released[part]["display_name"] = known
            delivery.envelope = released
            delivery.available_at = datetime.now(UTC)
            session.add(delivery)
            session.commit()
            return True

    @staticmethod
    def _held_file_bytes(session: Session, connection_id: UUID, since: datetime) -> int:
        """Bytes of files the Connection's inbound messages accepted since `since` hold against its budget."""
        total = session.connection().execute(
            sa.text(
                "SELECT COALESCE(SUM((envelope->'provider_metadata'->>:key)::bigint), 0) "
                "FROM communication_delivery "
                "WHERE connection_id = :connection_id AND direction = :direction AND created_at >= :since"
            ),
            {
                "key": HELD_FILE_BYTES_KEY,
                "connection_id": connection_id,
                "direction": CommunicationDirection.INBOUND.value,
                "since": since,
            },
        )
        return int(total.scalar_one())

    def find_active_inbound_delivery(
        self,
        *,
        connection_id: UUID,
        ordering_key: str,
    ) -> UUID | None:
        """Return the most recent still-in-flight inbound delivery for a thread.

        Used to resolve "the turn currently generating a reply" for a stop
        request, which only ever has the thread identity to go on.
        """
        with Session(self.delegate.engine) as session:
            return session.exec(
                select(CommunicationDelivery.id)
                .where(
                    col(CommunicationDelivery.connection_id) == connection_id,
                    col(CommunicationDelivery.direction) == CommunicationDirection.INBOUND,
                    col(CommunicationDelivery.ordering_key) == ordering_key,
                    col(CommunicationDelivery.status).in_(
                        (CommunicationDeliveryStatus.PENDING, CommunicationDeliveryStatus.PROCESSING)
                    ),
                )
                .order_by(
                    sa.case(
                        (col(CommunicationDelivery.status) == CommunicationDeliveryStatus.PROCESSING, 0),
                        else_=1,
                    ),
                    col(CommunicationDelivery.created_at).desc(),
                )
                .limit(1)
            ).one_or_none()

    def latest_claimed_inbound(
        self, *, agent_id: UUID, ordering_key: str, platform_key: str, since: datetime
    ) -> tuple[CommunicationDelivery, CommunicationConnection] | None:
        """The newest inbound message on a thread that the Agent's runtime picked up since a moment.

        Answers "who is this Agent talking to in this conversation right now" for a chat grant;
        only a delivery the runtime actually claimed counts, and only on the named platform.
        """
        with Session(self.delegate.engine) as session:
            row = session.exec(
                select(CommunicationDelivery, CommunicationConnection)
                .join(
                    CommunicationConnection,
                    col(CommunicationConnection.id) == col(CommunicationDelivery.connection_id),
                )
                .where(
                    col(CommunicationDelivery.agent_id) == agent_id,
                    col(CommunicationConnection.agent_id) == agent_id,
                    col(CommunicationConnection.platform_key) == platform_key,
                    col(CommunicationDelivery.direction) == CommunicationDirection.INBOUND,
                    col(CommunicationDelivery.ordering_key) == ordering_key,
                    col(CommunicationDelivery.claimed_at) >= since,
                )
                .order_by(col(CommunicationDelivery.claimed_at).desc())
                .limit(1)
            ).one_or_none()
            if row is None:
                return None
            session.expunge_all()
            return row[0], row[1]

    def request_cancel(self, delivery_id: UUID, *, agent_id: UUID) -> CommunicationDeliveryStatus | None:
        """Mark an inbound delivery for cancellation.

        A delivery still PENDING (not yet claimed by the Runtime) is
        cancelled immediately — there is nothing in flight to interrupt. A
        PROCESSING delivery is only flagged; the caller pushes the actual
        interrupt to the Runtime pod (see
        CommunicationsGatewayService.request_cancel_delivery), and this flag
        makes that delivery's eventual completion terminal instead of
        retried (see `_apply_completion`) even if the push never lands.

        Returns the delivery's resulting status, or None if there was
        nothing left to cancel.
        """
        now = datetime.now(UTC)
        with Session(self.delegate.engine) as session:
            delivery = session.exec(
                select(CommunicationDelivery)
                .where(
                    col(CommunicationDelivery.id) == delivery_id,
                    col(CommunicationDelivery.agent_id) == agent_id,
                    col(CommunicationDelivery.direction) == CommunicationDirection.INBOUND,
                    col(CommunicationDelivery.status).in_(
                        (CommunicationDeliveryStatus.PENDING, CommunicationDeliveryStatus.PROCESSING)
                    ),
                )
                .with_for_update()
            ).one_or_none()
            if delivery is None:
                return None
            delivery.cancel_requested_at = now
            if delivery.status == CommunicationDeliveryStatus.PENDING:
                delivery.status = CommunicationDeliveryStatus.CANCELLED
                delivery.completed_at = now
                delivery.last_error_code = "CANCELLED"
                delivery.last_error_message = "Cancelled by user"
            session.add(delivery)
            session.commit()
            return delivery.status

    def reclaim_expired_inbound(
        self,
        *,
        agent_id: UUID,
        max_attempts: int = 5,
    ) -> list[RuntimeDeliveryRead]:
        """Reclaim stale runtime leases and return newly terminal deliveries."""
        now = datetime.now(UTC)
        dead_lettered: list[RuntimeDeliveryRead] = []
        reclaimed: list[CommunicationDelivery] = []
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            query = select(CommunicationDelivery).where(
                col(CommunicationDelivery.agent_id) == agent_id,
                col(CommunicationDelivery.direction) == CommunicationDirection.INBOUND,
                col(CommunicationDelivery.status) == CommunicationDeliveryStatus.PROCESSING,
                col(CommunicationDelivery.lease_expires_at) < now,
            )
            query = query.join(
                CommunicationConnection,
                col(CommunicationConnection.id) == col(CommunicationDelivery.connection_id),
            ).where(
                col(CommunicationConnection.platform_key).in_(GATEWAY_PLATFORM_KEYS),
            )
            expired = session.exec(query.with_for_update(skip_locked=True)).all()
            for stale in expired:
                if self._is_web_chat(session, stale):
                    self._end_web_chat_delivery(session, stale, AGENT_INTERRUPTED, now=now)
                else:
                    self._apply_completion(
                        stale,
                        succeeded=False,
                        now=now,
                        max_attempts=max_attempts,
                        error_code="LEASE_EXPIRED",
                        error_message="Runtime did not complete this delivery before its claim lease expired",
                        error_details=None,
                    )
                    session.add(stale)
                    self._stage_completion_journal(session, stale, now=now)
                reclaimed.append(stale)
                if stale.status == CommunicationDeliveryStatus.DEAD_LETTERED:
                    dead_lettered.append(
                        RuntimeDeliveryRead(
                            delivery_id=stale.id,
                            message_id=stale.message_id,
                            connection_id=stale.connection_id,
                            attempt_count=stale.attempt_count,
                            envelope=NormalizedCommunicationEnvelope.model_validate(stale.envelope),
                        )
                    )
            session.commit()
        for stale in reclaimed:
            self._record_completion_metric(stale)
        return dead_lettered

    def agents_with_waiting_web_chat(self, *, accepted_before: datetime) -> list[UUID]:
        with Session(self.delegate.engine) as session:
            query = self._unfinished_web_chat(
                select(CommunicationDelivery.agent_id).distinct(), _UNFINISHED, accepted_before
            )
            return list(session.exec(query).all())

    def interrupt_web_chat(self, agent_id: UUID) -> list[UUID]:
        return self._end_web_chat(agent_id, (CommunicationDeliveryStatus.PROCESSING,))

    def end_waiting_web_chat(self, agent_id: UUID, *, accepted_before: datetime) -> list[UUID]:
        return self._end_web_chat(agent_id, _UNFINISHED, accepted_before)

    def _end_web_chat(
        self,
        agent_id: UUID,
        statuses: tuple[CommunicationDeliveryStatus, ...],
        accepted_before: datetime | None = None,
    ) -> list[UUID]:
        now = datetime.now(UTC)
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            query = self._unfinished_web_chat(select(CommunicationDelivery), statuses, accepted_before).where(
                col(CommunicationDelivery.agent_id) == agent_id
            )
            deliveries = session.exec(query.with_for_update(of=CommunicationDelivery)).all()
            for delivery in deliveries:
                answering = delivery.status == CommunicationDeliveryStatus.PROCESSING
                self._end_web_chat_delivery(session, delivery, AGENT_INTERRUPTED if answering else AGENT_DOWN, now=now)
            session.commit()
        for delivery in deliveries:
            self._record_completion_metric(delivery)
        return [delivery.id for delivery in deliveries]

    @staticmethod
    def _unfinished_web_chat(
        query: Any, statuses: tuple[CommunicationDeliveryStatus, ...], accepted_before: datetime | None
    ) -> Any:
        query = query.join(
            CommunicationConnection, col(CommunicationConnection.id) == col(CommunicationDelivery.connection_id)
        ).where(
            col(CommunicationConnection.platform_key) == CommunicationPlatform.WEB.value,
            col(CommunicationDelivery.direction) == CommunicationDirection.INBOUND,
            col(CommunicationDelivery.status).in_(statuses),
        )
        return (
            query if accepted_before is None else query.where(col(CommunicationDelivery.created_at) < accepted_before)
        )

    @staticmethod
    def _is_web_chat(session: Session, delivery: CommunicationDelivery) -> bool:
        connection = session.get(CommunicationConnection, delivery.connection_id)
        return connection is not None and connection.platform_key == CommunicationPlatform.WEB.value

    def _end_web_chat_delivery(
        self, session: Session, delivery: CommunicationDelivery, code: str, *, now: datetime
    ) -> None:
        error = normalize_communication_error(error_code=code, operation="runtime_processing")
        self._apply_completion(
            delivery,
            succeeded=False,
            now=now,
            max_attempts=0,
            error_code=error.code,
            error_message=error.summary,
            error_details=error.details,
        )
        session.add(delivery)
        self._stage_completion_journal(session, delivery, now=now, error_details=error.details)

    def renew_runtime_delivery_lease(
        self,
        delivery_id: UUID,
        *,
        agent_id: UUID,
        lease_seconds: int = 120,
        awaiting_input: bool = False,
        approval_answered: bool = False,
    ) -> RuntimeLeaseRenewal | None:
        """Extend a live runtime claim without allowing an expired claim to revive.

        The runtime reports whether this claim's run is parked awaiting a human
        answer on every heartbeat, so the flag re-converges even if a single
        transition call is lost.
        """
        now = datetime.now(UTC)
        with Session(self.delegate.engine) as session:
            delivery = session.exec(
                select(CommunicationDelivery)
                .join(
                    CommunicationConnection, col(CommunicationConnection.id) == col(CommunicationDelivery.connection_id)
                )
                .where(
                    col(CommunicationConnection.platform_key).in_(GATEWAY_PLATFORM_KEYS),
                    col(CommunicationDelivery.id) == delivery_id,
                    col(CommunicationDelivery.agent_id) == agent_id,
                    col(CommunicationDelivery.direction) == CommunicationDirection.INBOUND,
                    col(CommunicationDelivery.status) == CommunicationDeliveryStatus.PROCESSING,
                    col(CommunicationDelivery.lease_expires_at) > now,
                )
                .with_for_update()
            ).one_or_none()
            if delivery is None:
                return None
            delivery.lease_expires_at = now + timedelta(seconds=lease_seconds)
            delivery.awaiting_input = awaiting_input
            session.add(delivery)
            if approval_answered:
                self._stage_approval(session, delivery, CommunicationJournalStage.APPROVAL_ANSWERED)
            session.commit()
            return RuntimeLeaseRenewal(cancel_requested=delivery.cancel_requested_at is not None)

    def _stage_approval(
        self, session: Session, delivery: CommunicationDelivery, stage: CommunicationJournalStage
    ) -> None:
        if self.operations is not None:
            self.operations.stage_journal(
                session=session,
                organization_id=delivery.organization_id,
                agent_id=delivery.agent_id,
                connection_id=delivery.connection_id,
                delivery_id=delivery.id,
                stage=stage,
                attempt_number=delivery.attempt_count,
            )

    def set_live(self, delivery_id: UUID, *, agent_id: UUID, text: str | None, status: str | None) -> bool:
        """Store what a live, uncancelled runtime claim is writing and doing."""
        now = datetime.now(UTC)
        with Session(self.delegate.engine) as session:
            delivery = session.exec(
                select(CommunicationDelivery)
                .join(
                    CommunicationConnection, col(CommunicationConnection.id) == col(CommunicationDelivery.connection_id)
                )
                .where(
                    col(CommunicationConnection.platform_key).in_(GATEWAY_PLATFORM_KEYS),
                    col(CommunicationDelivery.id) == delivery_id,
                    col(CommunicationDelivery.agent_id) == agent_id,
                    col(CommunicationDelivery.direction) == CommunicationDirection.INBOUND,
                    col(CommunicationDelivery.status) == CommunicationDeliveryStatus.PROCESSING,
                    col(CommunicationDelivery.cancel_requested_at).is_(None),
                    col(CommunicationDelivery.lease_expires_at) > now,
                )
                .with_for_update()
            ).one_or_none()
            if delivery is None:
                return False
            delivery.live_text = text
            delivery.live_status = status
            session.add(delivery)
            session.commit()
            return True

    def enqueue_runtime_reply(
        self,
        *,
        agent_id: UUID,
        source_delivery_id: UUID,
        reply: RuntimeReplyCreate,
    ) -> UUID:
        now = datetime.now(UTC)
        with Session(self.delegate.engine) as session:
            source = session.exec(
                select(CommunicationDelivery)
                .where(
                    col(CommunicationDelivery.id) == source_delivery_id,
                    col(CommunicationDelivery.agent_id) == agent_id,
                    col(CommunicationDelivery.direction) == CommunicationDirection.INBOUND,
                )
                .with_for_update()
            ).one_or_none()
            if source is None:
                raise LookupError("Source Communication Delivery not found")
            connection = session.get(CommunicationConnection, source.connection_id)
            if connection is None:
                raise LookupError("Communication Connection not found")
            require_gateway_transport(connection.platform_key)
            if source.cancel_requested_at is not None or source.status == CommunicationDeliveryStatus.CANCELLED:
                raise CommunicationDeliveryCancelledError("Source Communication Delivery was cancelled")
            existing = session.exec(
                select(CommunicationDelivery).where(
                    col(CommunicationDelivery.connection_id) == source.connection_id,
                    col(CommunicationDelivery.direction) == CommunicationDirection.OUTBOUND,
                    col(CommunicationDelivery.idempotency_key) == reply.idempotency_key,
                )
            ).one_or_none()
            if existing is not None:
                return existing.id

            inbound = NormalizedCommunicationEnvelope.model_validate(source.envelope)
            outbound = OutboundCommunicationEnvelope(
                source_delivery_id=source.id,
                location=inbound.location,
                text=reply.text,
                attachments=reply.attachments,
                reply_to_provider_message_id=inbound.provider_message_id,
                provider_metadata=inbound.provider_metadata,
                approval=reply.approval,
            )
            message = AgentChatMessage(
                agent_id=agent_id,
                connection_id=source.connection_id,
                openclaw_msg_id=f"outbound:{reply.idempotency_key}",
                session_key=source.ordering_key,
                channel_id=inbound.location.id,
                thread_id=inbound.location.thread_id,
                channel_name=inbound.location.display_name,
                direction=MessageDirection.OUTBOUND,
                conversation_type=ConversationType(inbound.location.type),
                content=reply.text,
                occurred_at=now,
            )
            session.add(message)
            session.flush()
            delivery = CommunicationDelivery(
                organization_id=source.organization_id,
                agent_id=agent_id,
                connection_id=source.connection_id,
                message_id=message.id,
                direction=CommunicationDirection.OUTBOUND,
                status=CommunicationDeliveryStatus.PENDING,
                idempotency_key=reply.idempotency_key,
                ordering_key=source.ordering_key,
                available_at=now,
                envelope=outbound.model_dump(mode="json"),
            )
            session.add(delivery)
            source.live_text = None
            source.live_status = None
            session.add(source)
            if reply.approval is not None:
                self._stage_approval(session, source, CommunicationJournalStage.APPROVAL_REQUESTED)
            if self.operations is not None:
                self.operations.stage_journal(
                    session=session,
                    organization_id=delivery.organization_id,
                    agent_id=delivery.agent_id,
                    connection_id=delivery.connection_id,
                    delivery_id=delivery.id,
                    stage=CommunicationJournalStage.REPLY_QUEUED,
                    attempt_number=1,
                )
            session.commit()
            session.refresh(delivery)
            return delivery.id

    def claim_next_outbound(
        self,
        *,
        lease_seconds: int = 120,
    ) -> CommunicationDelivery | None:
        now = datetime.now(UTC)
        earlier_outbound = aliased(CommunicationDelivery)
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            reclaim = sa.update(CommunicationDelivery).where(
                col(CommunicationDelivery.direction) == CommunicationDirection.OUTBOUND,
                col(CommunicationDelivery.status) == CommunicationDeliveryStatus.PROCESSING,
                col(CommunicationDelivery.lease_expires_at) < now,
            )
            gateway_connection_ids = select(CommunicationConnection.id).where(
                col(CommunicationConnection.platform_key).in_(GATEWAY_PLATFORM_KEYS),
            )
            reclaim = reclaim.where(col(CommunicationDelivery.connection_id).in_(gateway_connection_ids))
            session.exec(
                reclaim.values(status=CommunicationDeliveryStatus.PENDING, claimed_at=None, lease_expires_at=None)
            )
            query = (
                select(CommunicationDelivery)
                .join(
                    CommunicationConnection,
                    col(CommunicationConnection.id) == col(CommunicationDelivery.connection_id),
                )
                .where(
                    col(CommunicationDelivery.direction) == CommunicationDirection.OUTBOUND,
                    col(CommunicationDelivery.status) == CommunicationDeliveryStatus.PENDING,
                    col(CommunicationDelivery.available_at) <= now,
                    col(CommunicationConnection.enabled).is_(True),
                    col(CommunicationConnection.retired_at).is_(None),
                    # A conversation is a single ordered stream. A later
                    # reply cannot overtake an earlier pending, in-flight, or
                    # dead-lettered delivery; retrying that earlier row is the
                    # explicit operator decision that releases it.
                    ~sa.exists().where(
                        col(earlier_outbound.connection_id) == col(CommunicationDelivery.connection_id),
                        col(earlier_outbound.direction) == CommunicationDirection.OUTBOUND,
                        col(earlier_outbound.ordering_key) == col(CommunicationDelivery.ordering_key),
                        sa.or_(
                            col(earlier_outbound.created_at) < col(CommunicationDelivery.created_at),
                            sa.and_(
                                col(earlier_outbound.created_at) == col(CommunicationDelivery.created_at),
                                col(earlier_outbound.id) < col(CommunicationDelivery.id),
                            ),
                        ),
                        col(earlier_outbound.status).in_(_BLOCKING_OUTBOUND_STATUSES),
                    ),
                )
            )
            query = query.where(
                col(CommunicationConnection.platform_key).in_(GATEWAY_PLATFORM_KEYS),
            )
            delivery = session.exec(
                query.order_by(
                    col(CommunicationDelivery.available_at).asc(),
                    col(CommunicationDelivery.created_at).asc(),
                    col(CommunicationDelivery.id).asc(),
                )
                .limit(1)
                .with_for_update(skip_locked=True)
            ).one_or_none()
            if delivery is None:
                session.commit()
                return None
            delivery.status = CommunicationDeliveryStatus.PROCESSING
            delivery.claimed_at = now
            delivery.lease_expires_at = now + timedelta(seconds=lease_seconds)
            delivery.attempt_count += 1
            session.add(delivery)
            if self.operations is not None:
                self.operations.stage_journal(
                    session=session,
                    organization_id=delivery.organization_id,
                    agent_id=delivery.agent_id,
                    connection_id=delivery.connection_id,
                    delivery_id=delivery.id,
                    stage=CommunicationJournalStage.PROVIDER_DELIVERY_ATTEMPTED,
                    attempt_number=delivery.attempt_count,
                )
            session.commit()
            return delivery

    @staticmethod
    def select_inbound(source_id: UUID, agent_id: UUID) -> Any:
        """The one way to address an Agent's inbound delivery by id."""
        return select(CommunicationDelivery).where(
            col(CommunicationDelivery.id) == source_id,
            col(CommunicationDelivery.agent_id) == agent_id,
            col(CommunicationDelivery.direction) == CommunicationDirection.INBOUND,
        )

    def complete_outbound(
        self,
        delivery_id: UUID,
        *,
        provider_message_id: str | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
        error_details: CommunicationErrorDetails | dict[str, Any] | None = None,
        max_attempts: int = 5,
    ) -> bool:
        now = datetime.now(UTC)
        with Session(self.delegate.engine) as session:
            delivery = session.exec(
                select(CommunicationDelivery)
                .join(
                    CommunicationConnection, col(CommunicationConnection.id) == col(CommunicationDelivery.connection_id)
                )
                .where(
                    col(CommunicationConnection.platform_key).in_(GATEWAY_PLATFORM_KEYS),
                    col(CommunicationDelivery.id) == delivery_id,
                    col(CommunicationDelivery.direction) == CommunicationDirection.OUTBOUND,
                    col(CommunicationDelivery.status) == CommunicationDeliveryStatus.PROCESSING,
                )
                .with_for_update()
            ).one_or_none()
            if delivery is None:
                return False
            self._apply_completion(
                delivery,
                succeeded=provider_message_id is not None,
                now=now,
                max_attempts=max_attempts,
                error_code=error_code,
                error_message=error_message,
                error_details=error_details,
            )
            delivery.provider_message_id = provider_message_id
            session.add(delivery)
            self._stage_completion_journal(session, delivery, now=now, error_details=error_details)
            session.commit()
            self._record_completion_metric(delivery)
            return True

    def complete_runtime_delivery(
        self,
        delivery_id: UUID,
        *,
        agent_id: UUID,
        succeeded: bool,
        error_code: str | None = None,
        error_message: str | None = None,
        error_details: CommunicationErrorDetails | dict[str, Any] | None = None,
        max_attempts: int = 5,
    ) -> bool:
        now = datetime.now(UTC)
        with Session(self.delegate.engine) as session:
            delivery = session.exec(
                select(CommunicationDelivery)
                .join(
                    CommunicationConnection, col(CommunicationConnection.id) == col(CommunicationDelivery.connection_id)
                )
                .where(
                    col(CommunicationConnection.platform_key).in_(GATEWAY_PLATFORM_KEYS),
                    col(CommunicationDelivery.id) == delivery_id,
                    col(CommunicationDelivery.agent_id) == agent_id,
                    col(CommunicationDelivery.direction) == CommunicationDirection.INBOUND,
                    col(CommunicationDelivery.status) == CommunicationDeliveryStatus.PROCESSING,
                )
                .with_for_update()
            ).one_or_none()
            if delivery is None:
                return False
            if error_code == AGENT_INTERRUPTED and self._is_web_chat(session, delivery):
                max_attempts = 0
            self._apply_completion(
                delivery,
                succeeded=succeeded,
                now=now,
                max_attempts=max_attempts,
                error_code=error_code,
                error_message=error_message,
                error_details=error_details,
            )
            session.add(delivery)
            self._stage_completion_journal(session, delivery, now=now, error_details=error_details)
            session.commit()
            self._record_completion_metric(delivery)
            return True

    def retry_dead_lettered(
        self,
        delivery_id: UUID,
        *,
        agent_id: UUID,
        connection_id: UUID,
        actor: ActorIdentity,
    ) -> CommunicationDelivery:
        """Requeue one terminal outbound row without creating a new message.

        The delivery's idempotency key, message row, and provider envelope are
        preserved. Resetting the in-row attempt counter opens a fresh bounded
        retry window; the journal retains the complete prior attempt history.
        """
        now = datetime.now(UTC)
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            delivery = session.exec(
                select(CommunicationDelivery)
                .join(
                    CommunicationConnection,
                    col(CommunicationConnection.id) == col(CommunicationDelivery.connection_id),
                )
                .where(
                    col(CommunicationDelivery.id) == delivery_id,
                    col(CommunicationDelivery.agent_id) == agent_id,
                    col(CommunicationDelivery.connection_id) == connection_id,
                    col(CommunicationDelivery.direction) == CommunicationDirection.OUTBOUND,
                    col(CommunicationDelivery.status) == CommunicationDeliveryStatus.DEAD_LETTERED,
                    col(CommunicationConnection.enabled).is_(True),
                    col(CommunicationConnection.retired_at).is_(None),
                )
                .with_for_update()
            ).one_or_none()
            if delivery is None:
                raise CommunicationDeliveryRetryError("Only an active dead-lettered outbound delivery can be retried")
            connection = session.get(CommunicationConnection, delivery.connection_id)
            if connection is None:
                raise CommunicationDeliveryRetryError("Communication Connection is unavailable")
            delivery.status = CommunicationDeliveryStatus.PENDING
            delivery.attempt_count = 0
            delivery.available_at = now
            delivery.claimed_at = None
            delivery.lease_expires_at = None
            delivery.completed_at = None
            delivery.provider_message_id = None
            delivery.last_error_code = None
            delivery.last_error_message = None
            session.add(delivery)
            if self.operations is not None:
                self.operations.stage_journal(
                    session=session,
                    organization_id=delivery.organization_id,
                    agent_id=delivery.agent_id,
                    connection_id=delivery.connection_id,
                    delivery_id=delivery.id,
                    stage=CommunicationJournalStage.RETRY_REQUESTED,
                    attempt_number=1,
                )
                self.operations.stage_event(
                    session=session,
                    event_name=COMMUNICATION_DELIVERY_RETRY_REQUESTED,
                    organization_id=delivery.organization_id,
                    actor=actor,
                    subject=SubjectIdentity(
                        type=SubjectIdentityType.AGENT,
                        id=delivery.agent_id,
                        organization_id=delivery.organization_id,
                    ),
                    payload={
                        "organization_id": delivery.organization_id,
                        "agent_id": delivery.agent_id,
                        "connection_id": delivery.connection_id,
                        "delivery_id": delivery.id,
                        "direction": self._enum_value(delivery.direction),
                        "attempt_number": 1,
                        "actor_display": self._actor_display(actor),
                        "subject_display": connection.display_name,
                    },
                    occurred_at=now,
                )
            session.commit()
            session.refresh(delivery)
            return delivery

    def _stage_completion_journal(
        self,
        session: Session,
        delivery: CommunicationDelivery,
        *,
        now: datetime,
        error_details: CommunicationErrorDetails | dict[str, Any] | None = None,
    ) -> None:
        if self.operations is None:
            return
        if delivery.direction == CommunicationDirection.OUTBOUND:
            stage = (
                CommunicationJournalStage.PROVIDER_DELIVERED
                if delivery.status == CommunicationDeliveryStatus.SUCCEEDED
                else CommunicationJournalStage.PROVIDER_DELIVERY_ATTEMPTED
            )
        else:
            stage = CommunicationJournalStage.MODEL_COMPLETED
        self.operations.stage_journal(
            session=session,
            organization_id=delivery.organization_id,
            agent_id=delivery.agent_id,
            connection_id=delivery.connection_id,
            delivery_id=delivery.id,
            stage=stage,
            attempt_number=delivery.attempt_count,
            occurred_at=now,
            error_code=delivery.last_error_code,
            error_summary=delivery.last_error_message,
            error_details=error_details,
        )
        if delivery.status == CommunicationDeliveryStatus.DEAD_LETTERED:
            self.operations.stage_journal(
                session=session,
                organization_id=delivery.organization_id,
                agent_id=delivery.agent_id,
                connection_id=delivery.connection_id,
                delivery_id=delivery.id,
                stage=CommunicationJournalStage.DEAD_LETTERED,
                attempt_number=delivery.attempt_count,
                occurred_at=now,
                error_code=delivery.last_error_code,
                error_summary=delivery.last_error_message,
                error_details=error_details,
            )
            self._stage_delivery_event(
                session,
                delivery,
                event_name=COMMUNICATION_DELIVERY_DEAD_LETTERED,
                occurred_at=now,
            )
        elif delivery.status == CommunicationDeliveryStatus.SUCCEEDED and self.operations.has_stage(
            session,
            delivery_id=delivery.id,
            stage=CommunicationJournalStage.RETRY_REQUESTED,
        ):
            self.operations.stage_journal(
                session=session,
                organization_id=delivery.organization_id,
                agent_id=delivery.agent_id,
                connection_id=delivery.connection_id,
                delivery_id=delivery.id,
                stage=CommunicationJournalStage.RECOVERED,
                attempt_number=delivery.attempt_count,
                occurred_at=now,
            )
            self._stage_delivery_event(
                session,
                delivery,
                event_name=COMMUNICATION_DELIVERY_RECOVERED,
                occurred_at=now,
            )

    def _stage_delivery_event(
        self,
        session: Session,
        delivery: CommunicationDelivery,
        *,
        event_name: str,
        occurred_at: datetime,
    ) -> None:
        if self.operations is None:
            return
        connection = session.get(CommunicationConnection, delivery.connection_id)
        subject_display = connection.display_name if connection is not None else "Communication Connection"
        payload = {
            "organization_id": delivery.organization_id,
            "agent_id": delivery.agent_id,
            "connection_id": delivery.connection_id,
            "delivery_id": delivery.id,
            "direction": self._enum_value(delivery.direction),
            "attempt_number": delivery.attempt_count,
            "actor_display": "Communications Runtime",
            "subject_display": subject_display,
        }
        if event_name == COMMUNICATION_DELIVERY_DEAD_LETTERED:
            payload.update(
                {
                    "error_code": delivery.last_error_code,
                    "error_summary": delivery.last_error_message,
                }
            )
        self.operations.stage_event(
            session=session,
            event_name=event_name,
            organization_id=delivery.organization_id,
            actor=ActorIdentity(type=ActorIdentityType.SYSTEM, id="communications-runtime"),
            subject=SubjectIdentity(
                type=SubjectIdentityType.AGENT,
                id=delivery.agent_id,
                organization_id=delivery.organization_id,
            ),
            payload=payload,
            occurred_at=occurred_at,
        )

    @staticmethod
    def _actor_display(actor: ActorIdentity) -> str:
        return "Communications Runtime" if actor.type == ActorIdentityType.SYSTEM else str(actor.id)

    @staticmethod
    def _enum_value(value: Any) -> str:
        return str(getattr(value, "value", value))

    @staticmethod
    def _record_completion_metric(delivery: CommunicationDelivery) -> None:
        from api.domains.communications.metrics import record_delivery_outcome

        record_delivery_outcome(delivery)

    @classmethod
    def _apply_completion(
        cls,
        delivery: CommunicationDelivery,
        *,
        succeeded: bool,
        now: datetime,
        max_attempts: int,
        error_code: str | None,
        error_message: str | None,
        error_details: CommunicationErrorDetails | dict[str, Any] | None,
    ) -> None:
        delivery.lease_expires_at = None
        delivery.live_text = None
        delivery.live_status = None
        safe_details = CommunicationOperationalRepository.safe_error_details(error_details)
        delivery.last_error_code = CommunicationOperationalRepository.safe_error_code(
            error_code
        ) or error_code_from_details(safe_details)
        delivery.last_error_message = CommunicationOperationalRepository.safe_error_summary(
            error_message,
            details=safe_details,
        )
        if delivery.cancel_requested_at is not None:
            # Cancellation wins even when a runtime that cannot hard-abort
            # reports success after the request. Retrying or publishing that
            # result would re-run work the user explicitly abandoned.
            delivery.status = CommunicationDeliveryStatus.CANCELLED
            delivery.completed_at = now
            delivery.last_error_code = delivery.last_error_code or "CANCELLED"
            delivery.last_error_message = delivery.last_error_message or "Cancelled by user"
        elif succeeded:
            delivery.status = CommunicationDeliveryStatus.SUCCEEDED
            delivery.completed_at = now
        elif safe_details is not None and not safe_details.retryable:
            # A normalized non-retryable provider response, such as HTTP 402,
            # is terminal even when the delivery still has retry attempts left.
            delivery.status = CommunicationDeliveryStatus.DEAD_LETTERED
            delivery.completed_at = now
        elif delivery.attempt_count >= max_attempts:
            delivery.status = CommunicationDeliveryStatus.DEAD_LETTERED
            delivery.completed_at = now
        else:
            delivery.status = CommunicationDeliveryStatus.PENDING
            delivery.available_at = now + timedelta(seconds=min(300, 2**delivery.attempt_count))
            delivery.claimed_at = None

    @staticmethod
    def ordering_key_for_location(connection_id: UUID, location: ConversationLocation) -> str:
        thread = location.thread_id or "root"
        return f"{connection_id}:{location.id}:{thread}"

    @staticmethod
    def ordering_key(connection_id: UUID, envelope: NormalizedCommunicationEnvelope) -> str:
        return CommunicationDeliveryRepository.ordering_key_for_location(connection_id, envelope.location)

    @staticmethod
    def _message_values(
        *,
        agent: Agent,
        connection_id: UUID,
        envelope: NormalizedCommunicationEnvelope,
        now: datetime,
    ) -> dict[str, Any]:
        session_key = CommunicationDeliveryRepository.ordering_key(connection_id, envelope)
        return {
            "id": uuid7(),
            "created_at": now,
            "updated_at": now,
            "agent_id": agent.id,
            "connection_id": connection_id,
            "openclaw_msg_id": envelope.provider_message_id,
            "session_key": session_key,
            "channel_id": envelope.location.id,
            "thread_id": envelope.location.thread_id,
            "direction": MessageDirection.INBOUND,
            "conversation_type": ConversationType(envelope.location.type),
            "sender_id": envelope.sender.id,
            "sender_name": envelope.sender.display_name,
            "channel_name": envelope.location.display_name,
            "content": envelope.text,
            "occurred_at": envelope.occurred_at,
        }

    @staticmethod
    def _backfill_message_names(
        session: Session,
        connection_id: UUID,
        envelope: NormalizedCommunicationEnvelope,
    ) -> tuple[UUID, NormalizedCommunicationEnvelope]:
        """Backfill names on a duplicate delivery's existing message row.

        Runs only on the conflict path (a provider retry of an already-durable
        message), so a fresh insert's values are never touched here. COALESCE
        keeps any already-known name and only fills a column that is still
        NULL, so a retry can supply a name the first attempt lacked without
        ever clearing a name a prior attempt already resolved.

        Returns the message id and the envelope under the names the row now has:
        when two retries name a sender differently, the first to get here decides.
        """
        update = (
            sa.update(AgentChatMessage)
            .where(
                col(AgentChatMessage.connection_id) == connection_id,
                col(AgentChatMessage.openclaw_msg_id) == envelope.provider_message_id,
            )
            .values(
                sender_name=sa.func.coalesce(col(AgentChatMessage.sender_name), envelope.sender.display_name),
                channel_name=sa.func.coalesce(col(AgentChatMessage.channel_name), envelope.location.display_name),
            )
            .returning(
                cast(Any, AgentChatMessage.id),
                cast(Any, AgentChatMessage.sender_name),
                cast(Any, AgentChatMessage.channel_name),
            )
        )
        message_id, sender_name, channel_name = session.exec(update).one()
        return cast(UUID, message_id), envelope.model_copy(
            update={
                "sender": envelope.sender.model_copy(update={"display_name": sender_name}),
                "location": envelope.location.model_copy(update={"display_name": channel_name}),
            }
        )

    @staticmethod
    def _adds_names(stored: dict[str, Any], envelope: NormalizedCommunicationEnvelope) -> bool:
        return any(
            (stored.get(part) or {}).get("display_name") is None and name is not None
            for part, name in (("sender", envelope.sender.display_name), ("location", envelope.location.display_name))
        )

    def _backfill_delivery(self, delivery_id: UUID, envelope: NormalizedCommunicationEnvelope) -> None:
        """Backfill names on a delivery in a transaction that locks nothing but its row.

        The backfill rewrites the whole envelope, so the row is locked from the read
        to the write: a held message's release in between would otherwise be lost.
        """
        with Session(self.delegate.engine) as session:
            delivery = session.exec(
                select(CommunicationDelivery).where(col(CommunicationDelivery.id) == delivery_id).with_for_update()
            ).one_or_none()
            if delivery is None:
                return
            self._backfill_delivery_names(delivery, envelope)
            session.add(delivery)
            session.commit()

    @staticmethod
    def _backfill_delivery_names(
        delivery: CommunicationDelivery,
        envelope: NormalizedCommunicationEnvelope,
    ) -> None:
        """Backfill names in a duplicate delivery's runtime envelope.

        The canonical message row and the delivery envelope are both read by
        later consumers. Preserve any name already stored and only fill a
        missing display name from a provider retry.
        """
        stored = dict(delivery.envelope)
        sender = dict(stored.get("sender") or {})
        location = dict(stored.get("location") or {})
        if sender.get("display_name") is None and envelope.sender.display_name is not None:
            sender["display_name"] = envelope.sender.display_name
        if location.get("display_name") is None and envelope.location.display_name is not None:
            location["display_name"] = envelope.location.display_name
        stored["sender"] = sender
        stored["location"] = location
        delivery.envelope = stored
