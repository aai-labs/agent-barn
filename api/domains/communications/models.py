from __future__ import annotations

import enum
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

import sqlalchemy as sa
from pydantic import BaseModel as PydanticBaseModel
from pydantic import ConfigDict, Field, model_validator
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Column, SQLModel
from sqlmodel import Field as SqlField

from api.domains.usage.models import SuspensionReason
from api.infrastructure.postgres.models import BaseModel


class ConnectionObservedStatus(str, enum.Enum):
    PENDING = "PENDING"
    CONNECTING = "CONNECTING"
    CONNECTED = "CONNECTED"
    DEGRADED = "DEGRADED"
    ERROR = "ERROR"


class CommunicationPlatform(str, enum.Enum):
    """Stable keys for the communication plugins shipped with Agent Barn."""

    SLACK = "slack"
    TEAMS = "teams"
    TELEGRAM = "telegram"
    AGENTBARN_TELEGRAM = "agentbarn_telegram"
    DISCORD = "discord"
    WEB = "web"
    EMAIL = "email"
    WHATSAPP = "whatsapp"


class PlatformCapability(str, enum.Enum):
    DIRECTORY_DISCOVERY = "directory_discovery"
    APPLICATION_PROVISIONING = "application_provisioning"
    INSTALL_LINK = "install_link"
    WEBHOOK_INGRESS = "webhook_ingress"
    MANAGED_ADDRESS = "managed_address"
    ATTACHMENTS = "attachments"
    THREADS = "threads"
    MENTIONS = "mentions"
    INTERACTIVE_COMPONENTS = "interactive_components"
    # People link their own chat account to the Agent from the dashboard.
    ACCOUNT_LINKING = "account_linking"


class CredentialUniquenessScope(str, enum.Enum):
    NONE = "none"
    AGENT = "agent"
    ORGANIZATION = "organization"
    GLOBAL = "global"


class CommunicationDirection(str, enum.Enum):
    INBOUND = "INBOUND"
    OUTBOUND = "OUTBOUND"


class CommunicationDeliveryStatus(str, enum.Enum):
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    SUCCEEDED = "SUCCEEDED"
    DEAD_LETTERED = "DEAD_LETTERED"
    CANCELLED = "CANCELLED"
    UNAVAILABLE = "UNAVAILABLE"


class CommunicationPolicyDisposition(str, enum.Enum):
    """The explicit result of provider payload admission.

    A provider event can be observed without becoming a durable Communication
    Delivery. Keeping that decision typed lets diagnostics explain why an event
    stopped at the policy boundary instead of treating every empty envelope as
    an indistinguishable success.
    """

    ACCEPTED = "accepted"
    BOT_IGNORED = "bot_ignored"
    EVENT_IGNORED = "event_ignored"
    MENTION_REQUIRED = "mention_required"
    USER_DENIED = "user_denied"
    CHANNEL_DENIED = "channel_denied"
    MALFORMED_PAYLOAD = "malformed_payload"


class CommunicationErrorCategory(str, enum.Enum):
    AUTHENTICATION = "authentication"
    AUTHORIZATION = "authorization"
    CONFIGURATION = "configuration"
    NETWORK = "network"
    PROVIDER_REJECTED = "provider_rejected"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    RATE_LIMITED = "rate_limited"
    TIMEOUT = "timeout"
    UNKNOWN = "unknown"


class CommunicationErrorDetails(PydanticBaseModel):
    """Structured, content-free diagnostics safe to show to an Agent user."""

    model_config = ConfigDict(extra="forbid")

    category: CommunicationErrorCategory
    operation: str = Field(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_.-]*$")
    http_status: int | None = Field(default=None, ge=100, le=599)
    provider_code: str | None = Field(
        default=None,
        max_length=100,
        pattern=r"^[A-Za-z0-9_.:-]{1,100}$",
    )
    retryable: bool
    retry_after_seconds: int | None = Field(default=None, ge=0, le=86_400)
    request_id: str | None = Field(
        default=None,
        max_length=128,
        pattern=r"^[A-Za-z0-9_.:-]{1,128}$",
    )


class CommunicationJournalStage(str, enum.Enum):
    PROVIDER_OBSERVED = "provider_observed"
    POLICY_ADMITTED = "policy_admitted"
    POLICY_REJECTED = "policy_rejected"
    QUEUED = "queued"
    AGENT_CLAIMED = "agent_claimed"
    # A runtime asked someone to approve a command, and got an answer.
    APPROVAL_REQUESTED = "approval_requested"
    APPROVAL_ANSWERED = "approval_answered"
    MODEL_COMPLETED = "model_completed"
    REPLY_QUEUED = "reply_queued"
    INITIATED_QUEUED = "initiated_queued"
    PROVIDER_DELIVERY_ATTEMPTED = "provider_delivery_attempted"
    PROVIDER_DELIVERED = "provider_delivered"
    CONNECTION_CONNECTING = "connection_connecting"
    CONNECTION_CONNECTED = "connection_connected"
    CONNECTION_DEGRADED = "connection_degraded"
    CONNECTION_ERROR = "connection_error"
    RECONNECT_REQUESTED = "reconnect_requested"
    RETRY_REQUESTED = "retry_requested"
    DEAD_LETTERED = "dead_lettered"
    RECOVERED = "recovered"


class CommunicationConnection(BaseModel, table=True):
    __tablename__: str = "communication_connection"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["agent_id", "organization_id"],
            ["agent.id", "agent.organization_id"],
            name="fk_communication_connection_agent_organization",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("schema_version > 0", name="ck_communication_connection_schema_version"),
        sa.CheckConstraint("revision > 0", name="ck_communication_connection_revision"),
        sa.UniqueConstraint("id", "organization_id", name="uq_communication_connection_id_organization"),
        sa.Index("ix_communication_connection_agent", "agent_id"),
        sa.Index("ix_communication_connection_organization", "organization_id"),
        sa.Index("ix_communication_connection_platform", "platform_key"),
        sa.Index(
            "uq_communication_connection_default_target",
            "agent_id",
            unique=True,
            postgresql_where=sa.text("retired_at IS NULL AND settings->>'default_delivery_target' IS NOT NULL"),
        ),
        sa.Index(
            "uq_communication_connection_active_platform",
            "agent_id",
            "platform_key",
            unique=True,
            postgresql_where=sa.text("retired_at IS NULL"),
        ),
        # An Agent runs a single Telegram adapter, so it uses either its own bot or
        # Agent Barn's shared one, never both.
        sa.Index(
            "uq_communication_connection_active_telegram",
            "agent_id",
            unique=True,
            postgresql_where=sa.text("retired_at IS NULL AND platform_key IN ('telegram', 'agentbarn_telegram')"),
        ),
        sa.Index(
            "uq_communication_connection_active_name",
            "agent_id",
            sa.func.lower(sa.column("display_name")),
            unique=True,
            postgresql_where=sa.text("retired_at IS NULL"),
        ),
        sa.UniqueConstraint(
            "platform_key",
            "credential_scope_key",
            "credential_fingerprint",
            name="uq_communication_connection_credential",
        ),
    )

    organization_id: UUID = SqlField(nullable=False)
    agent_id: UUID = SqlField(nullable=False)
    platform_key: str = SqlField(nullable=False, max_length=64)
    display_name: str = SqlField(nullable=False, max_length=255)
    enabled: bool = SqlField(
        default=True,
        sa_column=Column(sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    schema_version: int = SqlField(
        default=1,
        sa_column=Column(sa.Integer(), nullable=False, server_default="1"),
    )
    settings: dict[str, Any] = SqlField(
        default_factory=dict,
        sa_column=Column(sa.JSON(), nullable=False, server_default="{}"),
    )
    credentials_encrypted: str = SqlField(nullable=False, sa_type=sa.Text)
    external_identity: str | None = SqlField(default=None, nullable=True, max_length=512)
    # The provider workspace the credentials belong to (a Slack team id), learned from the
    # provider when first needed and cleared whenever the credentials change.
    external_workspace_id: str | None = SqlField(default=None, nullable=True, max_length=64)
    credential_fingerprint: str | None = SqlField(default=None, nullable=True, max_length=128)
    credential_scope_key: str | None = SqlField(default=None, nullable=True, max_length=128)
    observed_status: ConnectionObservedStatus | None = SqlField(
        default=None,
        sa_column=Column(sa.Enum(ConnectionObservedStatus), nullable=True),
    )
    last_health_at: datetime | None = SqlField(
        default=None,
        nullable=True,
        sa_type=sa.DateTime(timezone=True),  # type: ignore
    )
    last_error_code: str | None = SqlField(default=None, nullable=True, max_length=100)
    last_error_message: str | None = SqlField(default=None, nullable=True, max_length=500)
    last_error_details: dict[str, Any] | None = SqlField(
        default=None,
        sa_column=Column(JSONB, nullable=True),
    )
    revision: int = SqlField(
        default=1,
        sa_column=Column(sa.Integer(), nullable=False, server_default="1"),
    )
    retired_at: datetime | None = SqlField(
        default=None,
        nullable=True,
        sa_type=sa.DateTime(timezone=True),  # type: ignore
    )
    # Disabled without being deleted; enabling it again resumes it.
    suspended_at: datetime | None = SqlField(
        default=None,
        nullable=True,
        sa_type=sa.DateTime(timezone=True),  # type: ignore
    )
    suspension_reason: SuspensionReason | None = SqlField(
        default=None,
        sa_column=Column(
            sa.Enum(
                SuspensionReason,
                native_enum=False,
                create_constraint=False,
                length=16,
                values_callable=lambda members: [member.value for member in members],
            ),
            nullable=True,
        ),
    )

    def suspend(self, reason: SuspensionReason, now: datetime) -> None:
        self.enabled = False
        self.observed_status = None
        self.suspended_at = now
        self.suspension_reason = reason

    def resume(self) -> None:
        """Enabling it again is the caller's; this only clears the suspension."""
        self.suspended_at = None
        self.suspension_reason = None


class AgentEmailAddress(BaseModel, table=True):
    __tablename__: str = "agent_email_address"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["connection_id", "organization_id"],
            ["communication_connection.id", "communication_connection.organization_id"],
            name="fk_agent_email_address_connection_organization",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("connection_id", name="uq_agent_email_address_connection"),
        sa.Index(
            "uq_agent_email_address_local_part",
            sa.func.lower(sa.column("local_part")),
            unique=True,
        ),
        sa.Index("ix_agent_email_address_agent", "agent_id"),
    )

    organization_id: UUID = SqlField(nullable=False)
    agent_id: UUID = SqlField(foreign_key="agent.id", nullable=False, ondelete="CASCADE")
    connection_id: UUID = SqlField(nullable=False)
    local_part: str = SqlField(nullable=False, max_length=128)
    address: str = SqlField(nullable=False, max_length=254)
    released_at: datetime | None = SqlField(
        default=None,
        nullable=True,
        sa_type=sa.DateTime(timezone=True),  # type: ignore
    )


class AgentBarnTelegramLink(BaseModel, table=True):
    """A Telegram user whose private chat with Agent Barn's shared bot reaches one Agent.

    The link records the Membership that issued it, so removing that Member
    removes their links. A Telegram user holds at most one active link at a time;
    linking another Agent ends the previous one.
    """

    __tablename__: str = "agentbarn_telegram_link"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["connection_id", "organization_id"],
            ["communication_connection.id", "communication_connection.organization_id"],
            name="fk_agentbarn_telegram_link_connection_organization",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["linked_by_membership_id", "organization_id"],
            ["user_organization.id", "user_organization.organization_id"],
            name="fk_agentbarn_telegram_link_membership_organization",
            ondelete="CASCADE",
        ),
        sa.Index(
            "uq_agentbarn_telegram_link_active_user",
            "telegram_user_id",
            unique=True,
            postgresql_where=sa.text("unlinked_at IS NULL"),
        ),
        sa.Index("ix_agentbarn_telegram_link_connection", "connection_id"),
        sa.Index("ix_agentbarn_telegram_link_agent", "agent_id"),
    )

    organization_id: UUID = SqlField(nullable=False)
    agent_id: UUID = SqlField(foreign_key="agent.id", nullable=False, ondelete="CASCADE")
    connection_id: UUID = SqlField(nullable=False)
    linked_by_membership_id: UUID = SqlField(nullable=False)
    telegram_user_id: int = SqlField(sa_column=Column(sa.BigInteger(), nullable=False))
    telegram_username: str | None = SqlField(default=None, nullable=True, max_length=64)
    unlinked_at: datetime | None = SqlField(
        default=None,
        nullable=True,
        sa_type=sa.DateTime(timezone=True),  # type: ignore
    )
    first_message_at: datetime | None = SqlField(
        default=None,
        nullable=True,
        sa_type=sa.DateTime(timezone=True),  # type: ignore
    )


class AgentBarnTelegramLinkToken(BaseModel, table=True):
    """A one-time, short-lived token a Member opens in Telegram to link their account.

    Only the token's SHA-256 hash is stored; the raw token lives in the deep link.
    """

    __tablename__: str = "agentbarn_telegram_link_token"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["connection_id", "organization_id"],
            ["communication_connection.id", "communication_connection.organization_id"],
            name="fk_agentbarn_telegram_link_token_connection_organization",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["requested_by_membership_id", "organization_id"],
            ["user_organization.id", "user_organization.organization_id"],
            name="fk_agentbarn_telegram_link_token_membership_organization",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("token_hash", name="uq_agentbarn_telegram_link_token_hash"),
        sa.Index("ix_agentbarn_telegram_link_token_connection", "connection_id"),
    )

    organization_id: UUID = SqlField(nullable=False)
    agent_id: UUID = SqlField(foreign_key="agent.id", nullable=False, ondelete="CASCADE")
    connection_id: UUID = SqlField(nullable=False)
    requested_by_membership_id: UUID = SqlField(nullable=False)
    token_hash: str = SqlField(nullable=False, max_length=64)
    expires_at: datetime = SqlField(
        nullable=False,
        sa_type=sa.DateTime(timezone=True),  # type: ignore
    )
    consumed_at: datetime | None = SqlField(
        default=None,
        nullable=True,
        sa_type=sa.DateTime(timezone=True),  # type: ignore
    )
    link_id: UUID | None = SqlField(
        default=None,
        nullable=True,
        foreign_key="agentbarn_telegram_link.id",
        ondelete="SET NULL",
    )


class AgentBarnTelegramConnectionSecret(BaseModel, table=True):
    """The random root secret of one Agent Barn Telegram Connection, stored encrypted.

    The Agent's stand-in Bot API token and its webhook secret are both derived
    from it, so each Connection's Agent authenticates only as that Connection.
    Generated by Agent Barn when the Agent first starts with the Connection;
    nobody supplies or sees it.
    """

    __tablename__: str = "agentbarn_telegram_connection_secret"
    __table_args__ = (sa.UniqueConstraint("connection_id", name="uq_agentbarn_telegram_connection_secret_connection"),)

    connection_id: UUID = SqlField(foreign_key="communication_connection.id", nullable=False, ondelete="CASCADE")
    secret_encrypted: str = SqlField(nullable=False, sa_type=sa.Text)


class AgentBarnTelegramIngressLease(SQLModel, table=True):
    """Which Communications replica polls Agent Barn's shared bot.

    Telegram allows one getUpdates consumer per bot, so a single row with a
    fixed key is leased the way per-Connection ingress is.
    """

    __tablename__: str = "agentbarn_telegram_ingress_lease"

    key: str = SqlField(primary_key=True, max_length=32)
    owner: str = SqlField(nullable=False, max_length=64)
    expires_at: datetime = SqlField(
        nullable=False,
        sa_type=sa.DateTime(timezone=True),  # type: ignore
    )


class AgentBarnTelegramUpdateStatus(str, enum.Enum):
    # Stored before Telegram is told it was received; not yet processed.
    RECEIVED = "RECEIVED"
    # Waiting for its Agent's runtime to accept it.
    QUEUED = "QUEUED"
    # Handled by the bot itself (linking, sign-up prompt) or ignored.
    HANDLED = "HANDLED"
    FORWARDED = "FORWARDED"
    # Undeliverable within the hold window.
    DROPPED = "DROPPED"


class AgentBarnTelegramUpdate(BaseModel, table=True):
    """One update received by Agent Barn's shared bot.

    Stored before Telegram's offset moves past it, so nothing is lost across a
    restart; `update_id` makes a re-delivered update a no-op. The payload holds
    message content only until the update is settled.
    """

    __tablename__: str = "agentbarn_telegram_update"
    __table_args__ = (
        sa.UniqueConstraint("update_id", name="uq_agentbarn_telegram_update_update_id"),
        sa.Index("ix_agentbarn_telegram_update_status", "status", "update_id"),
        sa.Index("ix_agentbarn_telegram_update_agent", "agent_id"),
        sa.Index("ix_agentbarn_telegram_update_user_queue", "telegram_user_id", "update_id"),
    )

    update_id: int = SqlField(sa_column=Column(sa.BigInteger(), nullable=False))
    status: AgentBarnTelegramUpdateStatus = SqlField(
        default=AgentBarnTelegramUpdateStatus.RECEIVED,
        sa_column=Column(sa.Enum(AgentBarnTelegramUpdateStatus), nullable=False),
    )
    # none_as_null: clearing the content must leave SQL NULL, not a JSON null value.
    payload: dict[str, Any] | None = SqlField(default=None, sa_column=Column(JSONB(none_as_null=True), nullable=True))
    # The sender, recorded when the update is stored, so one sender's updates
    # can be held back without holding back anyone else's.
    telegram_user_id: int | None = SqlField(default=None, sa_column=Column(sa.BigInteger(), nullable=True))
    agent_id: UUID | None = SqlField(default=None, nullable=True, foreign_key="agent.id", ondelete="CASCADE")
    connection_id: UUID | None = SqlField(
        default=None,
        nullable=True,
        foreign_key="communication_connection.id",
        ondelete="CASCADE",
    )
    # Processing attempts while RECEIVED, then forwarding attempts while QUEUED.
    attempt_count: int = SqlField(default=0, sa_column=Column(sa.Integer(), nullable=False, server_default="0"))
    # Forwarding attempts the Agent's webhook answered with a refusal, counted
    # apart from a pod that is unreachable, so a message the Agent will never
    # accept is dropped soon instead of holding back the sender for a day.
    rejected_count: int = SqlField(default=0, sa_column=Column(sa.Integer(), nullable=False, server_default="0"))
    next_attempt_at: datetime | None = SqlField(
        default=None,
        nullable=True,
        sa_type=sa.DateTime(timezone=True),  # type: ignore
    )
    # When the user was told their Agent is waking up or offline, so they are told once.
    notice_sent_at: datetime | None = SqlField(
        default=None,
        nullable=True,
        sa_type=sa.DateTime(timezone=True),  # type: ignore
    )


class AgentBarnTelegramMessage(BaseModel, table=True):
    """Which Connection a message in a shared-bot chat belongs to.

    A Telegram user keeps one chat with the shared bot when they switch Agents,
    so being linked to the chat does not make its earlier messages the Agent's.
    A message belongs to the Connection the user's message was queued for, or
    whose Agent sent it; only that Connection may refer to it.
    """

    __tablename__: str = "agentbarn_telegram_message"
    __table_args__ = (
        sa.UniqueConstraint("chat_id", "message_id", name="uq_agentbarn_telegram_message_chat_message"),
        sa.Index("ix_agentbarn_telegram_message_connection", "connection_id"),
    )

    chat_id: int = SqlField(sa_column=Column(sa.BigInteger(), nullable=False))
    message_id: int = SqlField(sa_column=Column(sa.BigInteger(), nullable=False))
    connection_id: UUID = SqlField(foreign_key="communication_connection.id", nullable=False, ondelete="CASCADE")


class AgentBarnTelegramFile(BaseModel, table=True):
    """A file id a Connection was shown or sent, so it may download or send that file.

    File ids work for every chat of the bot that issued them, so with a shared bot
    one Agent could otherwise fetch or re-send a file from another Organization's
    conversation. A file a user sends to two Agents belongs to both.
    """

    __tablename__: str = "agentbarn_telegram_file"
    __table_args__ = (
        sa.UniqueConstraint("connection_id", "file_id", name="uq_agentbarn_telegram_file_connection_file"),
    )

    connection_id: UUID = SqlField(foreign_key="communication_connection.id", nullable=False, ondelete="CASCADE")
    file_id: str = SqlField(nullable=False, sa_type=sa.Text)


class CommunicationDelivery(BaseModel, table=True):
    __tablename__: str = "communication_delivery"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["connection_id", "organization_id"],
            ["communication_connection.id", "communication_connection.organization_id"],
            name="fk_communication_delivery_connection_organization",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "connection_id",
            "direction",
            "idempotency_key",
            name="uq_communication_delivery_idempotency",
        ),
        sa.CheckConstraint("attempt_count >= 0", name="ck_communication_delivery_attempt_count"),
        sa.UniqueConstraint("agent_id", "submission_key", name="uq_communication_delivery_submission"),
        sa.Index("ix_communication_delivery_connection_status", "connection_id", "status"),
        sa.Index("ix_communication_delivery_status_available", "status", "available_at"),
        sa.Index("ix_communication_delivery_ordering", "ordering_key", "created_at"),
        sa.Index("ix_communication_delivery_agent", "agent_id"),
        sa.Index("ix_communication_delivery_agent_direction_completed", "agent_id", "direction", "completed_at"),
    )

    organization_id: UUID = SqlField(nullable=False)
    agent_id: UUID = SqlField(foreign_key="agent.id", nullable=False, ondelete="CASCADE")
    connection_id: UUID = SqlField(nullable=False)
    message_id: UUID = SqlField(
        foreign_key="agent_chat_message.id",
        nullable=False,
        ondelete="RESTRICT",
    )
    direction: CommunicationDirection = SqlField(sa_column=Column(sa.String(16), nullable=False))
    status: CommunicationDeliveryStatus = SqlField(
        default=CommunicationDeliveryStatus.PENDING,
        sa_column=Column(sa.String(32), nullable=False, server_default="PENDING"),
    )
    idempotency_key: str = SqlField(nullable=False, max_length=512)
    submission_key: str | None = SqlField(default=None, nullable=True, max_length=64)
    request_digest: str | None = SqlField(default=None, nullable=True, max_length=64)
    ordering_key: str = SqlField(nullable=False, max_length=1024)
    attempt_count: int = SqlField(
        default=0,
        sa_column=Column(sa.Integer(), nullable=False, server_default="0"),
    )
    available_at: datetime = SqlField(nullable=False, sa_type=sa.DateTime(timezone=True))  # type: ignore
    claimed_at: datetime | None = SqlField(default=None, nullable=True, sa_type=sa.DateTime(timezone=True))  # type: ignore
    lease_expires_at: datetime | None = SqlField(
        default=None,
        nullable=True,
        sa_type=sa.DateTime(timezone=True),  # type: ignore
    )
    completed_at: datetime | None = SqlField(default=None, nullable=True, sa_type=sa.DateTime(timezone=True))  # type: ignore
    provider_message_id: str | None = SqlField(default=None, nullable=True, max_length=512)
    last_error_code: str | None = SqlField(default=None, nullable=True, max_length=100)
    last_error_message: str | None = SqlField(default=None, nullable=True, max_length=500)
    cancel_requested_at: datetime | None = SqlField(default=None, nullable=True, sa_type=sa.DateTime(timezone=True))  # type: ignore
    # A claimed delivery whose run is parked waiting on a human answer. The
    # answer can only arrive as another message on this same thread, so such a
    # delivery must not block its own ordering key or the reply deadlocks
    # behind the run that is waiting for it.
    awaiting_input: bool = SqlField(
        default=False,
        sa_column=Column(sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    envelope: dict[str, Any] = SqlField(sa_column=Column(JSONB, nullable=False))
    live_text: str | None = SqlField(default=None, sa_column=Column(sa.Text(), nullable=True))
    live_status: str | None = SqlField(default=None, sa_column=Column(sa.Text(), nullable=True))


class CommunicationJournalEntry(BaseModel, table=True):
    """Append-only, content-free operational history for one Connection.

    This table intentionally stores only lifecycle facts and safe summaries.
    Provider payloads, message text, credentials, and sender identity do not
    belong in diagnostics history.
    """

    __tablename__: str = "communication_operation_journal"
    __table_args__ = (
        sa.CheckConstraint("attempt_number >= 0", name="ck_communication_journal_attempt_number"),
        sa.Index(
            "ix_communication_journal_connection_occurred",
            "connection_id",
            "occurred_at",
        ),
        sa.Index(
            "ix_communication_journal_delivery_occurred",
            "delivery_id",
            "occurred_at",
        ),
        sa.Index(
            "ix_communication_journal_agent_occurred",
            "agent_id",
            "occurred_at",
        ),
        sa.Index(
            "ix_communication_journal_occurred",
            "occurred_at",
        ),
    )

    organization_id: UUID = SqlField(nullable=False)
    agent_id: UUID = SqlField(nullable=False)
    connection_id: UUID = SqlField(nullable=False)
    delivery_id: UUID | None = SqlField(default=None, nullable=True)
    occurred_at: datetime = SqlField(
        sa_type=sa.DateTime(timezone=True),  # type: ignore
        nullable=False,
    )
    stage: CommunicationJournalStage = SqlField(
        sa_column=Column(sa.String(64), nullable=False),
    )
    disposition: CommunicationPolicyDisposition | None = SqlField(
        default=None,
        sa_column=Column(sa.String(32), nullable=True),
    )
    attempt_number: int = SqlField(
        default=0,
        sa_column=Column(sa.Integer(), nullable=False, server_default="0"),
    )
    duration_ms: float | None = SqlField(default=None, nullable=True)
    error_code: str | None = SqlField(default=None, nullable=True, max_length=100)
    error_summary: str | None = SqlField(default=None, nullable=True, max_length=500)
    error_details: dict[str, Any] | None = SqlField(
        default=None,
        sa_column=Column(JSONB, nullable=True),
    )


class CommunicationAttachment(PydanticBaseModel):
    id: str = Field(min_length=1, max_length=512)
    media_type: str = Field(min_length=1, max_length=255)
    filename: str | None = Field(default=None, max_length=255)
    size_bytes: int | None = Field(default=None, ge=0)


class ConversationLocation(PydanticBaseModel):
    id: str = Field(min_length=1, max_length=512)
    type: str = Field(pattern="^(CHANNEL|DM)$")
    display_name: str | None = Field(default=None, max_length=255)
    thread_id: str | None = Field(default=None, max_length=512)


class CommunicationSender(PydanticBaseModel):
    id: str | None = Field(default=None, max_length=512)
    display_name: str | None = Field(default=None, max_length=255)


class NormalizedCommunicationEnvelope(PydanticBaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: int = Field(default=1, ge=1)
    provider_message_id: str = Field(min_length=1, max_length=512)
    occurred_at: datetime
    location: ConversationLocation
    sender: CommunicationSender = Field(default_factory=CommunicationSender)
    text: str = ""
    mentions: list[str] = Field(default_factory=list)
    attachments: list[CommunicationAttachment] = Field(default_factory=list)
    reply_to_provider_message_id: str | None = Field(default=None, max_length=512)
    provider_metadata: dict[str, str | int | float | bool | None] = Field(default_factory=dict)


class AcceptedCommunicationRead(PydanticBaseModel):
    message_id: UUID
    delivery_id: UUID
    status: CommunicationDeliveryStatus
    duplicate: bool = False


class CommunicationJournalEntryRead(PydanticBaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    connection_id: UUID
    delivery_id: UUID | None
    occurred_at: datetime
    stage: CommunicationJournalStage
    disposition: CommunicationPolicyDisposition | None
    attempt_number: int
    duration_ms: float | None
    error_code: str | None
    error_summary: str | None
    error_details: CommunicationErrorDetails | None = None
    direction: CommunicationDirection | None = None
    delivery_status: CommunicationDeliveryStatus | None = None
    queue_wait_ms: float | None = None
    processing_ms: float | None = None
    next_retry_at: datetime | None = None


class CommunicationPipelineCounts(PydanticBaseModel):
    provider_observed: int = 0
    policy_admitted: int = 0
    queued: int = 0
    agent_claimed: int = 0
    model_completed: int = 0
    reply_queued: int = 0
    initiated_queued: int = 0
    provider_delivered: int = 0
    dead_lettered: int = 0


class CommunicationDeliveryCounts(PydanticBaseModel):
    total: int = 0
    pending: int = 0
    processing: int = 0
    succeeded: int = 0
    dead_lettered: int = 0
    cancelled: int = 0
    unavailable: int = 0


class CommunicationLatencyRead(PydanticBaseModel):
    sample_count: int = 0
    average_ms: float | None = None
    p50_ms: float | None = None
    latest_ms: float | None = None


class CommunicationFailureRead(PydanticBaseModel):
    occurred_at: datetime
    stage: CommunicationJournalStage
    delivery_id: UUID | None
    error_code: str | None
    error_summary: str | None
    error_details: CommunicationErrorDetails | None = None


class CommunicationTransitionRead(PydanticBaseModel):
    occurred_at: datetime
    stage: CommunicationJournalStage
    delivery_id: UUID | None
    disposition: CommunicationPolicyDisposition | None
    attempt_number: int
    duration_ms: float | None


class CommunicationConnectionStateRead(PydanticBaseModel):
    """One contiguous provider state interval inside a diagnostics window."""

    status: ConnectionObservedStatus
    started_at: datetime
    ended_at: datetime | None
    next_status: ConnectionObservedStatus | None
    duration_ms: float
    reconnect_count: int = 0
    error_code: str | None = None
    error_summary: str | None = None


class CommunicationConnectionIncidentOutcome(str, enum.Enum):
    RECONNECTED = "RECONNECTED"
    FAILED = "FAILED"
    IN_PROGRESS = "IN_PROGRESS"


class CommunicationConnectionIncidentRead(PydanticBaseModel):
    """One connection attempt projected from contiguous provider states."""

    started_at: datetime
    outcome: CommunicationConnectionIncidentOutcome
    connect_time_ms: float | None
    outage_ms: float | None
    cause_code: str | None = None
    cause_summary: str | None = None
    reconnect_count: int = 0


class CommunicationDiagnosticsRead(PydanticBaseModel):
    connection: CommunicationConnectionRead
    provider_connectivity: ConnectionObservedStatus | None
    end_to_end_health: str
    pipeline: CommunicationPipelineCounts
    delivery_counts: CommunicationDeliveryCounts
    queue_depth: int
    oldest_queued_age_seconds: float | None
    oldest_pending_delivery_age_seconds: float | None
    latency: CommunicationLatencyRead
    last_successful_connection_at: datetime | None
    current_error_age_seconds: float | None
    consecutive_failure_count: int
    delivery_success_rate: float | None
    recent_failures: list[CommunicationFailureRead]
    latest_transitions: list[CommunicationTransitionRead]
    connection_history: list[CommunicationConnectionStateRead]
    connection_incidents: list[CommunicationConnectionIncidentRead]
    reconnect_count: int
    median_connect_time_ms: float | None
    longest_outage_ms: float | None
    window_start: datetime
    window_end: datetime


class CommunicationRetryRead(PydanticBaseModel):
    delivery_id: UUID
    status: CommunicationDeliveryStatus
    attempt_count: int
    requested_at: datetime


class RuntimeDeliveryRead(PydanticBaseModel):
    delivery_id: UUID
    message_id: UUID
    connection_id: UUID
    attempt_count: int
    envelope: NormalizedCommunicationEnvelope
    progress_updates: bool = True
    live_updates: bool = False
    # What the person wrote, as an answer to an approval: `envelope.text` can carry framing for the model.
    answer: str = ""


class RuntimeLiveUpdate(PydanticBaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str | None = Field(default=None, min_length=1, max_length=100_000)
    status: str | None = Field(default=None, min_length=1, max_length=500)


class RuntimeLeaseRenewal(PydanticBaseModel):
    cancel_requested: bool


class RuntimeDeliveryResult(PydanticBaseModel):
    succeeded: bool
    error_code: str | None = Field(default=None, max_length=100)
    error_message: str | None = Field(default=None, max_length=500)


class ApprovalRequest(PydanticBaseModel):
    model_config = ConfigDict(extra="forbid")

    approval_id: str = Field(min_length=1, max_length=512)
    command: str = Field(min_length=1, max_length=100_000)
    choices: list[str] = Field(min_length=1, max_length=16)
    choice_labels: dict[str, str] = Field(
        default_factory=lambda: {
            "once": "Allow once",
            "session": "Allow for session",
            "always": "Always allow",
            "deny": "Deny",
        }
    )


class RuntimeReplyCreate(PydanticBaseModel):
    idempotency_key: str = Field(min_length=1, max_length=512)
    text: str = Field(min_length=1, max_length=100_000)
    attachments: list[CommunicationAttachment] = Field(default_factory=list)
    approval: ApprovalRequest | None = None


class OutboundCommunicationEnvelope(PydanticBaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: int = Field(default=1, ge=1)
    origin: Literal["reply", "cron", "user_directed"] = "reply"
    execution_id: str | None = None
    source_delivery_id: UUID | None = None
    location: ConversationLocation
    text: str = Field(min_length=1, max_length=100_000)
    attachments: list[CommunicationAttachment] = Field(default_factory=list)
    reply_to_provider_message_id: str | None = Field(default=None, max_length=512)
    provider_metadata: dict[str, str | int | float | bool | None] = Field(default_factory=dict)
    approval: ApprovalRequest | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def require_reply_source(self) -> OutboundCommunicationEnvelope:
        if self.origin in {"reply", "user_directed"} and self.source_delivery_id is None:
            raise ValueError("Replies and user-directed messages require a source delivery")
        if self.origin == "cron" and (self.source_delivery_id is not None or not self.execution_id):
            raise ValueError("Scheduled messages require a run identity and no reply source")
        return self


class OutboundTargetRequest(PydanticBaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["channel", "user", "dm"] = "channel"
    recipient: str = Field(min_length=1, max_length=512, title="Channel or recipient")
    thread_id: str | None = Field(default=None, min_length=1, max_length=512, title="Thread (optional)")


class ResolvedOutboundTarget(PydanticBaseModel):
    location: ConversationLocation
    provider_metadata: dict[str, str | int | float | bool | None] = Field(default_factory=dict)


class PlatformDescriptorRead(PydanticBaseModel):
    key: str
    transport: Literal["gateway", "native"]
    display_name: str
    schema_version: int
    capabilities: list[PlatformCapability]
    settings_schema: dict[str, Any]
    credentials_schema: dict[str, Any]
    setup_hint: str | None = None
    post_setup_hint: str | None = None


class CommunicationDirectoryEntryRead(PydanticBaseModel):
    """One safe-to-display provider directory item used to configure a Connection."""

    id: str = Field(min_length=1, max_length=512)
    label: str = Field(min_length=1, max_length=255)
    detail: str | None = Field(default=None, max_length=255)


class SlackWorkspaceConnectionRead(PydanticBaseModel):
    """A Slack Connection through which the workspace's people can be searched."""

    agent_id: UUID
    agent_name: str
    connection_id: UUID


class SlackWorkspaceRead(PydanticBaseModel):
    """A Slack workspace reached by an enabled Slack Connection of an Agent the caller can update."""

    team_id: str
    name: str
    connections: list[SlackWorkspaceConnectionRead]


class CommunicationDirectoryPreview(PydanticBaseModel):
    model_config = ConfigDict(extra="forbid")

    platform_key: str = Field(min_length=1, max_length=64)
    kind: str = Field(min_length=1, max_length=64)
    settings: dict[str, Any] = Field(default_factory=dict)
    credentials: dict[str, Any]
    guild_id: str | None = Field(default=None, max_length=64)


class CommunicationDirectoryPreviewRead(PydanticBaseModel):
    entries: list[CommunicationDirectoryEntryRead] = Field(default_factory=list)


class CommunicationConnectionCreate(PydanticBaseModel):
    model_config = ConfigDict(extra="forbid")

    platform_key: str = Field(min_length=1, max_length=64)
    display_name: str = Field(min_length=1, max_length=255)
    enabled: bool = True
    settings: dict[str, Any] = Field(default_factory=dict)
    credentials: dict[str, Any]


class CommunicationConnectionUpdate(PydanticBaseModel):
    model_config = ConfigDict(extra="forbid")

    revision: int = Field(ge=1)
    display_name: str | None = Field(default=None, min_length=1, max_length=255)
    enabled: bool | None = None
    settings: dict[str, Any] | None = None
    credentials: dict[str, Any] | None = None

    @model_validator(mode="after")
    def require_change(self) -> CommunicationConnectionUpdate:
        if not self.model_fields_set.difference({"revision"}):
            raise ValueError("At least one connection field must be updated")
        return self


class ListenInPost(BaseModel, table=True):
    """What an Agent posted on a listening turn, so that other Agents in the room don't repeat it.

    Holds message text, so rows are kept only for hours.
    """

    __tablename__: str = "listen_in_post"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["agent_id", "organization_id"],
            ["agent.id", "agent.organization_id"],
            name="fk_listen_in_post_agent_organization",
            ondelete="CASCADE",
        ),
        sa.Index(
            "ix_listen_in_post_conversation_created",
            "organization_id",
            "platform_key",
            "room_id",
            "conversation_id",
            "created_at",
        ),
        sa.Index("ix_listen_in_post_created", "created_at"),
    )

    organization_id: UUID = SqlField(nullable=False)
    agent_id: UUID = SqlField(nullable=False)
    platform_key: str = SqlField(nullable=False, max_length=64)
    room_id: str = SqlField(nullable=False, max_length=255)
    # The thread or topic inside the room. Empty when the room has none.
    conversation_id: str = SqlField(nullable=False, max_length=255)
    question: str = SqlField(nullable=False, sa_type=sa.Text)
    text: str = SqlField(nullable=False, sa_type=sa.Text)


class ListenInPostRead(PydanticBaseModel):
    id: UUID
    agent_name: str
    question: str
    text: str


class CommunicationConnectionRead(PydanticBaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    agent_id: UUID
    platform_key: str
    display_name: str
    enabled: bool
    suspended_at: datetime | None = None
    suspension_reason: SuspensionReason | None = None
    transport: Literal["gateway", "native"] = "gateway"
    recovery_actions: list[Literal["retry_delivery"]] = Field(default_factory=list)
    schema_version: int
    settings: dict[str, Any]
    external_identity: str | None
    observed_status: ConnectionObservedStatus | None
    last_health_at: datetime | None
    last_error_code: str | None
    last_error_message: str | None
    last_error_details: CommunicationErrorDetails | None = None
    webhook_url: str | None = None
    managed_address: str | None = None
    revision: int
    created_at: datetime
    updated_at: datetime


class CommunicationInstallLinkRead(PydanticBaseModel):
    """Provider-built install URL for a saved Connection's bot."""

    url: str


class TelegramLinkTokenStatus(str, enum.Enum):
    WAITING = "waiting"
    LINKED = "linked"
    EXPIRED = "expired"


class TelegramLinkTokenRead(PydanticBaseModel):
    """A one-time Agent Barn Telegram link and whether someone has used it yet."""

    id: UUID
    status: TelegramLinkTokenStatus
    expires_at: datetime
    telegram_username: str | None = None


class TelegramLinkTokenCreated(TelegramLinkTokenRead):
    # The deep link carries the raw token, so it is returned only when created.
    url: str


class TelegramLinkRead(PydanticBaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    telegram_username: str | None
    linked_by_membership_id: UUID
    created_at: datetime
