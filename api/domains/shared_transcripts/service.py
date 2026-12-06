import hashlib
import math
import re
import secrets
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import HTTPException, status
from injector import inject, singleton

from api.core.config import Config
from api.domains.agents.authorization import AgentAuthorization
from api.domains.agents.models import Agent
from api.domains.auth.models import CurrentUserContext
from api.domains.communications.models import CommunicationConnection
from api.domains.communications.plugins.email import EmailPlatformPlugin
from api.domains.communications.plugins.web import WebPlatformPlugin
from api.domains.communications.repository import CommunicationConnectionRepository
from api.domains.conversations.models import AgentChatMessage, ConversationsCursor, MessageDirection
from api.domains.conversations.repository import ConversationRepository, LocationThread, MessagePosition
from api.domains.events.catalog import (
    SHARED_TRANSCRIPT_CREATED,
    SHARED_TRANSCRIPT_RESTORED,
    SHARED_TRANSCRIPT_REVOKED,
    SHARED_TRANSCRIPT_TAKEN_DOWN,
)
from api.domains.events.dispatch import EventDeliveryDispatcher
from api.domains.onboarding.settings_service import TrialSettingsService
from api.domains.rbac.catalog import PermissionKey
from api.domains.rbac.policy import AuthorizationScope, PermissionPolicy
from api.domains.shared_transcripts.mentions import mention_rewriter
from api.domains.shared_transcripts.models import (
    MAX_EARLIER_SHARES,
    MAX_PREVIEW_MESSAGES,
    MAX_SHARED_MESSAGES,
    MAX_SHARED_TEXT_BYTES,
    MAX_TITLE_LENGTH,
    PREVIEW_PAGE_SIZE,
    ConversationSource,
    CopiedMessage,
    PublicSharedTranscript,
    PublicSharedTranscriptMessage,
    SharedTranscript,
    SharedTranscriptCreate,
    SharedTranscriptCreated,
    SharedTranscriptListItem,
    SharedTranscriptListTab,
    SharedTranscriptPage,
    SharedTranscriptPreview,
    SharedTranscriptPreviewMessage,
    SharedTranscriptRead,
    SharedTranscriptSourceKind,
    SharedTranscriptStatus,
    SharedTranscriptTakenDown,
    SharedTranscriptUpdate,
    WebChatThreadSource,
)
from api.domains.shared_transcripts.rate_limit import PublicReadRateLimiter
from api.domains.shared_transcripts.redaction import redact
from api.domains.shared_transcripts.repository import (
    AuditActor,
    ListedShares,
    RestoreOutcome,
    SharedTranscriptRepository,
)
from api.domains.web_chat.repository import WebChatRepository
from api.infrastructure.crypto import decrypt_token, encrypt_token

DEFAULT_TITLE_LENGTH = 80
_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")
_LINK_TOKEN = re.compile(r"/s/([A-Za-z0-9_-]{43})(?![A-Za-z0-9_-])")
_NOT_FOUND = "Shared Transcript not found"
_CONVERSATION_NOT_FOUND = "Conversation not found"
_SHARER = "User 1"
# How many of a channel's latest messages the Agent's own mention id is inferred from.
_MENTION_SAMPLE = 500
# A thread's root without a thread id of its own is the message posted within this many
# seconds of the provider timestamp its replies carry, as the Conversations tab matches it.
_ROOT_MATCH_SECONDS = 5.0
_PROVIDER_TIMESTAMP = re.compile(r"[0-9]{1,12}(?:\.[0-9]+)?")


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def token_from_link(link: str) -> str | None:
    """The token in a pasted Share Link: its URL, its path or the bare token."""
    link = link.strip()
    if _TOKEN_PATTERN.fullmatch(link):
        return link
    match = _LINK_TOKEN.search(link)
    return match.group(1) if match else None


def default_title(first_content: str) -> str:
    collapsed = " ".join(first_content.split())
    if len(collapsed) > DEFAULT_TITLE_LENGTH:
        return collapsed[:DEFAULT_TITLE_LENGTH].rstrip() + "…"
    return collapsed


def snapshot_messages(
    messages: Sequence[AgentChatMessage],
    *,
    sharer_label: str | None = None,
    labels: Mapping[int, str] | None = None,
) -> list[CopiedMessage]:
    """Copy messages, labelling every sender but the Agent as a numbered user.

    Users are numbered by first appearance. ``sharer_label`` is for a Web Chat thread,
    which is the sharer's own: every message not from the Agent is theirs and carries
    that label ("User 1", or their name when they chose to show it). ``labels`` replaces
    a number's "User N" in a Conversations share.
    """
    snapshot = []
    for message, number in zip(messages, participant_numbers(messages), strict=True):
        if number is None:
            snapshot.append(CopiedMessage(from_agent=True, sender_label="", content=message.content))
            continue
        label = sharer_label if sharer_label is not None else (labels or {}).get(number, f"User {number}")
        snapshot.append(CopiedMessage(from_agent=False, sender_label=label, content=message.content))
    return snapshot


def participant_numbers(messages: Sequence[AgentChatMessage]) -> list[int | None]:
    """Each message's participant number, counting senders from 1 by first appearance;
    None for the Agent's own messages."""
    numbers: dict[str, int] = {}
    result: list[int | None] = []
    for message in messages:
        if message.direction == MessageDirection.OUTBOUND:
            result.append(None)
            continue
        sender_key = message.sender_id or message.sender_name or ""
        result.append(numbers.setdefault(sender_key, len(numbers) + 1))
    return result


def participant_labels(requested: Mapping[int, str], people: int, agent_name: str) -> dict[int, str]:
    """Each of a share's ``people`` numbers with its label: the sharer's, with whitespace
    collapsed, or "User N" when blank. Readers must be able to tell people apart, so no
    two labels may match, ignoring case, and none may be the Agent's name."""
    if not set(requested) <= set(range(1, people + 1)):
        raise _bad_request("A label must be for someone in the share. Reopen the preview and try again.")
    labels = {
        number: " ".join(requested.get(number, "").split()) or f"User {number}" for number in range(1, people + 1)
    }
    seen: set[str] = set()
    for label in labels.values():
        if label.casefold() == agent_name.casefold():
            raise _bad_request(f"“{label}” is the Agent's name. Choose another label.")
        if label.casefold() in seen:
            raise _bad_request(f"Two people can't both be “{label}”. Choose different labels.")
        seen.add(label.casefold())
    return labels


def thread_numbers(messages: Sequence[AgentChatMessage], thread_of: Mapping[UUID, object]) -> list[int | None]:
    """Each message's thread in a share, numbered from 1 in order of appearance. A thread
    counts only while the share holds two or more of its messages; a message outside a
    thread, or left alone in one, has None. ``thread_of`` maps a message to its thread."""
    held = Counter(thread_of.get(message.id) for message in messages)
    numbers: dict[object, int] = {}
    result: list[int | None] = []
    for message in messages:
        root = thread_of.get(message.id)
        result.append(None if root is None or held[root] < 2 else numbers.setdefault(root, len(numbers) + 1))
    return result


def participant_key(message: AgentChatMessage) -> str:
    """The same opaque key for every message from one sender, without their platform id."""
    sender = message.sender_id or message.sender_name or ""
    return hashlib.sha256(sender.encode()).hexdigest()[:16]


def match_roots(messages: Sequence[AgentChatMessage], thread_sizes: Mapping[str, int]) -> dict[UUID, str]:
    """Each message in a thread of two or more messages, mapped to the thread's id. A
    message without a thread id is a thread's root when it was posted within
    ``_ROOT_MATCH_SECONDS`` of a thread's provider timestamp; each thread has one root.
    ``thread_sizes`` counts the messages carrying each thread id in the whole channel."""
    stamps = {key: float(key) for key in thread_sizes if _PROVIDER_TIMESTAMP.fullmatch(key)}
    keys = {message.id: message.thread_id for message in messages if message.thread_id}
    rooted: set[str] = set()
    for message in sorted(messages, key=lambda m: (m.occurred_at, m.id)):
        if message.thread_id:
            continue
        at = message.occurred_at.timestamp()
        near = [
            (abs(stamp - at), key)
            for key, stamp in stamps.items()
            if key not in rooted and abs(stamp - at) <= _ROOT_MATCH_SECONDS
        ]
        if near:
            key = min(near)[1]
            keys[message.id] = key
            rooted.add(key)
    return {message_id: key for message_id, key in keys.items() if thread_sizes.get(key, 0) + (key in rooted) >= 2}


def thread_roots(
    messages: Sequence[AgentChatMessage], thread_of: Mapping[UUID, str], thread_sizes: Mapping[str, int]
) -> set[UUID]:
    """The messages among ``messages`` that start their thread, as the Conversations tab
    shows them: one matched to a thread without carrying its id (see ``match_roots``), or
    else the earliest carrying the thread's id at its provider timestamp, or else, for a
    thread not named by a timestamp, its earliest message when ``messages`` hold all of it.
    A thread whose root isn't among ``messages`` has none."""
    roots: dict[str, UUID] = {}
    for message in messages:
        key = thread_of.get(message.id)
        if key is not None and not message.thread_id:
            roots[key] = message.id
    for message in sorted(messages, key=lambda m: (m.occurred_at, m.id)):
        key = thread_of.get(message.id)
        if (
            key is not None
            and key not in roots
            and message.thread_id == key
            and _PROVIDER_TIMESTAMP.fullmatch(key)
            and abs(message.occurred_at.timestamp() - float(key)) <= _ROOT_MATCH_SECONDS
        ):
            roots[key] = message.id
    held = Counter(thread_of[message.id] for message in messages if message.id in thread_of)
    for message in sorted(messages, key=lambda m: (m.occurred_at, m.id)):
        key = thread_of.get(message.id)
        if (
            key is not None
            and key not in roots
            and not _PROVIDER_TIMESTAMP.fullmatch(key)
            and held[key] >= thread_sizes.get(key, 0)
        ):
            roots[key] = message.id
    return set(roots.values())


@dataclass(frozen=True)
class _Location:
    """One Conversations location the sharer may share from: a channel or direct message,
    or one thread of it."""

    agent: Agent
    connection: CommunicationConnection
    channel_id: str
    scope: AuthorizationScope
    thread: LocationThread | None


def select_messages(
    window: Sequence[AgentChatMessage],
    *,
    first_id: UUID | None,
    last_id: UUID | None,
    excluded_ids: Sequence[UUID],
    included_ids: Sequence[UUID] | None = None,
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
    if included_ids is not None and [message.id for message in selected] != list(included_ids):
        raise _bad_request("The conversation changed since you previewed it. Reopen the preview and try again.")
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
    conversations: ConversationRepository
    web_chat: WebChatRepository
    trial_settings: TrialSettingsService
    dispatcher: EventDeliveryDispatcher
    rate_limiter: PublicReadRateLimiter
    config: Config

    def preview_web_chat_thread(
        self, context: CurrentUserContext, agent_id: UUID, thread_id: str
    ) -> SharedTranscriptPreview:
        """The latest messages of the requester's own thread, labelled as they would be shared."""
        agent = self.authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        window, has_earlier = self._web_chat_window(context, agent, thread_id)
        labels = snapshot_messages(window, sharer_label=_SHARER)
        return SharedTranscriptPreview(
            messages=[
                SharedTranscriptPreviewMessage(
                    id=message.id,
                    from_agent=label.from_agent,
                    sender_label=agent.name if label.from_agent else label.sender_label,
                    content=redact(message.content),
                    occurred_at=message.occurred_at,
                )
                for message, label in zip(window, labels, strict=True)
            ],
            has_earlier=has_earlier,
            own_name=self._own_name(context),
            shares=self._earlier_shares(
                context,
                agent.id,
                kinds=[SharedTranscriptSourceKind.WEB_CHAT_THREAD],
                channel_id=str(context.user.id),
                thread_id=thread_id,
            ),
        )

    def preview_conversation(
        self,
        context: CurrentUserContext,
        agent_id: UUID,
        source: ConversationSource,
        before: MessagePosition | None = None,
    ) -> SharedTranscriptPreview:
        """One page of a channel's, direct message's or thread's messages with text, in plain
        time order, ending just before ``before`` (the latest page without it). Each
        carries its sender's name for the sharer alone. Only this page and a sample for
        inferring the Agent's mentions are read, never the whole history."""
        location = self._locate(context, agent_id, source)
        agent = location.agent
        rows = self._messages(location, before=before, limit=PREVIEW_PAGE_SIZE + 1)
        has_earlier = len(rows) > PREVIEW_PAGE_SIZE
        page = list(reversed(rows[:PREVIEW_PAGE_SIZE]))
        if not page and before is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_CONVERSATION_NOT_FOUND)
        rewrite = self._mention_rewriter(location)
        if location.thread is None:
            sizes = self._thread_sizes(location, page)
            thread_of = match_roots(page, sizes)
            roots = thread_roots(page, thread_of, sizes)
        else:
            thread_of = self._threads(location, page)
            roots = {location.thread.root_id} if thread_of else set()
        return SharedTranscriptPreview(
            messages=[
                SharedTranscriptPreviewMessage(
                    id=message.id,
                    from_agent=from_agent,
                    sender_label=agent.name if from_agent else "User",
                    content=redact(rewrite(message.content)),
                    occurred_at=message.occurred_at,
                    participant=None if from_agent else participant_key(message),
                    sender_name=None if from_agent else (message.sender_name or message.sender_id),
                    thread_key=thread_of.get(message.id),
                    thread_root=message.id in roots,
                )
                for message in page
                for from_agent in [message.direction == MessageDirection.OUTBOUND]
            ],
            has_earlier=has_earlier,
            next_cursor=(
                ConversationsCursor(before_occurred_at=page[0].occurred_at, before_id=page[0].id)
                if has_earlier
                else None
            ),
            own_name=None,
            # The links shared before come with the first page only.
            shares=[]
            if before is not None
            else self._earlier_shares(
                context,
                agent.id,
                kinds=[SharedTranscriptSourceKind.CONVERSATION_CHANNEL, SharedTranscriptSourceKind.CONVERSATION_THREAD],
                channel_id=source.channel_id,
                connection_id=location.connection.id,
                thread_id=None if source.thread_root_id is None else str(source.thread_root_id),
            ),
        )

    def _earlier_shares(
        self,
        context: CurrentUserContext,
        agent_id: UUID,
        *,
        kinds: Sequence[SharedTranscriptSourceKind],
        channel_id: str,
        connection_id: UUID | None = None,
        thread_id: str | None = None,
    ) -> list[SharedTranscriptListItem]:
        """Live links already shared from a place, for the sharer to copy again."""
        rows = self.repository.list_live_from(
            agent_id,
            kinds=kinds,
            channel_id=channel_id,
            connection_id=connection_id,
            thread_id=thread_id,
            limit=MAX_EARLIER_SHARES,
        )
        return [
            self._list_item(context, transcript, agent_deleted=False, may_restore=lambda _: False)
            for transcript in rows
        ]

    def share(
        self, context: CurrentUserContext, agent_id: UUID, data: SharedTranscriptCreate
    ) -> SharedTranscriptCreated:
        if isinstance(data.source, ConversationSource):
            return self._share_conversation(context, agent_id, data, data.source)
        return self._share_web_chat_thread(context, agent_id, data, data.source)

    def _share_web_chat_thread(
        self, context: CurrentUserContext, agent_id: UUID, data: SharedTranscriptCreate, source: WebChatThreadSource
    ) -> SharedTranscriptCreated:
        agent = self.authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        if data.participant_labels:
            raise _bad_request("Only people in a Conversations share can be labelled. Use “Show my name” instead.")
        thread_id = source.thread_id
        window, _ = self._web_chat_window(context, agent, thread_id)
        selected = self._select(window, data)
        sharer_label = _SHARER
        if data.show_own_name:
            own_name = self._own_name(context)
            if own_name is None:
                raise _bad_request("Add your name to your profile to show it on a Shared Transcript.")
            sharer_label = own_name
        return self._create(
            context,
            agent,
            data,
            snapshot_messages(selected, sharer_label=sharer_label),
            fallback_title=default_title(redact(selected[0].content)),
            platform_key=WebPlatformPlugin.key,
            source_kind=SharedTranscriptSourceKind.WEB_CHAT_THREAD,
            source_connection_id=selected[0].connection_id,
            # A Web Chat thread belongs to the person chatting: their user id is its channel.
            source_channel_id=str(context.user.id),
            source_thread_id=thread_id,
        )

    def _share_conversation(
        self, context: CurrentUserContext, agent_id: UUID, data: SharedTranscriptCreate, source: ConversationSource
    ) -> SharedTranscriptCreated:
        """Every sender but the Agent is a numbered user: nobody in a channel chose to be
        published, so no name is ever shown, and mentions lose their platform ids."""
        if data.show_own_name:
            raise _bad_request("Only a Web Chat sharer can show their name. Conversations are always anonymized.")
        location = self._locate(context, agent_id, source)
        agent, connection = location.agent, location.connection
        selected = self._select(self._range(location, data), data)
        people = max((number for number in participant_numbers(selected) if number is not None), default=0)
        labels = participant_labels(data.participant_labels, people, agent.name)
        rewrite = self._mention_rewriter(location)
        copied = [
            replace(message, content=rewrite(message.content), thread=thread)
            for message, thread in zip(
                snapshot_messages(selected, labels=labels),
                thread_numbers(selected, self._threads(location, selected)),
                strict=True,
            )
        ]
        return self._create(
            context,
            agent,
            data,
            copied,
            # Never someone's words: the title reaches the audit log, the unfurl card and
            # a Platform Administrator's takedown answer.
            fallback_title=f"Conversation with {agent.name}",
            platform_key=connection.platform_key,
            source_kind=(
                SharedTranscriptSourceKind.CONVERSATION_CHANNEL
                if source.thread_root_id is None
                else SharedTranscriptSourceKind.CONVERSATION_THREAD
            ),
            source_connection_id=connection.id,
            source_channel_id=source.channel_id,
            source_thread_id=None if source.thread_root_id is None else str(source.thread_root_id),
        )

    @staticmethod
    def _select(window: Sequence[AgentChatMessage], data: SharedTranscriptCreate) -> list[AgentChatMessage]:
        return select_messages(
            window,
            first_id=data.first_message_id,
            last_id=data.last_message_id,
            excluded_ids=data.excluded_message_ids,
            included_ids=data.included_message_ids,
        )

    def _create(
        self,
        context: CurrentUserContext,
        agent: Agent,
        data: SharedTranscriptCreate,
        messages: list[CopiedMessage],
        *,
        fallback_title: str,
        platform_key: str,
        source_kind: SharedTranscriptSourceKind,
        source_connection_id: UUID | None,
        source_channel_id: str,
        source_thread_id: str | None,
    ) -> SharedTranscriptCreated:
        # Every share, from any source: no email address or well-known secret is published.
        messages = [replace(message, content=redact(message.content)) for message in messages]
        if sum(len(message.content.encode()) for message in messages) > MAX_SHARED_TEXT_BYTES:
            raise _bad_request(
                f"A Shared Transcript holds at most {MAX_SHARED_TEXT_BYTES // 1_000_000} MB of text. "
                "Choose a shorter range or leave out long messages."
            )
        title = (data.title or "").strip() or fallback_title
        token = secrets.token_urlsafe(32)
        transcript = SharedTranscript(
            organization_id=agent.organization_id,
            agent_id=agent.id,
            token_hash=hash_token(token),
            token_encrypted=encrypt_token(token, self.config.agent_token_encryption_key),
            title=title[:MAX_TITLE_LENGTH],
            agent_name=agent.name,
            platform_key=platform_key,
            source_kind=source_kind,
            source_connection_id=source_connection_id,
            source_channel_id=source_channel_id,
            source_thread_id=source_thread_id,
            message_count=len(messages),
            shared_by_user_id=context.user.id,
            shared_by_display=context.user.email,
        )
        delivery_ids = self.repository.create(transcript, messages, self._actor(context), SHARED_TRANSCRIPT_CREATED)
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
        self,
        context: CurrentUserContext,
        page: int,
        page_size: int,
        tab: SharedTranscriptListTab | None = None,
        query: str = "",
    ) -> SharedTranscriptPage:
        """Everyone's for an Owner or Admin; a Member's own otherwise."""
        organization_id = context.require_current_user_organization().organization_id
        manages = self._manages(context, organization_id)
        listed = self.repository.list_in_organization(
            organization_id,
            shared_by_user_id=None if manages else context.user.id,
            offset=(page - 1) * page_size,
            limit=page_size,
            live=None if tab is None else tab == SharedTranscriptListTab.LIVE,
            title_contains=query.strip() or None,
        )
        return self._page(context, listed, page, page_size, may_restore=self._restore_check(context, manages))

    def list_agent_shares(
        self,
        context: CurrentUserContext,
        agent_id: UUID,
        page: int,
        page_size: int,
        tab: SharedTranscriptListTab | None = None,
        query: str = "",
    ) -> SharedTranscriptPage:
        """Every share of one Agent, whoever made it, for its Agent Owners (and so the
        Organization's Owners and Admins)."""
        agent = self.authorization.require_action(context, agent_id, PermissionKey.AGENT_CONVERSATION_SHARE)
        listed = self.repository.list_in_organization(
            agent.organization_id,
            shared_by_user_id=None,
            agent_id=agent.id,
            offset=(page - 1) * page_size,
            limit=page_size,
            live=None if tab is None else tab == SharedTranscriptListTab.LIVE,
            title_contains=query.strip() or None,
        )
        return self._page(context, listed, page, page_size, may_restore=lambda _: True)

    def _page(
        self,
        context: CurrentUserContext,
        listed: ListedShares,
        page: int,
        page_size: int,
        *,
        may_restore: Callable[[SharedTranscript], bool],
    ) -> SharedTranscriptPage:
        """``may_restore``: whether the caller may restore a row, were it revoked."""
        items = [
            self._list_item(context, transcript, agent_deleted=agent_deleted, may_restore=may_restore)
            for transcript, agent_deleted in listed.rows
        ]
        return SharedTranscriptPage(
            page=page,
            page_size=page_size,
            total=listed.total,
            items=items,
            live_count=listed.live_count,
            revoked_count=listed.revoked_count,
        )

    def _list_item(
        self,
        context: CurrentUserContext,
        transcript: SharedTranscript,
        *,
        agent_deleted: bool,
        may_restore: Callable[[SharedTranscript], bool],
    ) -> SharedTranscriptListItem:
        # A takedown, then a deleted Agent, end a link for good, so they win over Revoked.
        share_status = (
            SharedTranscriptStatus.TAKEN_DOWN
            if transcript.taken_down_at is not None
            else SharedTranscriptStatus.AGENT_DELETED
            if agent_deleted
            else SharedTranscriptStatus.REVOKED
            if transcript.revoked_at is not None
            else SharedTranscriptStatus.LIVE
        )
        return SharedTranscriptListItem(
            **self._read(transcript).model_dump(),
            agent_name=transcript.agent_name,
            path=f"/s/{decrypt_token(transcript.token_encrypted, self.config.agent_token_encryption_key)}",
            status=share_status,
            can_restore=share_status == SharedTranscriptStatus.REVOKED and may_restore(transcript),
            shared_by_display=transcript.shared_by_display,
            shared_by_me=transcript.shared_by_user_id == context.user.id,
            revoked_by_me=transcript.revoked_at is not None and transcript.revoked_by_user_id == context.user.id,
        )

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

    def take_down(self, context: CurrentUserContext, link: str) -> SharedTranscriptTakenDown:
        """A Platform Administrator revokes a Shared Transcript from its Share Link, in any
        Organization. Only the link finds it, so there is nothing to browse."""
        context.require_platform_admin()
        token = token_from_link(link)
        if token is None:
            raise _bad_request("That isn't a Share Link. Paste the whole link, like https://…/s/….")
        actor = AuditActor(user_id=context.user.id, display=context.user.email, platform=True)
        taken = self.repository.take_down(hash_token(token), actor, SHARED_TRANSCRIPT_TAKEN_DOWN, datetime.now(UTC))
        if taken is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No Shared Transcript has that link.")
        self.dispatcher.enqueue_immediate(taken.delivery_ids)
        return SharedTranscriptTakenDown(
            title=taken.transcript.title,
            agent_name=taken.transcript.agent_name,
            organization_name=taken.organization_name,
            already_revoked=taken.already_revoked,
        )

    def restore(self, context: CurrentUserContext, transcript_id: UUID) -> SharedTranscriptRead:
        """Reopen a revoked share's same Share Link. Owners, Admins and the Agent's Agent
        Owners may restore any; a sharer only a revocation they made, and only while they
        still hold the Permission they shared with, so a sharer can't undo the revocation
        of someone who pulled their link. A Platform Administrator's takedown, or a share
        of a deleted Agent, can't be restored."""
        organization_id = context.require_current_user_organization().organization_id
        transcript = self._changeable(context, organization_id, transcript_id)
        restored = self.repository.restore(
            transcript.id,
            organization_id,
            self._actor(context),
            SHARED_TRANSCRIPT_RESTORED,
            datetime.now(UTC),
            allowed=self._restore_check(context, self._manages(context, organization_id)),
        )
        if restored.outcome == RestoreOutcome.TAKEN_DOWN:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A Platform Administrator took this link down. It can't be restored.",
            )
        if restored.outcome == RestoreOutcome.AGENT_DELETED:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="Its Agent was deleted, so the link can't be restored."
            )
        if restored.outcome == RestoreOutcome.FORBIDDEN:
            row = restored.transcript
            revoked_by_another = (
                row is not None and row.revoked_at is not None and row.revoked_by_user_id != context.user.id
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Someone else revoked this link. Ask an Owner, an Admin or the Agent's owner to restore it."
                if revoked_by_another
                else "You no longer have access to share from this Agent, so you can't restore its link.",
            )
        if restored.transcript is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND)
        self.dispatcher.enqueue_immediate(restored.delivery_ids)
        return self._read(restored.transcript)

    def read_public(self, token: str) -> PublicSharedTranscript:
        """The unauthenticated read. Every reason it fails reads the same: not found."""
        if _TOKEN_PATTERN.fullmatch(token) is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND)
        token_hash = hash_token(token)
        # Only a link that reads spends the limits: made-up tokens must not use up the
        # whole read's budget, nor fill the per-link buckets.
        if not self.repository.is_live(token_hash):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND)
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
                    thread=message.thread,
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

    def _locate(self, context: CurrentUserContext, agent_id: UUID, source: ConversationSource) -> _Location:
        """The location to share from, once the requester may share it. The Web Chat
        Connection is not a Conversation: it is shared from the Chat tab. An email
        Connection's can't be shared at all."""
        agent = self.authorization.require_visible(context, agent_id)
        scope = self.authorization.require_action_for_visible(context, agent, PermissionKey.AGENT_CONVERSATION_SHARE)
        connection = self.connections.get_for_agent(source.connection_id, agent.id)
        if connection is None or connection.platform_key == WebPlatformPlugin.key:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_CONVERSATION_NOT_FOUND)
        if connection.platform_key == EmailPlatformPlugin.key:
            # Quoted replies, signatures and addresses name people, and nothing rewrites them.
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Email conversations can't be shared: quoted replies and signatures would name people.",
            )
        location = _Location(agent, connection, source.channel_id, scope, thread=None)
        if source.thread_root_id is None:
            return location
        roots = self._messages(location, ids=[source.thread_root_id], limit=1)
        if not roots:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_CONVERSATION_NOT_FOUND)
        root = roots[0]
        key = root.thread_id or match_roots([root], self._thread_sizes(location, [root])).get(root.id)
        thread = LocationThread(root_id=root.id, key=key)
        if root.thread_id and self._is_reply(location, root, root.thread_id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_CONVERSATION_NOT_FOUND)
        return replace(location, thread=thread)

    def _is_reply(self, location: _Location, message: AgentChatMessage, key: str) -> bool:
        """Whether a message carrying thread id ``key`` is a reply, not its thread's root:
        the thread holds an earlier message, or a message without a thread id was posted at
        ``key``, the thread's provider timestamp (the root the Conversations tab shows)."""
        thread = LocationThread(root_id=message.id, key=key)
        if self._messages(
            replace(location, thread=thread), before=MessagePosition(message.occurred_at, message.id), limit=1
        ):
            return True
        if not _PROVIDER_TIMESTAMP.fullmatch(key):
            return False
        stamp = datetime.fromtimestamp(float(key), UTC)
        near = self._messages(
            location,
            since=MessagePosition(stamp - timedelta(seconds=_ROOT_MATCH_SECONDS), UUID(int=0)),
            until=MessagePosition(stamp + timedelta(seconds=_ROOT_MATCH_SECONDS), UUID(int=(1 << 128) - 1)),
            limit=50,
        )
        return any(not candidate.thread_id for candidate in near)

    def _messages(self, location: _Location, *, limit: int, **bounds) -> list[AgentChatMessage]:
        """The location's messages with text, newest first, within ``bounds``."""
        return self.conversations.find_location_messages(
            location.agent.id,
            location.connection.id,
            location.channel_id,
            location.scope,
            limit=limit,
            thread=location.thread,
            **bounds,
        )

    def _range(self, location: _Location, data: SharedTranscriptCreate) -> list[AgentChatMessage]:
        """The messages from the share's first to its last, oldest first, read without
        the rest of the history. Without a first message the range reaches back as far
        as a share may hold; without a last it ends at the newest."""
        ends = {data.first_message_id, data.last_message_id} - {None}
        found = {message.id: message for message in self._messages(location, ids=list(ends), limit=2)} if ends else {}
        if set(found) != ends:
            raise _bad_request("That message is no longer in this thread. Reopen the preview and try again.")

        def position(message_id: UUID | None) -> MessagePosition | None:
            if message_id is None:
                return None
            message = found[message_id]
            return MessagePosition(message.occurred_at, message.id)

        rows = self._messages(
            location,
            since=position(data.first_message_id),
            until=position(data.last_message_id),
            # One more than a share holds tells a too-long range from one that fits; without
            # a first message the range simply stops at what a share holds.
            limit=MAX_SHARED_MESSAGES + 1 if data.first_message_id is not None else MAX_SHARED_MESSAGES,
        )
        if not rows and not ends:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_CONVERSATION_NOT_FOUND)
        if data.first_message_id is not None and len(rows) > MAX_SHARED_MESSAGES:
            raise _bad_request(
                f"A Shared Transcript holds at most {MAX_SHARED_MESSAGES} messages in a row. Choose a shorter range."
            )
        return list(reversed(rows))

    def _thread_sizes(self, location: _Location, messages: Sequence[AgentChatMessage]) -> dict[str, int]:
        """How many messages each thread among ``messages`` has in the whole channel, its
        root included wherever it is, so a thread split across preview pages is a thread on
        each of them, as it is in the share."""
        unthreaded = [message.occurred_at.timestamp() for message in messages if not message.thread_id]
        sizes = self.conversations.find_thread_sizes(
            location.agent.id,
            location.connection.id,
            location.channel_id,
            thread_ids=sorted({message.thread_id for message in messages if message.thread_id}),
            root_times=(min(unthreaded) - _ROOT_MATCH_SECONDS, max(unthreaded) + _ROOT_MATCH_SECONDS)
            if unthreaded
            else None,
        )
        # A lone reply may still have a root without a thread id, posted at the thread's
        # provider timestamp on another page.
        lone = [key for key, count in sizes.items() if count < 2 and _PROVIDER_TIMESTAMP.fullmatch(key)]
        if lone:
            window = timedelta(seconds=_ROOT_MATCH_SECONDS)
            stamps = {key: datetime.fromtimestamp(float(key), UTC) for key in lone}
            times = self.conversations.find_unthreaded_times(
                location.agent.id,
                location.connection.id,
                location.channel_id,
                location.scope,
                windows=[(stamp - window, stamp + window) for stamp in stamps.values()],
            )
            for key, stamp in stamps.items():
                if any(abs(at - stamp) <= window for at in times):
                    sizes[key] += 1
        return sizes

    def _threads(self, location: _Location, messages: Sequence[AgentChatMessage]) -> dict[UUID, str]:
        """Each of ``messages`` in a thread of two or more messages, mapped to the thread."""
        if location.thread is not None:
            # Every message of a thread share is in the one thread.
            whole = location.thread.key is not None
            return {message.id: str(location.thread.root_id) for message in messages} if whole else {}
        return match_roots(messages, self._thread_sizes(location, messages))

    def _mention_rewriter(self, location: _Location) -> Callable[[str], str]:
        """Rewrites mentions, with the Agent's own id inferred from the channel's latest
        messages, the same for every page and for the share."""
        sample = self._messages(replace(location, thread=None), limit=_MENTION_SAMPLE)
        return mention_rewriter(location.connection.platform_key, sample, location.agent.name)

    @staticmethod
    def _own_name(context: CurrentUserContext) -> str | None:
        return (context.user.full_name or "").strip() or None

    def _manages(self, context: CurrentUserContext, organization_id: UUID) -> bool:
        return (
            self.permission_policy.resolve(context, organization_id, PermissionKey.SHARED_TRANSCRIPT_MANAGE) is not None
        )

    def _restore_check(self, context: CurrentUserContext, manages: bool) -> Callable[[SharedTranscript], bool]:
        """Whether the caller may restore a share: an Owner or Admin, one of its Agent's
        Agent Owners, or its sharer, when they revoked it themselves and still hold the
        Permission they shared with (``agent.update`` for a Web Chat thread,
        ``agent.conversation.share`` otherwise).
        Answers are kept per Agent and Permission, for a page of rows."""
        held: dict[tuple[UUID, PermissionKey], bool] = {}

        def allows(agent_id: UUID, permission: PermissionKey) -> bool:
            if (agent_id, permission) not in held:
                held[agent_id, permission] = self.authorization.allows(context, agent_id, permission)
            return held[agent_id, permission]

        def check(transcript: SharedTranscript) -> bool:
            if manages or allows(transcript.agent_id, PermissionKey.AGENT_CONVERSATION_SHARE):
                return True
            sharing_permission = (
                PermissionKey.AGENT_UPDATE
                if transcript.source_kind == SharedTranscriptSourceKind.WEB_CHAT_THREAD
                else PermissionKey.AGENT_CONVERSATION_SHARE
            )
            own_revocation = transcript.revoked_at is None or transcript.revoked_by_user_id == context.user.id
            return (
                transcript.shared_by_user_id == context.user.id
                and own_revocation
                and allows(transcript.agent_id, sharing_permission)
            )

        return check

    def _changeable(self, context: CurrentUserContext, organization_id: UUID, transcript_id: UUID) -> SharedTranscript:
        """A Shared Transcript the caller may rename or revoke: their own, any of the
        Organization's for an Owner or Admin, or any of an Agent's for its Agent Owners.
        Anything else is not found."""
        transcript = self.repository.get_in_organization(transcript_id, organization_id)
        if transcript is None or not (
            transcript.shared_by_user_id == context.user.id
            or self._manages(context, organization_id)
            or self.authorization.allows(context, transcript.agent_id, PermissionKey.AGENT_CONVERSATION_SHARE)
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
