import enum
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

import sqlalchemy as sa
from pydantic import BaseModel as PydanticBaseModel
from pydantic import ConfigDict, Field
from sqlmodel import Column
from sqlmodel import Field as SqlField

from api.domains.web_chat.models import MAIN_THREAD_ID
from api.infrastructure.postgres.models import BaseModel

MAX_SHARED_MESSAGES = 500
MAX_TITLE_LENGTH = 200


class SharedTranscriptSourceKind(str, enum.Enum):
    WEB_CHAT_THREAD = "WEB_CHAT_THREAD"


class SharedTranscript(BaseModel, table=True):
    """An immutable snapshot of one Agent's Conversation Messages behind a Share Link.

    Only the SHA-256 of the Share Link token is stored, like Personal API Keys.
    The sharer is provenance, not ownership: no foreign key to the User or the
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


class SharedTranscriptMessage(BaseModel, table=True):
    """One copied message. ``sender_label`` is fixed at share time ("Participant 1", or
    the Web Chat sharer's own name when they chose to show it); the sender's id and
    name are never copied."""

    __tablename__: str = "shared_transcript_message"
    __table_args__ = (
        sa.UniqueConstraint("shared_transcript_id", "position", name="uq_shared_transcript_message_position"),
    )

    shared_transcript_id: UUID = SqlField(foreign_key="shared_transcript.id", nullable=False, ondelete="CASCADE")
    position: int = SqlField(nullable=False)
    from_agent: bool = SqlField(nullable=False)
    sender_label: str = SqlField(nullable=False, max_length=320)
    content: str = SqlField(sa_column=Column(sa.Text, nullable=False))


@dataclass(frozen=True)
class CopiedMessage:
    from_agent: bool
    sender_label: str
    content: str


class WebChatThreadSource(PydanticBaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: SharedTranscriptSourceKind = SharedTranscriptSourceKind.WEB_CHAT_THREAD
    thread_id: str = Field(default=MAIN_THREAD_ID, min_length=1, max_length=128)


class SharedTranscriptCreate(PydanticBaseModel):
    model_config = ConfigDict(extra="forbid")

    source: WebChatThreadSource
    title: str | None = Field(default=None, max_length=MAX_TITLE_LENGTH)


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
    # Shown once, like a Personal API Key: only its hash is stored.
    token: str
    path: str


class SharedTranscriptAvailability(PydanticBaseModel):
    available: bool


class PublicSharedTranscriptMessage(PydanticBaseModel):
    from_agent: bool
    sender_label: str
    content: str


class PublicSharedTranscript(PydanticBaseModel):
    """What anyone holding the Share Link reads. Never the Organization, channel,
    sender ids or the sharer."""

    title: str
    agent_name: str
    platform_key: str
    shared_at: datetime
    messages: list[PublicSharedTranscriptMessage]
    show_signup_cta: bool
