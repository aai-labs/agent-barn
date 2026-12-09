import enum
from datetime import datetime
from uuid import UUID

import sqlalchemy as sa
from pydantic import BaseModel as PydanticBaseModel
from pydantic import ConfigDict, Field, model_validator
from sqlmodel import Column
from sqlmodel import Field as SqlField

from api.domains.communications.models import ApprovalRequest, CommunicationDeliveryStatus
from api.domains.conversations.models import MessageDirection
from api.infrastructure.postgres.models import BaseModel

MAIN_THREAD_ID = "main"
MESSAGE_PAGE_LIMIT = 500
THREAD_PAGE_LIMIT = 100
ATTACHMENT_LIMIT = 10


class WebChatThread(BaseModel, table=True):
    """Metadata overlay for a web chat thread — a thread otherwise only exists
    implicitly as a thread_id value on agent_chat_message rows. Scoped by
    channel_id (the dashboard user) in addition to connection_id: multiple
    users of the same Agent's web Connection all use the literal thread_id
    "main" for their own default thread, so channel_id is required to avoid
    one user's rename/delete leaking onto another user's thread of the same
    name.
    """

    __tablename__: str = "web_chat_thread"
    __table_args__ = (
        sa.UniqueConstraint(
            "connection_id",
            "channel_id",
            "thread_id",
            name="uq_web_chat_thread_connection_channel_thread",
        ),
        sa.Index("ix_web_chat_thread_connection_channel", "connection_id", "channel_id"),
    )

    connection_id: UUID = SqlField(
        foreign_key="communication_connection.id",
        nullable=False,
        ondelete="CASCADE",
    )
    channel_id: str = SqlField(nullable=False, max_length=512)
    thread_id: str = SqlField(nullable=False, max_length=128)
    display_name: str | None = SqlField(default=None, nullable=True, max_length=255)
    deleted_at: datetime | None = SqlField(
        default=None,
        sa_column=Column(sa.DateTime(timezone=True), nullable=True),
    )
    title_wanted: bool = SqlField(
        default=False,
        sa_column=Column(sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    title_requested_at: datetime | None = SqlField(
        default=None,
        sa_column=Column(sa.DateTime(timezone=True), nullable=True),
    )
    generated_title: str | None = SqlField(default=None, nullable=True, max_length=255)


class WebChatAttachmentRead(PydanticBaseModel):
    id: UUID
    filename: str
    content_type: str
    size: int
    available: bool


class WebChatMessageRead(PydanticBaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    direction: MessageDirection
    content: str
    occurred_at: datetime
    delivery_status: CommunicationDeliveryStatus
    cancel_requested_at: datetime | None = None
    approval: ApprovalRequest | None = None
    error_message: str | None = None
    live_text: str | None = None
    live_status: str | None = None
    attachments: list[WebChatAttachmentRead] = Field(default_factory=list)


class WebChatTurnStatus(str, enum.Enum):
    PENDING = "pending"
    AWAITING_APPROVAL = "awaiting_approval"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class WebChatTurnRead(PydanticBaseModel):
    chat_id: str
    message: WebChatMessageRead
    replies: list[WebChatMessageRead]
    status: WebChatTurnStatus


class WebChatMessageCreate(PydanticBaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(default="", max_length=20_000)
    thread_id: str = Field(default=MAIN_THREAD_ID, min_length=1, max_length=128)
    approval_id: str | None = Field(default=None, min_length=1, max_length=512)
    attachment_ids: list[UUID] = Field(default_factory=list, max_length=ATTACHMENT_LIMIT)

    @model_validator(mode="after")
    def has_text_or_files_and_distinct_files(self) -> WebChatMessageCreate:
        if not self.text and not self.attachment_ids:
            raise ValueError("Write a message or attach a file")
        if len(set(self.attachment_ids)) != len(self.attachment_ids):
            raise ValueError("Attach each file once")
        if self.attachment_ids and self.approval_id is not None:
            raise ValueError("An approval answer cannot carry files")
        return self


class WebChatThreadRead(PydanticBaseModel):
    thread_id: str
    title: str
    last_message_id: UUID | None = None
    last_occurred_at: datetime | None
    last_content: str | None
    archived: bool = False


class WebChatThreadRename(PydanticBaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: str = Field(min_length=1, max_length=255)
