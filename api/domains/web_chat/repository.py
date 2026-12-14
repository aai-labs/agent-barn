from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID, uuid7

from injector import inject, singleton
from pydantic import ValidationError
from sqlalchemy import literal, text, tuple_, update
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import Session, col, select

from api.domains.artifacts.models import Artifact
from api.domains.communications.models import (
    ApprovalRequest,
    CommunicationAttachment,
    CommunicationConnection,
    CommunicationDelivery,
    CommunicationDeliveryStatus,
    CommunicationDirection,
)
from api.domains.conversations.models import AgentChatMessage, ConversationType, MessageDirection
from api.domains.web_chat.models import WebChatAttachmentRead, WebChatThread
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate


@dataclass(frozen=True)
class ThreadSummary:
    thread_id: str
    last_message_id: UUID | None
    last_occurred_at: datetime | None
    last_content: str | None
    first_content: str | None


@dataclass(frozen=True)
class TitleSource:
    agent_id: UUID
    question: str
    reply: str | None
    archived: bool
    turn_active: bool


@dataclass(frozen=True)
class WebChatDeliveryState:
    status: CommunicationDeliveryStatus
    cancel_requested_at: datetime | None
    approval: ApprovalRequest | None = None
    error_message: str | None = None
    live_text: str | None = None
    live_status: str | None = None
    attachments: list[WebChatAttachmentRead] = field(default_factory=list)


def _stored_attachments(raw: object) -> list[tuple[UUID, CommunicationAttachment]]:
    if not isinstance(raw, list):
        return []
    stored = []
    for item in raw:
        try:
            attachment = CommunicationAttachment.model_validate(item)
            stored.append((UUID(attachment.id), attachment))
        except ValueError:
            continue
    return stored


def _attachment_reads(
    session: Session, deliveries: list[CommunicationDelivery]
) -> dict[UUID, list[WebChatAttachmentRead]]:
    stored = {
        delivery.id: (delivery.agent_id, _stored_attachments(delivery.envelope.get("attachments")))
        for delivery in deliveries
        if delivery.direction == CommunicationDirection.INBOUND
    }
    artifact_ids = {artifact_id for _, files in stored.values() for artifact_id, _ in files}
    ready = (
        set(
            session.exec(
                select(Artifact.agent_id, Artifact.id).where(
                    col(Artifact.id).in_(artifact_ids), col(Artifact.state) == "READY"
                )
            ).all()
        )
        if artifact_ids
        else set()
    )
    return {
        delivery_id: [
            WebChatAttachmentRead(
                id=artifact_id,
                filename=attachment.filename or "file",
                content_type=attachment.media_type,
                size=attachment.size_bytes or 0,
                available=(agent_id, artifact_id) in ready,
            )
            for artifact_id, attachment in files
        ]
        for delivery_id, (agent_id, files) in stored.items()
        if files
    }


def _approval(raw: object) -> ApprovalRequest | None:
    if not isinstance(raw, dict):
        return None
    try:
        return ApprovalRequest.model_validate(raw)
    except ValidationError:
        return None


@inject
@singleton
@dataclass
class WebChatRepository:
    delegate: PostgresRepositoryDelegate

    def post_agent_message(
        self,
        *,
        agent_id: UUID,
        connection_id: UUID,
        channel_id: str,
        thread_id: str | None,
        content: str,
        message_key: str,
    ) -> bool:
        """Post a message from the Agent into a Web Chat thread without a reply to send it as.

        Web Chat shows the thread's messages as they are stored, so no delivery is queued. A
        message with the same key is posted once: whether this call posted it is returned.
        """
        now = datetime.now(UTC)
        values = {
            "id": uuid7(),
            "created_at": now,
            "updated_at": now,
            "agent_id": agent_id,
            "connection_id": connection_id,
            "openclaw_msg_id": f"outbound:{message_key}",
            "session_key": f"{connection_id}:{channel_id}:{thread_id or 'root'}",
            "channel_id": channel_id,
            "thread_id": thread_id,
            "direction": MessageDirection.OUTBOUND,
            "conversation_type": ConversationType.DM,
            "content": content,
            "occurred_at": now,
        }
        statement = (
            insert(AgentChatMessage)
            .values(**values)
            .on_conflict_do_nothing(
                index_elements=["connection_id", "openclaw_msg_id"],
                index_where=text("connection_id IS NOT NULL"),
            )
            .returning(col(AgentChatMessage.id))
        )
        with Session(self.delegate.engine) as session:
            posted = session.scalars(statement).first()
            session.commit()
            return posted is not None

    def list_thread_messages(
        self,
        *,
        connection_id: UUID,
        channel_id: str,
        thread_id: str,
        after_id: UUID | None = None,
        before_id: UUID | None = None,
        from_id: UUID | None = None,
        limit: int = 500,
    ) -> list[AgentChatMessage]:
        with Session(self.delegate.engine) as session:
            query = select(AgentChatMessage).where(
                col(AgentChatMessage.connection_id) == connection_id,
                col(AgentChatMessage.channel_id) == channel_id,
                col(AgentChatMessage.thread_id) == thread_id,
            )
            # agent_chat_message.id is a UUIDv7, so it sorts chronologically —
            # safe to use directly as a "new since" cursor without a second
            # timestamp comparison.
            if after_id is not None or from_id is not None:
                if after_id is not None:
                    query = query.where(col(AgentChatMessage.id) > after_id)
                if from_id is not None:
                    query = query.where(col(AgentChatMessage.id) >= from_id)
                query = query.order_by(col(AgentChatMessage.id).asc()).limit(limit)
                return list(session.exec(query))

            # A history page is a bounded window. Read newest-first so
            # PostgreSQL can stop after `limit` rows, then restore the
            # chronological order expected by the UI.
            if before_id is not None:
                query = query.where(col(AgentChatMessage.id) < before_id)
            query = query.order_by(col(AgentChatMessage.id).desc()).limit(limit)
            return list(reversed(session.exec(query).all()))

    def delivery_statuses_for_messages(
        self,
        message_ids: list[UUID],
    ) -> dict[UUID, WebChatDeliveryState]:
        if not message_ids:
            return {}
        with Session(self.delegate.engine) as session:
            rows = list(
                session.exec(
                    select(CommunicationDelivery).where(col(CommunicationDelivery.message_id).in_(message_ids))
                ).all()
            )
            attachments = _attachment_reads(session, rows)
            return {
                row.message_id: WebChatDeliveryState(
                    status=row.status,
                    cancel_requested_at=row.cancel_requested_at,
                    approval=_approval(row.envelope.get("approval")),
                    error_message=row.last_error_message,
                    live_text=row.live_text,
                    live_status=row.live_status,
                    attachments=attachments.get(row.id, []),
                )
                for row in rows
            }

    def get_message_for_delivery(
        self,
        *,
        delivery_id: UUID,
        connection_id: UUID,
        channel_id: str,
        thread_id: str,
    ) -> tuple[AgentChatMessage, WebChatDeliveryState] | None:
        """Return one message and its current delivery state, scoped to Web Chat."""
        with Session(self.delegate.engine) as session:
            delivery = session.exec(
                select(CommunicationDelivery).where(
                    col(CommunicationDelivery.id) == delivery_id,
                    col(CommunicationDelivery.connection_id) == connection_id,
                )
            ).one_or_none()
            if delivery is None:
                return None

            message = session.exec(
                select(AgentChatMessage).where(
                    col(AgentChatMessage.id) == delivery.message_id,
                    col(AgentChatMessage.connection_id) == connection_id,
                    col(AgentChatMessage.channel_id) == channel_id,
                    col(AgentChatMessage.thread_id) == thread_id,
                )
            ).one_or_none()
            if message is None:
                return None
            return message, WebChatDeliveryState(
                status=delivery.status,
                cancel_requested_at=delivery.cancel_requested_at,
                approval=_approval(delivery.envelope.get("approval")),
                error_message=delivery.last_error_message,
                live_text=delivery.live_text,
                live_status=delivery.live_status,
                attachments=_attachment_reads(session, [delivery]).get(delivery.id, []),
            )

    def reply_delivery_ids(self, *, source_delivery_id: UUID, connection_id: UUID) -> list[UUID]:
        """The deliveries of the Agent's replies to one inbound delivery, oldest first."""
        with Session(self.delegate.engine) as session:
            ordering_key = session.exec(
                select(col(CommunicationDelivery.ordering_key)).where(
                    col(CommunicationDelivery.id) == source_delivery_id,
                    col(CommunicationDelivery.connection_id) == connection_id,
                    col(CommunicationDelivery.direction) == CommunicationDirection.INBOUND,
                )
            ).one_or_none()
            if ordering_key is None:
                return []
            return list(
                session.exec(
                    select(col(CommunicationDelivery.id))
                    .where(
                        col(CommunicationDelivery.ordering_key) == ordering_key,
                        col(CommunicationDelivery.connection_id) == connection_id,
                        col(CommunicationDelivery.direction) == CommunicationDirection.OUTBOUND,
                        col(CommunicationDelivery.envelope)["source_delivery_id"].astext == str(source_delivery_id),
                    )
                    .order_by(col(CommunicationDelivery.created_at), col(CommunicationDelivery.id))
                )
            )

    def list_threads(
        self,
        *,
        connection_id: UUID,
        channel_id: str,
        limit: int = 100,
        before_message_id: UUID | None = None,
    ) -> list[ThreadSummary]:
        """Return this user's distinct conversation threads, most recent first.

        Threads soft-deleted via WebChatThread.deleted_at are excluded.
        """
        with Session(self.delegate.engine) as session:
            cursor = None
            if before_message_id is not None:
                cursor = session.exec(
                    select(AgentChatMessage).where(
                        col(AgentChatMessage.id) == before_message_id,
                        col(AgentChatMessage.connection_id) == connection_id,
                        col(AgentChatMessage.channel_id) == channel_id,
                    )
                ).one_or_none()
                if cursor is None:
                    return []

            deleted_thread_ids = select(WebChatThread.thread_id).where(
                col(WebChatThread.connection_id) == connection_id,
                col(WebChatThread.channel_id) == channel_id,
                col(WebChatThread.deleted_at).is_not(None),
            )

            # Postgres DISTINCT ON picks the first row per thread_id under the
            # given ORDER BY. Select only those message IDs in the inner query,
            # then apply the user-facing recency order and limit to the outer
            # query so PostgreSQL never materializes every thread row in Python.
            latest_message_ids = (
                select(AgentChatMessage.id)
                .distinct(col(AgentChatMessage.thread_id))
                .where(
                    col(AgentChatMessage.connection_id) == connection_id,
                    col(AgentChatMessage.channel_id) == channel_id,
                    col(AgentChatMessage.thread_id).is_not(None),
                    ~col(AgentChatMessage.thread_id).in_(deleted_thread_ids),
                )
                .order_by(
                    col(AgentChatMessage.thread_id),
                    col(AgentChatMessage.occurred_at).desc(),
                    col(AgentChatMessage.id).desc(),
                )
                .subquery()
            )
            last_rows_query = select(AgentChatMessage).where(
                col(AgentChatMessage.id).in_(select(latest_message_ids.c.id))
            )
            if cursor is not None:
                last_rows_query = last_rows_query.where(
                    tuple_(col(AgentChatMessage.occurred_at), col(AgentChatMessage.id))
                    < tuple_(literal(cursor.occurred_at), literal(cursor.id))
                )
            last_rows = session.exec(
                last_rows_query.order_by(
                    col(AgentChatMessage.occurred_at).desc(), col(AgentChatMessage.id).desc()
                ).limit(limit)
            ).all()

            selected_thread_ids = [row.thread_id for row in last_rows if row.thread_id is not None]
            first_content_by_thread = self._first_inbound_content(
                session, connection_id=connection_id, channel_id=channel_id, thread_ids=selected_thread_ids
            )

            summaries = [
                ThreadSummary(
                    thread_id=row.thread_id or "",
                    last_message_id=row.id,
                    last_occurred_at=row.occurred_at,
                    last_content=row.content,
                    first_content=first_content_by_thread.get(row.thread_id),
                )
                for row in last_rows
            ]
            return summaries

    def list_archived_threads(
        self,
        *,
        connection_id: UUID,
        channel_id: str,
        limit: int = 100,
        before_thread_id: str | None = None,
    ) -> list[ThreadSummary]:
        """Return this user's archived threads, most recently archived first, with or without messages."""
        with Session(self.delegate.engine) as session:
            query = select(WebChatThread).where(
                col(WebChatThread.connection_id) == connection_id,
                col(WebChatThread.channel_id) == channel_id,
                col(WebChatThread.deleted_at).is_not(None),
            )
            if before_thread_id is not None:
                cursor = session.exec(query.where(col(WebChatThread.thread_id) == before_thread_id)).one_or_none()
                if cursor is None or cursor.deleted_at is None:
                    return []
                query = query.where(
                    tuple_(col(WebChatThread.deleted_at), col(WebChatThread.id))
                    < tuple_(literal(cursor.deleted_at), literal(cursor.id))
                )
            archived = session.exec(
                query.order_by(col(WebChatThread.deleted_at).desc(), col(WebChatThread.id).desc()).limit(limit)
            ).all()

            thread_ids = [row.thread_id for row in archived]
            last_rows = session.exec(
                select(AgentChatMessage)
                .distinct(col(AgentChatMessage.thread_id))
                .where(
                    col(AgentChatMessage.connection_id) == connection_id,
                    col(AgentChatMessage.channel_id) == channel_id,
                    col(AgentChatMessage.thread_id).in_(thread_ids),
                )
                .order_by(
                    col(AgentChatMessage.thread_id),
                    col(AgentChatMessage.occurred_at).desc(),
                    col(AgentChatMessage.id).desc(),
                )
            ).all()
            last_by_thread = {row.thread_id: row for row in last_rows}
            first_content_by_thread = self._first_inbound_content(
                session, connection_id=connection_id, channel_id=channel_id, thread_ids=thread_ids
            )

            summaries = []
            for row in archived:
                last = last_by_thread.get(row.thread_id)
                summaries.append(
                    ThreadSummary(
                        thread_id=row.thread_id,
                        last_message_id=last.id if last is not None else None,
                        last_occurred_at=last.occurred_at if last is not None else None,
                        last_content=last.content if last is not None else None,
                        first_content=first_content_by_thread.get(row.thread_id),
                    )
                )
            return summaries

    def thread_summary(self, *, connection_id: UUID, channel_id: str, thread_id: str) -> ThreadSummary:
        with Session(self.delegate.engine) as session:
            last = session.exec(
                select(AgentChatMessage)
                .where(
                    col(AgentChatMessage.connection_id) == connection_id,
                    col(AgentChatMessage.channel_id) == channel_id,
                    col(AgentChatMessage.thread_id) == thread_id,
                )
                .order_by(col(AgentChatMessage.occurred_at).desc(), col(AgentChatMessage.id).desc())
                .limit(1)
            ).first()
            first_content = self._first_inbound_content(
                session, connection_id=connection_id, channel_id=channel_id, thread_ids=[thread_id]
            )
            return ThreadSummary(
                thread_id=thread_id,
                last_message_id=last.id if last is not None else None,
                last_occurred_at=last.occurred_at if last is not None else None,
                last_content=last.content if last is not None else None,
                first_content=first_content.get(thread_id),
            )

    @staticmethod
    def _first_inbound_content(
        session: Session,
        *,
        connection_id: UUID,
        channel_id: str,
        thread_ids: list[str],
    ) -> dict[str | None, str]:
        """The user's opening line in each thread, used as a fallback title."""
        first_rows = session.exec(
            select(AgentChatMessage)
            .distinct(col(AgentChatMessage.thread_id))
            .where(
                col(AgentChatMessage.connection_id) == connection_id,
                col(AgentChatMessage.channel_id) == channel_id,
                col(AgentChatMessage.thread_id).is_not(None),
                col(AgentChatMessage.direction) == MessageDirection.INBOUND,
                col(AgentChatMessage.thread_id).in_(thread_ids),
            )
            .order_by(
                col(AgentChatMessage.thread_id),
                col(AgentChatMessage.occurred_at).asc(),
                col(AgentChatMessage.id).asc(),
            )
        ).all()
        return {row.thread_id: row.content for row in first_rows}

    def get_thread_metadata(
        self,
        *,
        connection_id: UUID,
        channel_id: str,
        thread_id: str,
    ) -> WebChatThread | None:
        with Session(self.delegate.engine) as session:
            return session.exec(
                select(WebChatThread).where(
                    col(WebChatThread.connection_id) == connection_id,
                    col(WebChatThread.channel_id) == channel_id,
                    col(WebChatThread.thread_id) == thread_id,
                )
            ).one_or_none()

    def list_thread_metadata(
        self,
        *,
        connection_id: UUID,
        channel_id: str,
    ) -> dict[str, WebChatThread]:
        with Session(self.delegate.engine) as session:
            rows = session.exec(
                select(WebChatThread).where(
                    col(WebChatThread.connection_id) == connection_id,
                    col(WebChatThread.channel_id) == channel_id,
                )
            ).all()
            return {row.thread_id: row for row in rows}

    def rename_thread(
        self,
        *,
        connection_id: UUID,
        channel_id: str,
        thread_id: str,
        display_name: str,
    ) -> WebChatThread:
        with Session(self.delegate.engine) as session:
            row = session.exec(
                select(WebChatThread).where(
                    col(WebChatThread.connection_id) == connection_id,
                    col(WebChatThread.channel_id) == channel_id,
                    col(WebChatThread.thread_id) == thread_id,
                )
            ).one_or_none()
            if row is None:
                row = WebChatThread(
                    connection_id=connection_id,
                    channel_id=channel_id,
                    thread_id=thread_id,
                )
            row.display_name = display_name
            session.add(row)
            session.commit()
            session.refresh(row)
            return row

    def soft_delete_thread(
        self,
        *,
        connection_id: UUID,
        channel_id: str,
        thread_id: str,
    ) -> None:
        with Session(self.delegate.engine) as session:
            row = session.exec(
                select(WebChatThread).where(
                    col(WebChatThread.connection_id) == connection_id,
                    col(WebChatThread.channel_id) == channel_id,
                    col(WebChatThread.thread_id) == thread_id,
                )
            ).one_or_none()
            if row is None:
                row = WebChatThread(
                    connection_id=connection_id,
                    channel_id=channel_id,
                    thread_id=thread_id,
                )
            row.deleted_at = datetime.now(UTC)
            session.add(row)
            session.commit()

    def restore_thread_if_deleted(
        self,
        *,
        connection_id: UUID,
        channel_id: str,
        thread_id: str,
    ) -> None:
        """Un-delete a thread on the way back in — sending a message to a
        deleted thread is a clear enough signal the user wants it back."""
        with Session(self.delegate.engine) as session:
            row = session.exec(
                select(WebChatThread).where(
                    col(WebChatThread.connection_id) == connection_id,
                    col(WebChatThread.channel_id) == channel_id,
                    col(WebChatThread.thread_id) == thread_id,
                    col(WebChatThread.deleted_at).is_not(None),
                )
            ).one_or_none()
            if row is None:
                return
            row.deleted_at = None
            session.add(row)
            session.commit()

    def want_title_if_new(self, *, connection_id: UUID, channel_id: str, thread_id: str) -> None:
        with Session(self.delegate.engine) as session:
            existing = session.exec(
                select(AgentChatMessage.id)
                .where(
                    col(AgentChatMessage.connection_id) == connection_id,
                    col(AgentChatMessage.channel_id) == channel_id,
                    col(AgentChatMessage.thread_id) == thread_id,
                )
                .limit(1)
            ).first()
            if existing is not None:
                return
            now = datetime.now(UTC)
            session.exec(
                insert(WebChatThread)
                .values(
                    id=uuid7(),
                    created_at=now,
                    updated_at=now,
                    connection_id=connection_id,
                    channel_id=channel_id,
                    thread_id=thread_id,
                    title_wanted=True,
                )
                .on_conflict_do_update(
                    index_elements=["connection_id", "channel_id", "thread_id"],
                    set_={"title_wanted": True, "updated_at": now},
                )
            )
            session.commit()

    def claim_title_request(self, *, connection_id: UUID, channel_id: str, thread_id: str) -> UUID | None:
        with Session(self.delegate.engine) as session:
            claimed = session.exec(
                update(WebChatThread)
                .where(
                    col(WebChatThread.connection_id) == connection_id,
                    col(WebChatThread.channel_id) == channel_id,
                    col(WebChatThread.thread_id) == thread_id,
                    col(WebChatThread.title_wanted).is_(True),
                    col(WebChatThread.title_requested_at).is_(None),
                    col(WebChatThread.generated_title).is_(None),
                    col(WebChatThread.display_name).is_(None),
                    col(WebChatThread.deleted_at).is_(None),
                )
                .values(title_requested_at=datetime.now(UTC))
                .returning(col(WebChatThread.id))
            ).scalar_one_or_none()
            session.commit()
            return claimed

    def release_title_request(self, thread_row_id: UUID, *, only_if_archived: bool = False) -> bool:
        with Session(self.delegate.engine) as session:
            statement = update(WebChatThread).where(
                col(WebChatThread.id) == thread_row_id, col(WebChatThread.generated_title).is_(None)
            )
            if only_if_archived:
                statement = statement.where(col(WebChatThread.deleted_at).is_not(None))
            released = session.exec(statement.values(title_requested_at=None)).rowcount > 0
            session.commit()
            return released

    def title_source(self, thread_row_id: UUID) -> TitleSource | None:
        with Session(self.delegate.engine) as session:
            found = session.exec(
                select(WebChatThread, CommunicationConnection.agent_id)
                .join(CommunicationConnection, col(CommunicationConnection.id) == col(WebChatThread.connection_id))
                .where(col(WebChatThread.id) == thread_row_id)
            ).one_or_none()
            if found is None:
                return None
            thread, agent_id = found
            if thread.display_name is not None or thread.generated_title is not None:
                return None

            def first(direction: MessageDirection) -> str | None:
                return session.exec(
                    select(AgentChatMessage.content)
                    .where(
                        col(AgentChatMessage.connection_id) == thread.connection_id,
                        col(AgentChatMessage.channel_id) == thread.channel_id,
                        col(AgentChatMessage.thread_id) == thread.thread_id,
                        col(AgentChatMessage.direction) == direction,
                    )
                    .order_by(col(AgentChatMessage.occurred_at).asc(), col(AgentChatMessage.id).asc())
                    .limit(1)
                ).first()

            question = first(MessageDirection.INBOUND)
            if question is None:
                return None
            turn_active = session.exec(
                select(CommunicationDelivery.id)
                .join(AgentChatMessage, col(AgentChatMessage.id) == col(CommunicationDelivery.message_id))
                .where(
                    col(AgentChatMessage.connection_id) == thread.connection_id,
                    col(AgentChatMessage.channel_id) == thread.channel_id,
                    col(AgentChatMessage.thread_id) == thread.thread_id,
                    col(CommunicationDelivery.direction) == CommunicationDirection.INBOUND,
                    col(CommunicationDelivery.status).in_(
                        [CommunicationDeliveryStatus.PENDING, CommunicationDeliveryStatus.PROCESSING]
                    ),
                )
                .limit(1)
            ).first()
            return TitleSource(
                agent_id=agent_id,
                question=question,
                reply=first(MessageDirection.OUTBOUND),
                archived=thread.deleted_at is not None,
                turn_active=turn_active is not None,
            )

    def set_generated_title(self, thread_row_id: UUID, title: str) -> bool:
        with Session(self.delegate.engine) as session:
            stored = session.exec(
                update(WebChatThread)
                .where(col(WebChatThread.id) == thread_row_id, col(WebChatThread.display_name).is_(None))
                .values(generated_title=title)
                .returning(col(WebChatThread.id))
            ).first()
            session.commit()
            return stored is not None
