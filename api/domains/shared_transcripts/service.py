import hashlib
import math
import re
import secrets
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException, status
from injector import inject, singleton

from api.core.config import Config
from api.domains.agents.authorization import AgentAuthorization
from api.domains.auth.models import CurrentUserContext
from api.domains.communications.plugins.web import WebPlatformPlugin
from api.domains.communications.repository import CommunicationConnectionRepository
from api.domains.conversations.models import AgentChatMessage, MessageDirection
from api.domains.events.catalog import SHARED_TRANSCRIPT_CREATED, SHARED_TRANSCRIPT_REVOKED
from api.domains.events.dispatch import EventDeliveryDispatcher
from api.domains.onboarding.settings_service import TrialSettingsService
from api.domains.rbac.catalog import PermissionKey
from api.domains.shared_transcripts.models import (
    MAX_SHARED_MESSAGES,
    MAX_TITLE_LENGTH,
    CopiedMessage,
    PublicSharedTranscript,
    PublicSharedTranscriptMessage,
    SharedTranscript,
    SharedTranscriptAvailability,
    SharedTranscriptCreate,
    SharedTranscriptCreated,
    SharedTranscriptRead,
    SharedTranscriptSourceKind,
)
from api.domains.shared_transcripts.rate_limit import PublicReadRateLimiter
from api.domains.shared_transcripts.repository import AuditActor, SharedTranscriptRepository
from api.domains.web_chat.repository import WebChatRepository

DEFAULT_TITLE_LENGTH = 80
_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")
_NOT_FOUND = "Shared Transcript not found"


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def default_title(first_content: str) -> str:
    collapsed = " ".join(first_content.split())
    if len(collapsed) > DEFAULT_TITLE_LENGTH:
        return collapsed[:DEFAULT_TITLE_LENGTH].rstrip() + "…"
    return collapsed


def snapshot_messages(
    messages: Sequence[AgentChatMessage],
    *,
    shown_sender_id: str | None = None,
    shown_sender_name: str | None = None,
) -> list[CopiedMessage]:
    """Copy messages, labelling every sender but the Agent as a numbered participant.

    Participants are numbered by first appearance. The one sender named by
    ``shown_sender_id`` is labelled ``shown_sender_name`` instead (a Web Chat
    sharer who chose to show their own name).
    """
    numbers: dict[str, int] = {}
    snapshot = []
    for message in messages:
        if message.direction == MessageDirection.OUTBOUND:
            snapshot.append(CopiedMessage(from_agent=True, sender_label="", content=message.content))
            continue
        sender_key = message.sender_id or message.sender_name or ""
        if shown_sender_id is not None and shown_sender_name and sender_key == shown_sender_id:
            label = shown_sender_name
        else:
            number = numbers.setdefault(sender_key, len(numbers) + 1)
            label = f"Participant {number}"
        snapshot.append(CopiedMessage(from_agent=False, sender_label=label, content=message.content))
    return snapshot


@inject
@singleton
@dataclass
class SharedTranscriptService:
    config: Config
    authorization: AgentAuthorization
    repository: SharedTranscriptRepository
    connections: CommunicationConnectionRepository
    web_chat: WebChatRepository
    trial_settings: TrialSettingsService
    dispatcher: EventDeliveryDispatcher
    rate_limiter: PublicReadRateLimiter

    def availability(self, context: CurrentUserContext) -> SharedTranscriptAvailability:
        context.require_current_user_organization()
        return SharedTranscriptAvailability(available=self.config.shared_transcripts_enabled)

    def share_web_chat_thread(
        self, context: CurrentUserContext, agent_id: UUID, data: SharedTranscriptCreate
    ) -> SharedTranscriptCreated:
        self._require_enabled()
        agent = self.authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        # A Web Chat thread belongs to the person chatting: their user id is its channel.
        channel_id = str(context.user.id)
        thread_id = data.source.thread_id
        connection = self.connections.get_active_by_platform_key(agent.id, WebPlatformPlugin.key)
        source = (
            self.web_chat.list_thread_messages(
                connection_id=connection.id,
                channel_id=channel_id,
                thread_id=thread_id,
                limit=MAX_SHARED_MESSAGES + 1,
            )
            if connection is not None
            else []
        )
        if len(source) > MAX_SHARED_MESSAGES:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"A Shared Transcript holds at most {MAX_SHARED_MESSAGES} messages, and this thread has more.",
            )
        source = [message for message in source if message.content.strip()]
        if not source:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This thread has no messages to share.")

        title = (data.title or "").strip() or default_title(source[0].content)
        token = secrets.token_urlsafe(32)
        transcript = SharedTranscript(
            organization_id=agent.organization_id,
            agent_id=agent.id,
            token_hash=hash_token(token),
            title=title[:MAX_TITLE_LENGTH],
            agent_name=agent.name,
            platform_key=WebPlatformPlugin.key,
            source_kind=SharedTranscriptSourceKind.WEB_CHAT_THREAD,
            source_connection_id=connection.id if connection is not None else None,
            source_channel_id=channel_id,
            source_thread_id=thread_id,
            message_count=len(source),
            shared_by_user_id=context.user.id,
            shared_by_display=context.user.email,
        )
        delivery_ids = self.repository.create(
            transcript,
            snapshot_messages(source),
            self._actor(context),
            SHARED_TRANSCRIPT_CREATED,
        )
        self.dispatcher.enqueue_immediate(delivery_ids)
        return SharedTranscriptCreated(shared_transcript=self._read(transcript), token=token, path=f"/s/{token}")

    def revoke(self, context: CurrentUserContext, transcript_id: UUID) -> None:
        organization_id = context.require_current_user_organization().organization_id
        transcript = self.repository.get_in_organization(transcript_id, organization_id)
        if transcript is None or transcript.shared_by_user_id != context.user.id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND)
        delivery_ids = self.repository.revoke(
            transcript.id,
            organization_id,
            self._actor(context),
            SHARED_TRANSCRIPT_REVOKED,
            datetime.now(UTC),
        )
        self.dispatcher.enqueue_immediate(delivery_ids)

    def read_public(self, token: str) -> PublicSharedTranscript:
        """The unauthenticated read. Every reason it fails reads the same: not found."""
        if not self.config.shared_transcripts_enabled or _TOKEN_PATTERN.fullmatch(token) is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND)
        token_hash = hash_token(token)
        now = time.monotonic()
        self._raise_if_limited(self.rate_limiter.take_total(now))
        self._raise_if_limited(self.rate_limiter.take_link(token_hash, now))
        found = self.repository.read_public(token_hash)
        if found is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND)
        transcript, messages = found
        return PublicSharedTranscript(
            title=transcript.title,
            agent_name=transcript.agent_name,
            platform_key=transcript.platform_key,
            shared_at=transcript.created_at,
            messages=[
                PublicSharedTranscriptMessage(
                    from_agent=message.from_agent,
                    sender_label=transcript.agent_name if message.from_agent else message.sender_label,
                    content=message.content,
                )
                for message in messages
            ],
            show_signup_cta=self.trial_settings.signup_policy().self_signup_enabled,
        )

    def _require_enabled(self) -> None:
        if not self.config.shared_transcripts_enabled:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")

    @staticmethod
    def _raise_if_limited(wait: float) -> None:
        if wait > 0:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many requests",
                headers={"Retry-After": str(max(1, math.ceil(wait)))},
            )

    @staticmethod
    def _actor(context: CurrentUserContext) -> AuditActor:
        return AuditActor(user_id=context.user.id, display=context.user.email)

    @staticmethod
    def _read(transcript: SharedTranscript) -> SharedTranscriptRead:
        return SharedTranscriptRead(
            id=transcript.id,
            agent_id=transcript.agent_id,
            title=transcript.title,
            platform_key=transcript.platform_key,
            message_count=transcript.message_count,
            view_count=transcript.view_count,
            created_at=transcript.created_at,
            revoked_at=transcript.revoked_at,
        )
