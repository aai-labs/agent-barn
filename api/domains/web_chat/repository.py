from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid7

from injector import inject, singleton
from pydantic import ValidationError
from sqlalchemy import literal, text, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import Session, col, select

from api.domains.communications.models import ApprovalRequest, CommunicationDelivery, CommunicationDeliveryStatus
from api.domains.conversations.models import AgentChatMessage, ConversationType, MessageDirection
from api.domains.web_chat.models import WebChatThread
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate


@dataclass(frozen=True)
class ThreadSummary:
    thread_id: str
    last_message_id: UUID
    last_occurred_at: datetime | None
    last_content: str | None
    first_content: str | None


@dataclass(frozen=True)
class WebChatDeliveryState:
    status: CommunicationDeliveryStatus
    cancel_requested_at: datetime | None
    approval: ApprovalRequest | None = None
    error_message: str | None = None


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
            rows = session.exec(
                select(CommunicationDelivery).where(col(CommunicationDelivery.message_id).in_(message_ids))
            ).all()
            return {
                row.message_id: WebChatDeliveryState(
                    status=row.status,
                    cancel_requested_at=row.cancel_requested_at,
                    approval=_approval(row.envelope.get("approval")),
                    error_message=row.last_error_message,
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

            # Same DISTINCT ON trick, ascending, restricted to the selected
            # threads and the user's own messages — the opening line, used as a
            # fallback title.
            selected_thread_ids = [row.thread_id for row in last_rows if row.thread_id is not None]
            first_rows = session.exec(
                select(AgentChatMessage)
                .distinct(col(AgentChatMessage.thread_id))
                .where(
                    col(AgentChatMessage.connection_id) == connection_id,
                    col(AgentChatMessage.channel_id) == channel_id,
                    col(AgentChatMessage.thread_id).is_not(None),
                    col(AgentChatMessage.direction) == MessageDirection.INBOUND,
                    col(AgentChatMessage.thread_id).in_(selected_thread_ids),
                )
                .order_by(
                    col(AgentChatMessage.thread_id),
                    col(AgentChatMessage.occurred_at).asc(),
                    col(AgentChatMessage.id).asc(),
                )
            ).all()
            first_content_by_thread = {row.thread_id: row.content for row in first_rows}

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
