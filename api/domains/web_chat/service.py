import asyncio
import logging
import secrets
from collections.abc import AsyncGenerator, AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from uuid import UUID

from injector import inject, singleton
from pydantic import TypeAdapter
from redis.exceptions import RedisError

from api.core.config import Config
from api.domains.agents.authorization import AgentAuthorization
from api.domains.artifacts.service import ArtifactService
from api.domains.auth.models import CurrentUserContext
from api.domains.communications.gateway_service import CommunicationsGatewayService
from api.domains.communications.models import (
    CommunicationAttachment,
    CommunicationConnection,
    CommunicationDeliveryStatus,
    CommunicationSender,
    ConnectionObservedStatus,
    ConversationLocation,
    NormalizedCommunicationEnvelope,
)
from api.domains.communications.plugins.approvals import APPROVAL_METADATA_KEY
from api.domains.communications.plugins.web import WebPlatformPlugin
from api.domains.communications.repository import (
    CommunicationConnectionConflictError,
    CommunicationConnectionRepository,
)
from api.domains.conversations.models import AgentChatMessage, MessageDirection
from api.domains.rbac.catalog import PermissionKey
from api.domains.usage.guard import UsageAction, UsageGuard, UsageSubject
from api.domains.web_chat.models import (
    MAIN_THREAD_ID,
    MESSAGE_PAGE_LIMIT,
    THREAD_PAGE_LIMIT,
    WebChatAttachmentRead,
    WebChatMessageRead,
    WebChatThreadRead,
    WebChatTurnRead,
    WebChatTurnStatus,
)
from api.domains.web_chat.repository import ThreadSummary, WebChatDeliveryState, WebChatRepository
from api.domains.web_chat.titles import WebChatTitleService
from api.infrastructure.communication_signals import (
    CommunicationSignal,
    CommunicationSignalBus,
    CommunicationSignalType,
)
from api.infrastructure.crypto import encrypt_token

logger = logging.getLogger(__name__)

WEB_CONNECTION_DISPLAY_NAME = "Web Chat"
TITLE_PREVIEW_LENGTH = 48
THREAD_LIST_ADAPTER = TypeAdapter(list[WebChatThreadRead])
TURN_STATUS_BY_DELIVERY = {
    CommunicationDeliveryStatus.SUCCEEDED: WebChatTurnStatus.COMPLETED,
    CommunicationDeliveryStatus.DEAD_LETTERED: WebChatTurnStatus.FAILED,
    CommunicationDeliveryStatus.UNAVAILABLE: WebChatTurnStatus.FAILED,
    CommunicationDeliveryStatus.CANCELLED: WebChatTurnStatus.CANCELLED,
}


def _turn(thread_id: str, message: WebChatMessageRead, replies: list[WebChatMessageRead]) -> WebChatTurnRead:
    status = TURN_STATUS_BY_DELIVERY.get(message.delivery_status)
    if status is None:
        awaiting = any(reply.approval is not None for reply in replies)
        status = WebChatTurnStatus.AWAITING_APPROVAL if awaiting else WebChatTurnStatus.PENDING
    return WebChatTurnRead(chat_id=thread_id, message=message, replies=replies, status=status)


@dataclass(frozen=True)
class SentWebChatMessage:
    message: WebChatMessageRead
    delivery_id: UUID


@inject
@singleton
@dataclass
class WebChatService:
    config: Config
    authorization: AgentAuthorization
    connections: CommunicationConnectionRepository
    web_chat_repository: WebChatRepository
    gateway: CommunicationsGatewayService
    signals: CommunicationSignalBus
    usage: UsageGuard
    artifacts: ArtifactService
    titles: WebChatTitleService

    def send_message(
        self,
        agent_id: UUID,
        text: str,
        thread_id: str,
        context: CurrentUserContext,
        approval_id: str | None = None,
        attachment_ids: list[UUID] | None = None,
    ) -> WebChatMessageRead:
        return self.send_turn_message(
            agent_id, text, thread_id, context, approval_id=approval_id, attachment_ids=attachment_ids
        ).message

    def send_turn_message(
        self,
        agent_id: UUID,
        text: str,
        thread_id: str,
        context: CurrentUserContext,
        approval_id: str | None = None,
        attachment_ids: list[UUID] | None = None,
    ) -> SentWebChatMessage:
        """Send a message and return it with its delivery, so its turn can be followed with await_reply."""
        agent = self.authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        scope = self.authorization.authorization_scope(context, PermissionKey.AGENT_UPDATE)
        files = [self.artifacts.ready(artifact_id, agent.id, scope) for artifact_id in attachment_ids or []]
        # Answering an approval the Agent already asked for stays possible without Web Chat.
        if approval_id is None:
            self.usage.check(
                agent.organization_id, UsageAction.USE_CHANNEL, UsageSubject(platform_key=WebPlatformPlugin.key)
            )
        connection = self._get_or_create_connection(agent.id, agent.organization_id)
        location = self._location(context, thread_id)
        self.web_chat_repository.restore_thread_if_deleted(
            connection_id=connection.id,
            channel_id=location.id,
            thread_id=location.thread_id or MAIN_THREAD_ID,
        )
        self.web_chat_repository.want_title_if_new(
            connection_id=connection.id,
            channel_id=location.id,
            thread_id=location.thread_id or MAIN_THREAD_ID,
        )
        envelope = NormalizedCommunicationEnvelope(
            provider_message_id=secrets.token_urlsafe(16),
            occurred_at=datetime.now(UTC),
            location=location,
            sender=CommunicationSender(
                id=str(context.user.id),
                display_name=context.user.full_name or context.user.email,
            ),
            text=text,
            attachments=[
                CommunicationAttachment(
                    id=str(file.id), media_type=file.content_type, filename=file.filename, size_bytes=file.size
                )
                for file in files
            ],
            provider_metadata={APPROVAL_METADATA_KEY: approval_id} if approval_id else {},
        )
        accepted = self.gateway.accept_inbound(connection.id, envelope)
        self._request_title(
            connection_id=connection.id, channel_id=location.id, thread_id=location.thread_id or MAIN_THREAD_ID
        )
        message = WebChatMessageRead(
            id=accepted.message_id,
            direction=MessageDirection.INBOUND,
            content=envelope.text,
            occurred_at=envelope.occurred_at,
            delivery_status=accepted.status,
            approval=None,
            error_message=None,
            attachments=[
                WebChatAttachmentRead(
                    id=file.id, filename=file.filename, content_type=file.content_type, size=file.size, available=True
                )
                for file in files
            ],
        )
        return SentWebChatMessage(message=message, delivery_id=accepted.delivery_id)

    def stop_generation(
        self,
        agent_id: UUID,
        thread_id: str,
        context: CurrentUserContext,
    ) -> None:
        """Request cancellation, treating an already-inactive turn as a no-op."""
        agent = self.authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        connection = self._get_existing_connection(agent.id)
        if connection is None:
            return
        location = self._location(context, thread_id)
        delivery_id = self.gateway.find_active_inbound_delivery(connection.id, location)
        if delivery_id is None:
            return
        self.gateway.request_cancel_delivery(agent.id, delivery_id)

    def list_messages(
        self,
        agent_id: UUID,
        context: CurrentUserContext,
        thread_id: str,
        after_id: UUID | None = None,
        before_id: UUID | None = None,
        limit: int = MESSAGE_PAGE_LIMIT,
    ) -> list[WebChatMessageRead]:
        agent = self.authorization.require_action(context, agent_id, PermissionKey.ACTIVITY_READ)
        connection = self._get_existing_connection(agent.id)
        if connection is None:
            return []
        location = self._location(context, thread_id)
        return self._list_messages_for_connection(
            connection_id=connection.id,
            channel_id=location.id,
            thread_id=location.thread_id or MAIN_THREAD_ID,
            after_id=after_id,
            before_id=before_id,
            limit=limit,
        )

    def _list_messages_for_connection(
        self,
        *,
        connection_id: UUID,
        channel_id: str,
        thread_id: str,
        after_id: UUID | None,
        before_id: UUID | None = None,
        from_id: UUID | None = None,
        limit: int = MESSAGE_PAGE_LIMIT,
    ) -> list[WebChatMessageRead]:
        messages = self.web_chat_repository.list_thread_messages(
            connection_id=connection_id,
            channel_id=channel_id,
            thread_id=thread_id,
            after_id=after_id,
            before_id=before_id,
            from_id=from_id,
            limit=limit,
        )
        delivery_states = self.web_chat_repository.delivery_statuses_for_messages([message.id for message in messages])
        return [self._message_read(message, delivery_states.get(message.id)) for message in messages]

    def list_threads(
        self,
        agent_id: UUID,
        context: CurrentUserContext,
        limit: int = THREAD_PAGE_LIMIT,
        before_message_id: UUID | None = None,
        archived: bool = False,
        before_thread_id: str | None = None,
    ) -> list[WebChatThreadRead]:
        agent = self.authorization.require_action(context, agent_id, PermissionKey.ACTIVITY_READ)
        connection = self._get_existing_connection(agent.id)
        if connection is None:
            return []
        if archived:
            channel_id = str(context.user.id)
            summaries = self.web_chat_repository.list_archived_threads(
                connection_id=connection.id,
                channel_id=channel_id,
                limit=limit,
                before_thread_id=before_thread_id,
            )
            return self._thread_reads(
                connection_id=connection.id, channel_id=channel_id, summaries=summaries, archived=True
            )
        return self._threads_for_connection(
            connection_id=connection.id,
            channel_id=str(context.user.id),
            limit=limit,
            before_message_id=before_message_id,
        )

    def _threads_for_connection(
        self,
        *,
        connection_id: UUID,
        channel_id: str,
        limit: int = THREAD_PAGE_LIMIT,
        before_message_id: UUID | None = None,
    ) -> list[WebChatThreadRead]:
        summaries = self.web_chat_repository.list_threads(
            connection_id=connection_id,
            channel_id=channel_id,
            limit=limit,
            before_message_id=before_message_id,
        )
        return self._thread_reads(connection_id=connection_id, channel_id=channel_id, summaries=summaries)

    def _thread_reads(
        self,
        *,
        connection_id: UUID,
        channel_id: str,
        summaries: list[ThreadSummary],
        archived: bool = False,
    ) -> list[WebChatThreadRead]:
        metadata = self.web_chat_repository.list_thread_metadata(connection_id=connection_id, channel_id=channel_id)
        threads = []
        for summary in summaries:
            meta = metadata.get(summary.thread_id)
            threads.append(
                WebChatThreadRead(
                    thread_id=summary.thread_id,
                    title=self._title_for(
                        summary.thread_id,
                        (meta.display_name or meta.generated_title) if meta else None,
                        summary.first_content,
                    ),
                    last_message_id=summary.last_message_id,
                    last_occurred_at=summary.last_occurred_at,
                    last_content=summary.last_content,
                    archived=archived,
                )
            )
        return threads

    def get_thread(self, agent_id: UUID, thread_id: str, context: CurrentUserContext) -> WebChatThreadRead:
        agent = self.authorization.require_action(context, agent_id, PermissionKey.ACTIVITY_READ)
        connection = self._get_existing_connection(agent.id)
        if connection is None:
            return WebChatThreadRead(
                thread_id=thread_id,
                title=self._title_for(thread_id, None, None),
                last_occurred_at=None,
                last_content=None,
            )
        channel_id = str(context.user.id)
        summary = self.web_chat_repository.thread_summary(
            connection_id=connection.id, channel_id=channel_id, thread_id=thread_id
        )
        meta = self.web_chat_repository.get_thread_metadata(
            connection_id=connection.id, channel_id=channel_id, thread_id=thread_id
        )
        return WebChatThreadRead(
            thread_id=thread_id,
            title=self._title_for(
                thread_id, (meta.display_name or meta.generated_title) if meta else None, summary.first_content
            ),
            last_message_id=summary.last_message_id,
            last_occurred_at=summary.last_occurred_at,
            last_content=summary.last_content,
            archived=meta is not None and meta.deleted_at is not None,
        )

    def rename_thread(
        self,
        agent_id: UUID,
        thread_id: str,
        display_name: str,
        context: CurrentUserContext,
    ) -> WebChatThreadRead:
        agent = self.authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        connection = self._get_or_create_connection(agent.id, agent.organization_id)
        channel_id = str(context.user.id)
        self.web_chat_repository.rename_thread(
            connection_id=connection.id,
            channel_id=channel_id,
            thread_id=thread_id,
            display_name=display_name.strip(),
        )
        self._wake_thread_lists(agent.id)
        threads = self.list_threads(agent_id, context)
        for thread in threads:
            if thread.thread_id == thread_id:
                return thread
        # No messages yet — nothing for list_threads to surface a preview
        # from, but the rename itself is already durable.
        return WebChatThreadRead(
            thread_id=thread_id,
            title=display_name.strip(),
            last_occurred_at=None,
            last_content=None,
        )

    def delete_thread(self, agent_id: UUID, thread_id: str, context: CurrentUserContext) -> None:
        agent = self.authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        connection = self._get_existing_connection(agent.id)
        if connection is None:
            return
        self.web_chat_repository.soft_delete_thread(
            connection_id=connection.id,
            channel_id=str(context.user.id),
            thread_id=thread_id,
        )
        self._wake_thread_lists(agent.id)

    def restore_thread(self, agent_id: UUID, thread_id: str, context: CurrentUserContext) -> None:
        agent = self.authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        connection = self._get_existing_connection(agent.id)
        if connection is None:
            return
        channel_id = str(context.user.id)
        self.web_chat_repository.restore_thread_if_deleted(
            connection_id=connection.id,
            channel_id=channel_id,
            thread_id=thread_id,
        )
        self._request_title(connection_id=connection.id, channel_id=channel_id, thread_id=thread_id)
        self._wake_thread_lists(agent.id)

    def _request_title(self, *, connection_id: UUID, channel_id: str, thread_id: str) -> None:
        """Ask for a generated title without failing the change that already committed."""
        try:
            self.titles.request(connection_id=connection_id, channel_id=channel_id, thread_id=thread_id)
        except Exception:
            logger.exception("Could not request a title for Web Chat thread %s", thread_id)

    def _wake_thread_lists(self, agent_id: UUID) -> None:
        try:
            self.signals.publish(agent_id, CommunicationSignal(type=CommunicationSignalType.THREADS_CHANGED))
        except RedisError:
            logger.warning("Could not signal Web Chat about a chat list change on Agent %s", agent_id)

    def stream_updates(
        self,
        agent_id: UUID,
        context: CurrentUserContext,
        thread_id: str,
        from_id: UUID | None = None,
    ) -> AsyncIterator[str]:
        """Authorize eagerly, then replay and asynchronously await committed signals."""
        agent = self.authorization.require_action(context, agent_id, PermissionKey.ACTIVITY_READ)
        connection = self._get_existing_connection(agent.id)
        location = self._location(context, thread_id)
        return self._stream_updates(
            agent_id=agent.id,
            connection_id=connection.id if connection is not None else None,
            channel_id=location.id,
            thread_id=location.thread_id or MAIN_THREAD_ID,
            from_id=from_id,
        )

    async def _message_updates(
        self,
        *,
        agent_id: UUID,
        connection_id: UUID | None,
        channel_id: str,
        thread_id: str,
        from_id: UUID | None = None,
    ) -> AsyncGenerator[WebChatMessageRead | None]:
        cursor = await self.signals.latest_cursor_async(agent_id)
        # A stream is a GET path too: opening it must not create the built-in
        # Connection. Re-check after taking the cursor so a first send racing
        # stream setup is still included in the initial replay.
        if connection_id is None:
            connection = await asyncio.to_thread(self._get_existing_connection, agent_id)
            connection_id = connection.id if connection is not None else None
        last_message_id = from_id
        if connection_id is not None:
            page = await asyncio.to_thread(
                self._list_messages_for_connection,
                connection_id=connection_id,
                channel_id=channel_id,
                thread_id=thread_id,
                after_id=None,
                from_id=from_id,
            )
            while True:
                for message in page:
                    last_message_id = message.id
                    yield message
                if from_id is None or len(page) < MESSAGE_PAGE_LIMIT:
                    break
                page = await asyncio.to_thread(
                    self._list_messages_for_connection,
                    connection_id=connection_id,
                    channel_id=channel_id,
                    thread_id=thread_id,
                    after_id=last_message_id,
                )

        while True:
            cursor, notifications = await self.signals.wait_async(agent_id, cursor)
            if not notifications:
                yield None
                continue

            if connection_id is None:
                connection = await asyncio.to_thread(self._get_existing_connection, agent_id)
                connection_id = connection.id if connection is not None else None
                if connection_id is None:
                    continue

            refreshed_ids: set[UUID] = set()
            messages = await asyncio.to_thread(
                self._list_messages_for_connection,
                connection_id=connection_id,
                channel_id=channel_id,
                thread_id=thread_id,
                after_id=last_message_id,
            )
            for message in messages:
                last_message_id = message.id
                refreshed_ids.add(message.id)
                yield message

            for signal in notifications:
                if (
                    signal.type
                    not in {
                        CommunicationSignalType.DELIVERY_CANCELLED,
                        CommunicationSignalType.MESSAGE_CHANGED,
                    }
                    or signal.delivery_id is None
                ):
                    continue
                message = await asyncio.to_thread(
                    self._message_for_delivery,
                    delivery_id=signal.delivery_id,
                    connection_id=connection_id,
                    channel_id=channel_id,
                    thread_id=thread_id,
                )
                if message is None or message.id in refreshed_ids:
                    continue
                yield message

    async def _stream_updates(
        self,
        *,
        agent_id: UUID,
        connection_id: UUID | None,
        channel_id: str,
        thread_id: str,
        from_id: UUID | None = None,
    ) -> AsyncIterator[str]:
        # Open with a comment at once: the API's GZip middleware holds the
        # response headers until the first body chunk, and a chat with nothing
        # to replay would otherwise stay "connecting" until the first keep-alive.
        yield ": connected\n\n"
        async for message in self._message_updates(
            agent_id=agent_id,
            connection_id=connection_id,
            channel_id=channel_id,
            thread_id=thread_id,
            from_id=from_id,
        ):
            yield ": keep-alive\n\n" if message is None else f"data: {message.model_dump_json()}\n\n"

    async def await_reply(
        self,
        agent_id: UUID,
        context: CurrentUserContext,
        thread_id: str,
        sent: SentWebChatMessage,
        timeout_seconds: float,
    ) -> WebChatTurnRead:
        """Follow one sent message until its turn settles, the Agent asks for approval, or the timeout passes.

        The turn is read whole on every wakeup: the sent message and only the replies to its delivery.
        """
        agent = await asyncio.to_thread(
            self.authorization.require_action, context, agent_id, PermissionKey.ACTIVITY_READ
        )
        connection = await asyncio.to_thread(self._get_existing_connection, agent.id)
        if connection is None:
            return _turn(thread_id, sent.message, [])
        location = self._location(context, thread_id)
        read_turn = partial(
            self._read_turn,
            delivery_id=sent.delivery_id,
            connection_id=connection.id,
            channel_id=location.id,
            thread_id=location.thread_id or MAIN_THREAD_ID,
        )

        async def current_turn() -> WebChatTurnRead:
            message, replies = await asyncio.to_thread(read_turn)
            return _turn(thread_id, message or sent.message, replies)

        cursor = await self.signals.latest_cursor_async(agent.id)
        turn = await current_turn()
        try:
            async with asyncio.timeout(timeout_seconds):
                while turn.status == WebChatTurnStatus.PENDING:
                    cursor, notifications = await self.signals.wait_async(agent.id, cursor)
                    if notifications:
                        turn = await current_turn()
        except TimeoutError:
            pass
        return turn

    def _read_turn(
        self,
        *,
        delivery_id: UUID,
        connection_id: UUID,
        channel_id: str,
        thread_id: str,
    ) -> tuple[WebChatMessageRead | None, list[WebChatMessageRead]]:
        read = partial(
            self._message_for_delivery, connection_id=connection_id, channel_id=channel_id, thread_id=thread_id
        )
        message = read(delivery_id=delivery_id)
        reply_ids = self.web_chat_repository.reply_delivery_ids(
            source_delivery_id=delivery_id, connection_id=connection_id
        )
        replies = [reply for reply_id in reply_ids if (reply := read(delivery_id=reply_id)) is not None]
        return message, replies

    def stream_threads(self, agent_id: UUID, context: CurrentUserContext) -> AsyncIterator[str]:
        """Authorize eagerly, then send the chat list on connect and whenever a wakeup changes it."""
        agent = self.authorization.require_action(context, agent_id, PermissionKey.ACTIVITY_READ)
        return self._stream_threads(agent_id=agent.id, channel_id=str(context.user.id))

    async def _stream_threads(self, *, agent_id: UUID, channel_id: str) -> AsyncIterator[str]:
        cursor = await self.signals.latest_cursor_async(agent_id)
        sent: str | None = None
        refresh = True
        threads_changed = False
        while True:
            if refresh:
                payload = await asyncio.to_thread(self._thread_list_payload, agent_id, channel_id)
                if payload != sent or threads_changed:
                    sent = payload
                    yield f"data: {payload}\n\n"
            cursor, notifications = await self.signals.wait_async(agent_id, cursor)
            refresh = bool(notifications)
            threads_changed = any(signal.type == CommunicationSignalType.THREADS_CHANGED for signal in notifications)
            if not notifications:
                yield ": keep-alive\n\n"

    def _thread_list_payload(self, agent_id: UUID, channel_id: str) -> str:
        connection = self._get_existing_connection(agent_id)
        threads = (
            self._threads_for_connection(connection_id=connection.id, channel_id=channel_id)
            if connection is not None
            else []
        )
        return THREAD_LIST_ADAPTER.dump_json(threads).decode()

    def _message_for_delivery(
        self,
        *,
        delivery_id: UUID,
        connection_id: UUID,
        channel_id: str,
        thread_id: str,
    ) -> WebChatMessageRead | None:
        result = self.web_chat_repository.get_message_for_delivery(
            delivery_id=delivery_id,
            connection_id=connection_id,
            channel_id=channel_id,
            thread_id=thread_id,
        )
        if result is None:
            return None
        message, delivery_state = result
        return self._message_read(message, delivery_state)

    @staticmethod
    def _message_read(
        message: AgentChatMessage,
        delivery_state: WebChatDeliveryState | None,
    ) -> WebChatMessageRead:
        return WebChatMessageRead(
            id=message.id,
            direction=message.direction,
            content=message.content,
            occurred_at=message.occurred_at,
            delivery_status=(
                delivery_state.status if delivery_state is not None else CommunicationDeliveryStatus.SUCCEEDED
            ),
            cancel_requested_at=delivery_state.cancel_requested_at if delivery_state is not None else None,
            approval=delivery_state.approval if delivery_state is not None else None,
            error_message=delivery_state.error_message if delivery_state is not None else None,
            live_text=delivery_state.live_text if delivery_state is not None else None,
            live_status=delivery_state.live_status if delivery_state is not None else None,
            attachments=delivery_state.attachments if delivery_state is not None else [],
        )

    @staticmethod
    def _title_for(thread_id: str, display_name: str | None, first_content: str | None) -> str:
        if display_name:
            return display_name
        if first_content:
            collapsed = " ".join(first_content.split())
            if len(collapsed) > TITLE_PREVIEW_LENGTH:
                return collapsed[:TITLE_PREVIEW_LENGTH].rstrip() + "…"
            return collapsed
        if thread_id == MAIN_THREAD_ID:
            return "Main chat"
        return f"Chat {thread_id[:8]}"

    def _location(self, context: CurrentUserContext, thread_id: str) -> ConversationLocation:
        channel_id = str(context.user.id)
        return ConversationLocation(id=channel_id, type="DM", thread_id=thread_id or MAIN_THREAD_ID)

    def _get_existing_connection(self, agent_id: UUID) -> CommunicationConnection | None:
        return self.connections.get_active_by_platform_key(agent_id, WebPlatformPlugin.key)

    def _get_or_create_connection(self, agent_id: UUID, organization_id: UUID) -> CommunicationConnection:
        existing = self._get_existing_connection(agent_id)
        if existing is not None:
            return existing
        connection = CommunicationConnection(
            organization_id=organization_id,
            agent_id=agent_id,
            platform_key=WebPlatformPlugin.key,
            display_name=WEB_CONNECTION_DISPLAY_NAME,
            enabled=True,
            schema_version=1,
            settings={},
            credentials_encrypted=encrypt_token("{}", self.config.agent_token_encryption_key),
            observed_status=ConnectionObservedStatus.CONNECTED,
        )
        try:
            return self.connections.create(connection)
        except CommunicationConnectionConflictError:
            # Lost a create race against another request for the same Agent's
            # first message; the winner's row is what we want.
            existing = self._get_existing_connection(agent_id)
            if existing is None:
                raise
            return existing
