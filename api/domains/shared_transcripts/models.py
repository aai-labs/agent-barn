import enum
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

import sqlalchemy as sa
from pydantic import BaseModel as PydanticBaseModel
from pydantic import ConfigDict, Field
from sqlmodel import Column
from sqlmodel import Field as SqlField

from api.domains.conversations.models import ConversationsCursor
from api.domains.web_chat.models import MAIN_THREAD_ID
from api.infrastructure.postgres.models import BaseModel

MAX_SHARED_MESSAGES = 500
# Every reader's page carries the whole text, and their browser renders it, so a share's
# text is bounded too, not only its message count.
MAX_SHARED_TEXT_BYTES = 1_000_000
MAX_TITLE_LENGTH = 200
# A Conversations sharer's label for one person, such as "Customer".
MAX_PARTICIPANT_LABEL_LENGTH = 40
# How far back a Web Chat preview reaches: the latest messages of a thread. A range is chosen inside it.
MAX_PREVIEW_MESSAGES = 1000
# How many messages one page of a Conversations preview holds; earlier pages load on request.
PREVIEW_PAGE_SIZE = 100
# How many live links already shared from a place the share dialog offers to copy again.
MAX_EARLIER_SHARES = 20


class SharedTranscriptSourceKind(str, enum.Enum):
    WEB_CHAT_THREAD = "WEB_CHAT_THREAD"
    # From the Conversations tab: a channel's or direct message's top-level messages,
    # or one thread (its root and replies).
    CONVERSATION_CHANNEL = "CONVERSATION_CHANNEL"
    CONVERSATION_THREAD = "CONVERSATION_THREAD"


class SharedTranscript(BaseModel, table=True):
    """An immutable snapshot of one Agent's Conversation Messages behind a Share Link.

    The Share Link token is found by its SHA-256 and kept encrypted, so the lists can
    show the link again to those who may revoke it. The sharer is provenance, not ownership: no foreign key to the User or the
    Membership, so the record survives the sharer leaving the Organization.
    """

    __tablename__: str = "shared_transcript"
    __table_args__ = (
        sa.UniqueConstraint("token_hash", name="uq_shared_transcript_token_hash"),
        sa.Index("ix_shared_transcript_organization_created", "organization_id", "created_at"),
        sa.Index("ix_shared_transcript_agent", "agent_id"),
    )

    organization_id: UUID = SqlField(foreign_key="organization.id", nullable=False, ondelete="CASCADE")
    agent_id: UUID = SqlField(foreign_key="agent.id", nullable=False, ondelete="CASCADE")
    token_hash: str = SqlField(nullable=False, max_length=64)
    token_encrypted: str = SqlField(sa_column=Column(sa.Text, nullable=False))
    title: str = SqlField(nullable=False, max_length=MAX_TITLE_LENGTH)
    agent_name: str = SqlField(nullable=False, max_length=255)
    platform_key: str = SqlField(nullable=False, max_length=64)
    source_kind: SharedTranscriptSourceKind = SqlField(sa_column=Column(sa.String(32), nullable=False))
    source_connection_id: UUID | None = SqlField(default=None, nullable=True)
    source_channel_id: str = SqlField(nullable=False, max_length=512)
    source_thread_id: str | None = SqlField(default=None, nullable=True, max_length=512)
    message_count: int = SqlField(nullable=False)
    view_count: int = SqlField(default=0, sa_column=Column(sa.BigInteger, nullable=False, server_default="0"))
    shared_by_user_id: UUID = SqlField(nullable=False)
    shared_by_display: str = SqlField(nullable=False, max_length=320)
    revoked_at: datetime | None = SqlField(default=None, sa_column=Column(sa.DateTime(timezone=True), nullable=True))
    revoked_by_user_id: UUID | None = SqlField(default=None, nullable=True)
    # Set with ``revoked_at`` by a Platform Administrator's takedown, which the
    # Organization cannot restore.
    taken_down_at: datetime | None = SqlField(default=None, sa_column=Column(sa.DateTime(timezone=True), nullable=True))


class SharedTranscriptMessage(BaseModel, table=True):
    """One copied message. ``sender_label`` is fixed at share time ("User 1", or the Web
    Chat sharer's own name when they chose to show it); the sender's id and name are
    never copied. ``thread`` numbers the threads of a Conversations share from 1; a
    message outside a thread, or the only one of its thread in the share, has none."""

    __tablename__: str = "shared_transcript_message"
    __table_args__ = (
        sa.UniqueConstraint("shared_transcript_id", "position", name="uq_shared_transcript_message_position"),
    )

    shared_transcript_id: UUID = SqlField(foreign_key="shared_transcript.id", nullable=False, ondelete="CASCADE")
    position: int = SqlField(nullable=False)
    from_agent: bool = SqlField(nullable=False)
    sender_label: str = SqlField(nullable=False, max_length=320)
    content: str = SqlField(sa_column=Column(sa.Text, nullable=False))
    thread: int | None = SqlField(default=None, nullable=True)


@dataclass(frozen=True)
class CopiedMessage:
    from_agent: bool
    sender_label: str
    content: str
    thread: int | None = None


class WebChatThreadSource(PydanticBaseModel):
    """The requester's own Web Chat thread."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["WEB_CHAT_THREAD"] = "WEB_CHAT_THREAD"
    thread_id: str = Field(default=MAIN_THREAD_ID, min_length=1, max_length=128)


class ConversationSource(PydanticBaseModel):
    """A location in the Agent's Conversations: a channel or direct message, shared
    thread by thread, or with ``thread_root_id`` one thread in it."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["CONVERSATION"] = "CONVERSATION"
    connection_id: UUID
    channel_id: str = Field(min_length=1, max_length=512)
    thread_root_id: UUID | None = None


SharedTranscriptSource = Annotated[WebChatThreadSource | ConversationSource, Field(discriminator="kind")]


class SharedTranscriptCreate(PydanticBaseModel):
    """What to share. Without a range the whole thread is shared. The range counts at most
    ``MAX_SHARED_MESSAGES`` consecutive messages, and only messages inside it can be left out."""

    model_config = ConfigDict(extra="forbid")

    source: SharedTranscriptSource
    first_message_id: UUID | None = None
    last_message_id: UUID | None = None
    excluded_message_ids: list[UUID] = Field(default_factory=list, max_length=MAX_SHARED_MESSAGES)
    # The ids the sharer saw and kept, in preview order. When given, the share is refused
    # unless the range minus exclusions holds exactly these, so a message that arrived
    # after the preview (a late reply lands inside a channel's range) is never published.
    # The share dialog always sends it.
    included_message_ids: list[UUID] | None = Field(default=None, max_length=MAX_SHARED_MESSAGES)
    title: str | None = Field(default=None, max_length=MAX_TITLE_LENGTH)
    # Web Chat only: label the sharer's messages with their name instead of "User 1".
    show_own_name: bool = False
    # Conversations only: a label for each person instead of "User N", keyed by N as the
    # share numbers them (from 1, in order of appearance among the messages it holds).
    # A blank label keeps "User N".
    participant_labels: dict[int, Annotated[str, Field(max_length=MAX_PARTICIPANT_LABEL_LENGTH)]] = Field(
        default_factory=dict, max_length=MAX_SHARED_MESSAGES
    )


class SharedTranscriptUpdate(PydanticBaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=MAX_TITLE_LENGTH)


class SharedTranscriptPreviewMessage(PydanticBaseModel):
    id: UUID
    from_agent: bool
    # As the public page would show it, with the sharer anonymized.
    sender_label: str
    content: str
    occurred_at: datetime
    # Conversations only. The same for every message from one person on every page, and
    # not their platform id. A share numbers its own participants from 1 in order of
    # appearance among the messages it holds.
    participant: str | None = None
    # Conversations only, for the sharer to tell participants apart. Never copied.
    sender_name: str | None = None
    # Conversations only: the thread it is in, the same on every page, when that thread has
    # two or more messages. A share numbers a thread only while it holds two or more of them.
    thread_key: str | None = None
    # Conversations only: whether it starts its thread, so the dialog can show the thread's
    # other messages under it, the way the Conversations tab does.
    thread_root: bool = False


class SharedTranscriptPreview(PydanticBaseModel):
    """The messages a share can be chosen from, oldest first, already filtered and labelled."""

    messages: list[SharedTranscriptPreviewMessage]
    # True when the thread has older messages than the preview reaches.
    has_earlier: bool
    # Conversations only: where the next, earlier page starts. None on a Web Chat preview,
    # which comes whole, and on a Conversation's earliest page.
    next_cursor: ConversationsCursor | None = None
    max_messages: int = MAX_SHARED_MESSAGES
    # The sharer's own name, offered for "show my name". None when their profile has none.
    own_name: str | None
    # Live links already shared from this place, newest first, so the sharer can copy one
    # again instead of making another. A Web Chat thread's are the sharer's own; a channel's
    # include those of its threads.
    shares: list[SharedTranscriptListItem] = Field(default_factory=list)


class SharedTranscriptRead(PydanticBaseModel):
    id: UUID
    agent_id: UUID
    title: str
    platform_key: str
    message_count: int
    view_count: int
    created_at: datetime
    revoked_at: datetime | None


class SharedTranscriptCreated(PydanticBaseModel):
    shared_transcript: SharedTranscriptRead
    token: str
    path: str


class SharedTranscriptStatus(str, enum.Enum):
    LIVE = "LIVE"
    REVOKED = "REVOKED"
    # Revoked by a Platform Administrator; the Organization cannot restore it.
    TAKEN_DOWN = "TAKEN_DOWN"
    # Its Agent was deleted, so the Share Link reads as not found for good.
    AGENT_DELETED = "AGENT_DELETED"


class SharedTranscriptListItem(SharedTranscriptRead):
    """One row of a list: the Organization's (everyone's for Owners and Admins, a Member's
    own otherwise) or one Agent's (for its Agent Owners). Everyone who sees a row may
    revoke it, so each carries its Share Link's path."""

    agent_name: str
    path: str
    # Revoked, and the caller may undo it: a sharer only their own revocation.
    can_restore: bool
    # The caller revoked it, so a sharer who can't restore it has lost access to the Agent.
    revoked_by_me: bool
    status: SharedTranscriptStatus
    shared_by_display: str
    shared_by_me: bool


class SharedTranscriptListTab(str, enum.Enum):
    """The Shared chats page's tabs: links that open, and every other (revoked, taken
    down, or its Agent deleted)."""

    LIVE = "LIVE"
    REVOKED = "REVOKED"


class SharedTranscriptPage(PydanticBaseModel):
    """One page of a list, with how many links each tab holds under the same search."""

    page: int
    page_size: int
    total: int
    items: list[SharedTranscriptListItem]
    live_count: int
    revoked_count: int


class PublicSharedTranscriptMessage(PydanticBaseModel):
    from_agent: bool
    sender_label: str
    content: str
    # The thread it belongs to, numbered from 1; None outside a thread.
    thread: int | None = None


class PublicSharedTranscript(PydanticBaseModel):
    """What anyone holding the Share Link reads. Never the Organization, channel,
    sender ids or the sharer."""

    title: str
    agent_name: str
    platform_key: str
    shared_at: datetime
    messages: list[PublicSharedTranscriptMessage]
    show_signup_cta: bool


class SharedTranscriptTakedown(PydanticBaseModel):
    """A Share Link as a Platform Administrator pastes it: its URL, its path or the bare token."""

    model_config = ConfigDict(extra="forbid")

    link: str = Field(min_length=1, max_length=2048)


class SharedTranscriptTakenDown(PydanticBaseModel):
    """Only enough to confirm which Share Link was taken down; nothing to browse."""

    title: str
    agent_name: str
    organization_name: str
    already_revoked: bool


SharedTranscriptPreview.model_rebuild()
