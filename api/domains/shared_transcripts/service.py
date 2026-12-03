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

from api.domains.agents.authorization import AgentAuthorization
from api.domains.agents.models import Agent
from api.domains.auth.models import CurrentUserContext
from api.domains.communications.plugins.web import WebPlatformPlugin
from api.domains.communications.repository import CommunicationConnectionRepository
from api.domains.conversations.models import AgentChatMessage, MessageDirection
from api.domains.events.catalog import SHARED_TRANSCRIPT_CREATED, SHARED_TRANSCRIPT_REVOKED
from api.domains.events.dispatch import EventDeliveryDispatcher
from api.domains.onboarding.settings_service import TrialSettingsService
from api.domains.rbac.catalog import PermissionKey
from api.domains.rbac.policy import PermissionPolicy
from api.domains.shared_transcripts.models import (
    MAX_PREVIEW_MESSAGES,
    MAX_SHARED_MESSAGES,
    MAX_TITLE_LENGTH,
    CopiedMessage,
    PublicSharedTranscript,
    PublicSharedTranscriptMessage,
    SharedTranscript,
    SharedTranscriptCreate,
    SharedTranscriptCreated,
    SharedTranscriptListItem,
    SharedTranscriptPreview,
    SharedTranscriptPreviewMessage,
    SharedTranscriptRead,
    SharedTranscriptSourceKind,
    SharedTranscriptStatus,
    SharedTranscriptUpdate,
)
from api.domains.shared_transcripts.rate_limit import PublicReadRateLimiter
from api.domains.shared_transcripts.repository import AuditActor, SharedTranscriptRepository
from api.domains.web_chat.repository import WebChatRepository
from api.infrastructure.shared.models import PaginatedItems

DEFAULT_TITLE_LENGTH = 80
_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")
_NOT_FOUND = "Shared Transcript not found"
_PARTICIPANT = "Participant 1"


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
    sharer_label: str | None = None,
) -> list[CopiedMessage]:
    """Copy messages, labelling every sender but the Agent as a numbered participant.

    Participants are numbered by first appearance. ``sharer_label`` is for a Web Chat
    thread, which is the sharer's own: every message not from the Agent is theirs and
    carries that label ("Participant 1", or their name when they chose to show it).
    """
    numbers: dict[str, int] = {}
    snapshot = []
    for message in messages:
        if message.direction == MessageDirection.OUTBOUND:
            snapshot.append(CopiedMessage(from_agent=True, sender_label="", content=message.content))
            continue
        if sharer_label is not None:
            label = sharer_label
        else:
            sender_key = message.sender_id or message.sender_name or ""
            label = f"Participant {numbers.setdefault(sender_key, len(numbers) + 1)}"
        snapshot.append(CopiedMessage(from_agent=False, sender_label=label, content=message.content))
    return snapshot


def select_messages(
    window: Sequence[AgentChatMessage],
    *,
    first_id: UUID | None,
    last_id: UUID | None,
    excluded_ids: Sequence[UUID],
) -> list[AgentChatMessage]:
    """The messages a share holds: a consecutive range of ``window``, minus exclusions.

    Without ``first_id`` the range starts at the oldest message; without ``last_id`` it
    ends at the newest. The range may span at most ``MAX_SHARED_MESSAGES`` messages.
    """
    if not window:
        raise _bad_request("This thread has no messages to share.")
    positions = {message.id: index for index, message in enumerate(window)}
    try:
        start = positions[first_id] if first_id is not None else 0
        end = positions[last_id] if last_id is not None else len(window) - 1
    except KeyError:
        raise _bad_request("That message is no longer in this thread. Reopen the preview and try again.") from None
    if start > end:
        raise _bad_request("The range must start before it ends.")
    if end - start + 1 > MAX_SHARED_MESSAGES:
        raise _bad_request(
            f"A Shared Transcript holds at most {MAX_SHARED_MESSAGES} messages in a row. Choose a shorter range."
        )
    span = window[start : end + 1]
    excluded = set(excluded_ids)
    if not excluded <= {message.id for message in span}:
        raise _bad_request("Only messages inside the range can be left out.")
    selected = [message for message in span if message.id not in excluded]
    if not selected:
        raise _bad_request("Choose at least one message to share.")
    return selected


def _bad_request(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=detail)


@inject
@singleton
@dataclass
class SharedTranscriptService:
    authorization: AgentAuthorization
    permission_policy: PermissionPolicy
    repository: SharedTranscriptRepository
    connections: CommunicationConnectionRepository
    web_chat: WebChatRepository
    trial_settings: TrialSettingsService
    dispatcher: EventDeliveryDispatcher
    rate_limiter: PublicReadRateLimiter

    def preview_web_chat_thread(
        self, context: CurrentUserContext, agent_id: UUID, thread_id: str
    ) -> SharedTranscriptPreview:
        """The latest messages of the requester's own thread, labelled as they would be shared."""
        agent = self.authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        window, has_earlier = self._web_chat_window(context, agent, thread_id)
        labels = snapshot_messages(window, sharer_label=_PARTICIPANT)
        return SharedTranscriptPreview(
            messages=[
                SharedTranscriptPreviewMessage(
                    id=message.id,
                    from_agent=label.from_agent,
                    sender_label=agent.name if label.from_agent else label.sender_label,
                    content=message.content,
                    occurred_at=message.occurred_at,
                )
                for message, label in zip(window, labels, strict=True)
            ],
            has_earlier=has_earlier,
            own_name=self._own_name(context),
        )

    def share_web_chat_thread(
        self, context: CurrentUserContext, agent_id: UUID, data: SharedTranscriptCreate
    ) -> SharedTranscriptCreated:
        agent = self.authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        thread_id = data.source.thread_id
        window, _ = self._web_chat_window(context, agent, thread_id)
        selected = select_messages(
            window,
            first_id=data.first_message_id,
            last_id=data.last_message_id,
            excluded_ids=data.excluded_message_ids,
        )
        sharer_label = _PARTICIPANT
        if data.show_own_name:
            own_name = self._own_name(context)
            if own_name is None:
                raise _bad_request("Add your name to your profile to show it on a Shared Transcript.")
            sharer_label = own_name

        title = (data.title or "").strip() or default_title(selected[0].content)
        token = secrets.token_urlsafe(32)
        transcript = SharedTranscript(
            organization_id=agent.organization_id,
            agent_id=agent.id,
            token_hash=hash_token(token),
            title=title[:MAX_TITLE_LENGTH],
            agent_name=agent.name,
            platform_key=WebPlatformPlugin.key,
            source_kind=SharedTranscriptSourceKind.WEB_CHAT_THREAD,
            source_connection_id=selected[0].connection_id,
            # A Web Chat thread belongs to the person chatting: their user id is its channel.
            source_channel_id=str(context.user.id),
            source_thread_id=thread_id,
            message_count=len(selected),
            shared_by_user_id=context.user.id,
            shared_by_display=context.user.email,
        )
        delivery_ids = self.repository.create(
            transcript,
            snapshot_messages(selected, sharer_label=sharer_label),
            self._actor(context),
            SHARED_TRANSCRIPT_CREATED,
        )
        self.dispatcher.enqueue_immediate(delivery_ids)
        return SharedTranscriptCreated(shared_transcript=self._read(transcript), token=token, path=f"/s/{token}")

    def update(
        self, context: CurrentUserContext, transcript_id: UUID, data: SharedTranscriptUpdate
    ) -> SharedTranscriptRead:
        """Rename a live Shared Transcript. Its title is the only thing that can change."""
        organization_id = context.require_current_user_organization().organization_id
        title = data.title.strip()
        if not title:
            raise _bad_request("The title can't be empty.")
        transcript = self._changeable(context, organization_id, transcript_id)
        updated = self.repository.update_title(transcript.id, organization_id, title)
        if updated is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND)
        return self._read(updated)

    def list_shares(
        self, context: CurrentUserContext, page: int, page_size: int
    ) -> PaginatedItems[SharedTranscriptListItem]:
        """Everyone's for an Owner or Admin; a Member's own otherwise."""
        organization_id = context.require_current_user_organization().organization_id
        manages = self._manages(context, organization_id)
        rows, total = self.repository.list_in_organization(
            organization_id,
            shared_by_user_id=None if manages else context.user.id,
            offset=(page - 1) * page_size,
            limit=page_size,
        )
        items = [
            SharedTranscriptListItem(
                **self._read(transcript).model_dump(),
                agent_name=transcript.agent_name,
                status=(
                    SharedTranscriptStatus.REVOKED
                    if transcript.revoked_at is not None
                    else SharedTranscriptStatus.AGENT_DELETED
                    if agent_deleted
                    else SharedTranscriptStatus.LIVE
                ),
                shared_by_display=transcript.shared_by_display,
                shared_by_me=transcript.shared_by_user_id == context.user.id,
            )
            for transcript, agent_deleted in rows
        ]
        return PaginatedItems(page=page, page_size=page_size, total=total, items=items)

    def revoke(self, context: CurrentUserContext, transcript_id: UUID) -> None:
        """By the sharer, or an Owner or Admin. Anyone else reads it as not found."""
        organization_id = context.require_current_user_organization().organization_id
        transcript = self._changeable(context, organization_id, transcript_id)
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
        if _TOKEN_PATTERN.fullmatch(token) is None:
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

    def _web_chat_window(
        self, context: CurrentUserContext, agent: Agent, thread_id: str
    ) -> tuple[list[AgentChatMessage], bool]:
        """The latest non-empty messages of the requester's own thread, oldest first, and
        whether older ones exist. The channel is always the caller's user id, so no request
        value can reach another person's thread."""
        connection = self.connections.get_active_by_platform_key(agent.id, WebPlatformPlugin.key)
        if connection is None:
            return [], False
        messages = self.web_chat.list_thread_messages(
            connection_id=connection.id,
            channel_id=str(context.user.id),
            thread_id=thread_id,
            limit=MAX_PREVIEW_MESSAGES + 1,
        )
        has_earlier = len(messages) > MAX_PREVIEW_MESSAGES
        window = messages[1:] if has_earlier else messages
        return [message for message in window if message.content.strip()], has_earlier

    @staticmethod
    def _own_name(context: CurrentUserContext) -> str | None:
        return (context.user.full_name or "").strip() or None

    def _manages(self, context: CurrentUserContext, organization_id: UUID) -> bool:
        return (
            self.permission_policy.resolve(context, organization_id, PermissionKey.SHARED_TRANSCRIPT_MANAGE) is not None
        )

    def _changeable(self, context: CurrentUserContext, organization_id: UUID, transcript_id: UUID) -> SharedTranscript:
        """A Shared Transcript the caller may rename or revoke: their own, or any of the
        Organization's for an Owner or Admin. Anything else is not found."""
        transcript = self.repository.get_in_organization(transcript_id, organization_id)
        if transcript is None or (
            transcript.shared_by_user_id != context.user.id and not self._manages(context, organization_id)
        ):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND)
        return transcript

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
