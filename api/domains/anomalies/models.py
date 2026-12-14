from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID

import sqlalchemy as sa
from pydantic import BaseModel as PydanticBaseModel
from pydantic import ConfigDict, Field, field_validator, model_validator
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field as SqlField
from sqlmodel import SQLModel

from api.domains.anomalies.detection import RateSignal, Sensitivity
from api.infrastructure.postgres.models import BaseModel


class AnomalySignal(StrEnum):
    LLM_TOKENS_PER_HOUR = RateSignal.LLM_TOKENS_PER_HOUR.value
    LLM_CALLS_PER_HOUR = RateSignal.LLM_CALLS_PER_HOUR.value
    TOOL_CALLS_PER_HOUR = RateSignal.TOOL_CALLS_PER_HOUR.value
    TOOL_ERROR_RATE = RateSignal.TOOL_ERROR_RATE.value
    LLM_ERROR_RATE = RateSignal.LLM_ERROR_RATE.value
    WRITES_PER_HOUR = RateSignal.WRITES_PER_HOUR.value
    # Over an Owner- or Admin-set hard cap, whatever the baseline says.
    LLM_TOKENS_CAP = "LLM_TOKENS_CAP"
    LLM_CALLS_CAP = "LLM_CALLS_CAP"
    # Not seen in the Agent's baseline window.
    NEW_TOOL = "NEW_TOOL"
    NEW_INTEGRATION = "NEW_INTEGRATION"
    NEW_INTEGRATION_ACTION = "NEW_INTEGRATION_ACTION"
    NEW_DESTINATION = "NEW_DESTINATION"
    # One tool call or message the decision model found concerning on review.
    RISKY_ACTIVITY = "RISKY_ACTIVITY"


class ActivityKind(StrEnum):
    """What a reviewed piece of activity is."""

    TOOL_CALL = "TOOL_CALL"
    INBOUND_MESSAGE = "INBOUND_MESSAGE"
    OUTBOUND_MESSAGE = "OUTBOUND_MESSAGE"


class SeenKind(StrEnum):
    """What an Agent's first-use ledger records."""

    TOOL = "TOOL"
    INTEGRATION = "INTEGRATION"
    # `<integration> <verb>`, e.g. "crm delete" next to "crm read".
    INTEGRATION_ACTION = "INTEGRATION_ACTION"
    # A host, never a full URL: arguments can carry customer data.
    DESTINATION = "DESTINATION"


NEW_SIGNAL_BY_KIND: dict[SeenKind, AnomalySignal] = {
    SeenKind.TOOL: AnomalySignal.NEW_TOOL,
    SeenKind.INTEGRATION: AnomalySignal.NEW_INTEGRATION,
    SeenKind.INTEGRATION_ACTION: AnomalySignal.NEW_INTEGRATION_ACTION,
    SeenKind.DESTINATION: AnomalySignal.NEW_DESTINATION,
}


class ClassificationState(StrEnum):
    """Whether a decision model has judged the Anomaly yet.

    A new Anomaly starts STATISTICS_ONLY. The check then asks the decision model about it
    once; an answer fills in the classification columns and moves it to CLASSIFIED, a
    failure leaves it as it is. Either way the check then sets
    `classification_attempted_at`, which is how an alert tells "not classified yet" from
    "could not be classified".
    """

    STATISTICS_ONLY = "STATISTICS_ONLY"
    CLASSIFIED = "CLASSIFIED"


def _agent_in_organization(table: str) -> sa.ForeignKeyConstraint:
    """The Agent must belong to the row's Organization."""
    return sa.ForeignKeyConstraint(
        ["agent_id", "organization_id"],
        ["agent.id", "agent.organization_id"],
        name=f"fk_{table}_agent_organization",
        ondelete="CASCADE",
    )


def _check_in(column: str, values: type[StrEnum]) -> str:
    allowed = ", ".join(f"'{value.value}'" for value in values)
    return f"{column} IN ({allowed})"


class PlatformAnomalySettings(SQLModel, table=True):
    """Whether anomaly detection is on for the platform, set by Platform Administrators.
    No row means off."""

    __tablename__: str = "platform_anomaly_settings"
    __table_args__ = (sa.CheckConstraint("id = 1", name="ck_platform_anomaly_settings_singleton"),)

    id: int = SqlField(default=1, primary_key=True)
    enabled: bool = SqlField(default=False, nullable=False)
    updated_at: datetime = SqlField(sa_column=sa.Column(sa.DateTime(timezone=True), nullable=False))
    updated_by: UUID | None = SqlField(default=None, foreign_key="user.id", ondelete="SET NULL")


class OrganizationAnomalySettings(BaseModel, table=True):
    """Whether an Organization has turned anomaly detection off, and whether what it flags
    is emailed to Owners and Admins. No row means detection on and alerts on. Detection
    also needs the platform switch and the Organization's Tier (`availability`)."""

    __tablename__: str = "organization_anomaly_settings"
    __table_args__ = (sa.UniqueConstraint("organization_id", name="uq_organization_anomaly_settings_organization_id"),)

    organization_id: UUID = SqlField(foreign_key="organization.id", nullable=False, ondelete="CASCADE")
    enabled: bool = SqlField(default=True, nullable=False)
    alerts_enabled: bool = SqlField(
        default=True,
        sa_column=sa.Column(sa.Boolean(), nullable=False, server_default=sa.true()),
    )


class AgentAnomalyOverride(BaseModel, table=True):
    """An Owner's or Admin's adjustments to one Agent's learned normal. No row means
    normal sensitivity and no hard caps."""

    __tablename__: str = "agent_anomaly_override"
    __table_args__ = (
        _agent_in_organization("agent_anomaly_override"),
        sa.UniqueConstraint("agent_id", name="uq_agent_anomaly_override_agent_id"),
        sa.CheckConstraint(_check_in("sensitivity", Sensitivity), name="check_agent_anomaly_override_sensitivity"),
        sa.CheckConstraint(
            "max_llm_tokens_per_hour IS NULL OR max_llm_tokens_per_hour > 0",
            name="check_agent_anomaly_override_tokens_cap_positive",
        ),
        sa.CheckConstraint(
            "max_llm_calls_per_hour IS NULL OR max_llm_calls_per_hour > 0",
            name="check_agent_anomaly_override_calls_cap_positive",
        ),
    )

    organization_id: UUID = SqlField(foreign_key="organization.id", nullable=False, ondelete="CASCADE")
    agent_id: UUID = SqlField(nullable=False)
    sensitivity: str = SqlField(default=Sensitivity.NORMAL.value, nullable=False, max_length=16)
    max_llm_tokens_per_hour: int | None = SqlField(default=None, nullable=True)
    max_llm_calls_per_hour: int | None = SqlField(default=None, nullable=True)


class AgentActivitySeen(BaseModel, table=True):
    """When an Agent first and last used a tool, integration, action or destination.

    Kept up to date a little at a time by the check, so first use is a lookup rather
    than a re-read of fourteen days of tool calls.
    """

    __tablename__: str = "agent_activity_seen"
    __table_args__ = (
        _agent_in_organization("agent_activity_seen"),
        sa.UniqueConstraint("agent_id", "kind", "subject", name="uq_agent_activity_seen_agent_kind_subject"),
        sa.CheckConstraint(_check_in("kind", SeenKind), name="check_agent_activity_seen_kind"),
    )

    organization_id: UUID = SqlField(foreign_key="organization.id", nullable=False, ondelete="CASCADE")
    agent_id: UUID = SqlField(nullable=False)
    kind: str = SqlField(nullable=False, max_length=32)
    subject: str = SqlField(nullable=False, sa_type=sa.Text)
    first_seen_at: datetime = SqlField(sa_column=sa.Column(sa.DateTime(timezone=True), nullable=False))
    last_seen_at: datetime = SqlField(sa_column=sa.Column(sa.DateTime(timezone=True), nullable=False))


class AgentAnomalyState(BaseModel, table=True):
    """How far the check has read an Agent's tool calls and Business Actions.

    The cursors follow insertion time (`created_at`), not `occurred_at`, so rows that
    arrive late are still read once. No row means the Agent has not been read yet: the
    next check fills its ledger from its baseline window without flagging anything.
    """

    __tablename__: str = "agent_anomaly_state"
    __table_args__ = (
        _agent_in_organization("agent_anomaly_state"),
        sa.UniqueConstraint("agent_id", name="uq_agent_anomaly_state_agent_id"),
    )

    organization_id: UUID = SqlField(foreign_key="organization.id", nullable=False, ondelete="CASCADE")
    agent_id: UUID = SqlField(nullable=False)
    tool_calls_read_through: datetime | None = SqlField(
        default=None, sa_column=sa.Column(sa.DateTime(timezone=True), nullable=True)
    )
    business_actions_read_through: datetime | None = SqlField(
        default=None, sa_column=sa.Column(sa.DateTime(timezone=True), nullable=True)
    )
    # How far the activity review has read, by `created_at` like the cursors above, and
    # among rows stored at that same moment by id (none: all of them).
    tool_calls_reviewed_through: datetime | None = SqlField(
        default=None, sa_column=sa.Column(sa.DateTime(timezone=True), nullable=True)
    )
    tool_calls_reviewed_through_id: UUID | None = SqlField(default=None, nullable=True)
    messages_reviewed_through: datetime | None = SqlField(
        default=None, sa_column=sa.Column(sa.DateTime(timezone=True), nullable=True)
    )
    messages_reviewed_through_id: UUID | None = SqlField(default=None, nullable=True)
    # Tool calls the review read while they were still running, by id: the cursor moves
    # past them, and each is reviewed once its result is in.
    tool_calls_awaiting_result: list[str] | None = SqlField(default=None, sa_column=sa.Column(JSONB, nullable=True))


@dataclass(frozen=True)
class ReviewCursor:
    """Where the activity review has read a kind of activity up to: rows stored before
    `at`, and those stored at `at` up to and including `id` (all of them when None)."""

    at: datetime
    id: UUID | None = None


class ResolutionOutcome(StrEnum):
    """What an Owner or Admin found when they resolved flagged activity."""

    # Ordinary for the Agent after all: it may stay part of what it learns as normal.
    EXPECTED = "EXPECTED"
    # Something was wrong: a later baseline should leave it out.
    PROBLEM = "PROBLEM"


class ReviewStatus(StrEnum):
    """Where flagged activity stands with Owners and Admins."""

    NEW = "NEW"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    RESOLVED = "RESOLVED"


class SeverityLevel(StrEnum):
    """`classification.SEVERITY_LEVELS`, in order: the level a severity score rounds to."""

    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


# What a review note can hold.
MAX_REVIEW_NOTE = 2000


class AgentAnomaly(BaseModel, table=True):
    """Something an Agent did that was unusual for it.

    A rate or cap Anomaly stays one row while the deviation lasts (`ended_at` NULL)
    and ends once a check no longer sees it. A first-use Anomaly is a single moment, so
    it starts and ends together.
    """

    __tablename__: str = "agent_anomaly"
    __table_args__ = (
        _agent_in_organization("agent_anomaly"),
        sa.CheckConstraint(_check_in("signal", AnomalySignal), name="check_agent_anomaly_signal"),
        sa.CheckConstraint(
            _check_in("classification_state", ClassificationState), name="check_agent_anomaly_classification_state"
        ),
        # At most one ongoing Anomaly per Agent, signal and subject.
        sa.Index(
            "uq_agent_anomaly_ongoing",
            "agent_id",
            "signal",
            sa.text("coalesce(subject, '')"),
            unique=True,
            postgresql_where=sa.text("ended_at IS NULL"),
        ),
        sa.Index("ix_agent_anomaly_agent_started", "agent_id", "started_at"),
        sa.Index("ix_agent_anomaly_check_id", "check_id"),
        # The Organization's list of all its Agents' flagged activity.
        sa.Index("ix_agent_anomaly_organization_started", "organization_id", "started_at"),
        sa.CheckConstraint(
            _check_in("resolution_outcome", ResolutionOutcome), name="check_agent_anomaly_resolution_outcome"
        ),
        # Resolved means resolved with an outcome, and an outcome means resolved.
        sa.CheckConstraint(
            "(resolved_at IS NULL) = (resolution_outcome IS NULL)", name="check_agent_anomaly_resolution_complete"
        ),
        sa.CheckConstraint(_check_in("activity_kind", ActivityKind), name="check_agent_anomaly_activity_kind"),
        # Risky activity always says which tool call or message it was; nothing else does.
        sa.CheckConstraint(
            f"(signal = '{AnomalySignal.RISKY_ACTIVITY.value}') = (activity_kind IS NOT NULL)",
            name="check_agent_anomaly_activity_named",
        ),
        sa.CheckConstraint(
            "(activity_kind IS NULL) = (activity_id IS NULL) AND (activity_id IS NULL) = (activity_excerpt IS NULL)",
            name="check_agent_anomaly_activity_complete",
        ),
    )

    organization_id: UUID = SqlField(foreign_key="organization.id", nullable=False, ondelete="CASCADE")
    agent_id: UUID = SqlField(nullable=False)
    signal: str = SqlField(nullable=False, max_length=40)
    # The tool, integration, action or host for first-use signals; NULL for rates.
    subject: str | None = SqlField(default=None, nullable=True, sa_type=sa.Text)
    observed_value: float = SqlField(nullable=False)
    # The check that started it, which its alert Event names.
    check_id: UUID | None = SqlField(default=None, nullable=True)
    usual_value: float | None = SqlField(default=None, nullable=True)
    threshold: float | None = SqlField(default=None, nullable=True)
    started_at: datetime = SqlField(sa_column=sa.Column(sa.DateTime(timezone=True), nullable=False))
    last_observed_at: datetime = SqlField(sa_column=sa.Column(sa.DateTime(timezone=True), nullable=False))
    ended_at: datetime | None = SqlField(default=None, sa_column=sa.Column(sa.DateTime(timezone=True), nullable=True))
    classification_state: str = SqlField(
        default=ClassificationState.STATISTICS_ONLY.value, nullable=False, max_length=32
    )
    classification_category: str | None = SqlField(default=None, nullable=True, sa_type=sa.Text)
    classification_severity: float | None = SqlField(default=None, nullable=True)
    # The model's full answer (probabilities and the like), kept as it came.
    classification: dict[str, Any] | None = SqlField(default=None, sa_column=sa.Column(JSONB, nullable=True))
    # When the check finished trying to classify it, whether or not that worked; NULL
    # while the check is still at it. Alerts wait for it rather than for elapsed time.
    classification_attempted_at: datetime | None = SqlField(
        default=None, sa_column=sa.Column(sa.DateTime(timezone=True), nullable=True)
    )
    # An Owner's or Admin's review. The name is kept as it was, so the history still
    # reads after the person leaves (their id is then cleared).
    acknowledged_at: datetime | None = SqlField(
        default=None, sa_column=sa.Column(sa.DateTime(timezone=True), nullable=True)
    )
    acknowledged_by_user_id: UUID | None = SqlField(default=None, foreign_key="user.id", ondelete="SET NULL")
    acknowledged_by_display: str | None = SqlField(default=None, nullable=True, sa_type=sa.Text)
    acknowledgement_note: str | None = SqlField(default=None, nullable=True, sa_type=sa.Text)
    resolved_at: datetime | None = SqlField(
        default=None, sa_column=sa.Column(sa.DateTime(timezone=True), nullable=True)
    )
    resolved_by_user_id: UUID | None = SqlField(default=None, foreign_key="user.id", ondelete="SET NULL")
    resolved_by_display: str | None = SqlField(default=None, nullable=True, sa_type=sa.Text)
    resolution_outcome: str | None = SqlField(default=None, nullable=True, max_length=16)
    resolution_note: str | None = SqlField(default=None, nullable=True, sa_type=sa.Text)
    # For RISKY_ACTIVITY: the tool call or message, and what it said with secrets masked,
    # so the item still reads after the tool call or message is gone. No foreign key: it
    # is one of two tables.
    activity_kind: str | None = SqlField(default=None, nullable=True, max_length=32)
    activity_id: UUID | None = SqlField(default=None, nullable=True)
    activity_excerpt: str | None = SqlField(default=None, nullable=True, sa_type=sa.Text)


class PlatformAnomalySettingsRead(PydanticBaseModel):
    enabled: bool
    updated_at: datetime | None = None


class PlatformAnomalySettingsUpdate(PydanticBaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool


class AnomalyDetectionSettingsRead(PydanticBaseModel):
    # Whether a Platform Administrator has detection on. While it is off nothing is
    # checked, and the Organization's other routes answer 404.
    platform_enabled: bool
    enabled: bool
    # Whether the Organization's Tier allows detection. While it does not, nothing is
    # checked whatever `enabled` says, and it cannot be turned on.
    tier_allows: bool
    alerts_enabled: bool
    can_manage: bool
    updated_at: datetime | None


class AnomalyDetectionSettingsUpdate(PydanticBaseModel):
    """Either setting, or both; one left out stays as it is."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    alerts_enabled: bool | None = None

    @model_validator(mode="after")
    def _changes_something(self) -> AnomalyDetectionSettingsUpdate:
        if self.enabled is None and self.alerts_enabled is None:
            raise ValueError("Give enabled, alerts_enabled or both")
        return self


class AnomalyClassificationRead(PydanticBaseModel):
    """What the decision model made of an Anomaly."""

    category: str
    # LOW, MEDIUM, HIGH or CRITICAL.
    severity: str
    # How likely the activity is really unusual for the Agent, rather than noise.
    unusual_probability: float | None


class AnomalyAcknowledgementRead(PydanticBaseModel):
    by: str | None
    at: datetime
    note: str | None


class AnomalyResolutionRead(AnomalyAcknowledgementRead):
    outcome: ResolutionOutcome


def _note(value: str | None) -> str | None:
    stripped = (value or "").strip()
    return stripped or None


class AnomalyAcknowledge(PydanticBaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str | None = Field(default=None, max_length=MAX_REVIEW_NOTE)

    @field_validator("note")
    @classmethod
    def _blank_is_none(cls, value: str | None) -> str | None:
        return _note(value)


class AnomalyResolve(AnomalyAcknowledge):
    outcome: ResolutionOutcome


class AnomalyActivityRead(PydanticBaseModel):
    """The tool call or message risky activity was, with secrets masked."""

    kind: ActivityKind
    id: UUID
    excerpt: str


class AnomalyEarlierMessageRead(PydanticBaseModel):
    """A message that came before flagged activity, with secrets masked."""

    direction: Literal["INBOUND", "OUTBOUND"]
    occurred_at: datetime
    text: str


class AnomalyActivityDetailRead(PydanticBaseModel):
    """The tool call or message risky activity was, or the tool call that first used what
    a first use names, in full while it is still stored, with secrets masked, and the
    messages from the hour before it."""

    kind: ActivityKind
    # None for a first use whose tool call is gone.
    excerpt: str | None
    # False once the tool call or message is gone: only the excerpt is left.
    available: bool
    occurred_at: datetime | None = None
    # A tool call's; None for a message.
    tool_name: str | None = None
    status: str | None = None
    arguments: str | None = None
    result: str | None = None
    # A message's; None for a tool call.
    text: str | None = None
    # Oldest first.
    earlier_messages: list[AnomalyEarlierMessageRead] = Field(default_factory=list)


class AgentAnomalyRead(PydanticBaseModel):
    id: UUID
    signal: AnomalySignal
    subject: str | None
    observed_value: float
    usual_value: float | None
    threshold: float | None
    started_at: datetime
    last_observed_at: datetime
    ended_at: datetime | None
    classification_state: ClassificationState
    # None until the Anomaly is classified.
    classification: AnomalyClassificationRead | None
    acknowledgement: AnomalyAcknowledgementRead | None
    resolution: AnomalyResolutionRead | None
    # Only for RISKY_ACTIVITY.
    activity: AnomalyActivityRead | None = None


class OrganizationAnomalyRead(AgentAnomalyRead):
    """An item in the Organization's list, which mixes its Agents."""

    agent_id: UUID
    agent_name: str


class AgentAnomalyOverrideRead(PydanticBaseModel):
    sensitivity: Sensitivity
    max_llm_tokens_per_hour: int | None
    max_llm_calls_per_hour: int | None


# The cap columns are 32-bit integers.
MAX_HOURLY_CAP = 2**31 - 1


class AgentAnomalyOverrideUpdate(PydanticBaseModel):
    """A full replacement: omitted caps are cleared."""

    model_config = ConfigDict(extra="forbid")

    sensitivity: Sensitivity = Sensitivity.NORMAL
    max_llm_tokens_per_hour: int | None = Field(default=None, gt=0, le=MAX_HOURLY_CAP)
    max_llm_calls_per_hour: int | None = Field(default=None, gt=0, le=MAX_HOURLY_CAP)


class RateBaselineRead(PydanticBaseModel):
    signal: RateSignal
    usual: float
    # What a check would flag above, at the Agent's current sensitivity.
    threshold: float
    active_hours: int


class AgentNormalBehaviourRead(PydanticBaseModel):
    detection_enabled: bool
    # Nothing is flagged until the Agent has been active on enough days.
    enough_history: bool
    active_days: int
    rates: list[RateBaselineRead] = Field(default_factory=list)
    tools: list[str] = Field(default_factory=list)
    integrations: list[str] = Field(default_factory=list)
    integration_actions: list[str] = Field(default_factory=list)
    destinations: list[str] = Field(default_factory=list)
    override: AgentAnomalyOverrideRead
    can_manage: bool


class AnomalyAlertEmailReceipt(BaseModel, table=True):
    """Idempotency record: a recipient was already emailed for an alert's Event Delivery.

    Same shape and reasoning as the Agent lifecycle receipt: one delivery fans out to
    several recipients, and a retry must only email the ones that were not reached.
    """

    __tablename__: str = "anomaly_alert_email_receipt"
    __table_args__ = (
        sa.UniqueConstraint("delivery_id", "recipient_email", name="uq_anomaly_alert_email_receipt_delivery_recipient"),
    )

    delivery_id: UUID = SqlField(foreign_key="event_delivery.id", nullable=False, ondelete="CASCADE", index=True)
    recipient_email: str = SqlField(nullable=False, max_length=320)
