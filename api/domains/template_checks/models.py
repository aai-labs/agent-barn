import enum
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from pydantic import BaseModel as PydanticBaseModel
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Column, Enum
from sqlmodel import Field as SqlField

from api.infrastructure.postgres.models import BaseModel


class TemplateCheckStatus(str, enum.Enum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"


class TemplateCheckState(str, enum.Enum):
    UNAVAILABLE = "UNAVAILABLE"
    NOT_CHECKED = "NOT_CHECKED"
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"


class TemplateCheckSource(str, enum.Enum):
    DRAFT = "draft"
    PUBLISHED = "published"


class TemplateCheckError(str, enum.Enum):
    ENQUEUE_FAILED = "enqueue_failed"
    SPEND_LIMIT_REACHED = "spend_limit_reached"
    MODEL_UNAVAILABLE = "model_unavailable"
    MODEL_ERROR = "model_error"
    INTERRUPTED = "interrupted"
    INTERNAL_ERROR = "internal_error"


@dataclass(frozen=True)
class TemplateOwner:
    organization_id: UUID | None
    template_key: str
    agent_id: UUID | None = None


class TemplateCheck(BaseModel, table=True):
    __tablename__: str = "template_check"
    __table_args__ = (
        sa.UniqueConstraint(
            "organization_id",
            "template_key",
            "input_hash",
            "agent_id",
            name="uq_template_check_input",
            postgresql_nulls_not_distinct=True,
        ),
        sa.Index("ix_template_check_agent", "agent_id"),
    )

    organization_id: UUID | None = SqlField(default=None, foreign_key="organization.id", ondelete="CASCADE")
    agent_id: UUID | None = SqlField(default=None, foreign_key="agent.id", ondelete="CASCADE")
    template_key: str = SqlField(max_length=255, nullable=False)
    input_hash: str = SqlField(max_length=64, nullable=False)
    status: TemplateCheckStatus = SqlField(
        default=TemplateCheckStatus.QUEUED,
        sa_column=Column(Enum(TemplateCheckStatus), nullable=False, server_default="QUEUED"),
    )
    error_code: str | None = SqlField(default=None, sa_column=Column(sa.String(64), nullable=True))
    conflicts: list[dict[str, Any]] = SqlField(
        default_factory=list, sa_column=Column(JSONB, nullable=False, server_default=sa.text("'[]'::jsonb"))
    )
    model: str | None = SqlField(default=None, max_length=200, nullable=True)
    cost_usd: Decimal | None = SqlField(default=None, sa_column=Column(sa.Numeric(20, 12), nullable=True))
    queued_at: datetime = SqlField(
        default_factory=lambda: datetime.now(UTC), sa_column=Column(sa.DateTime(timezone=True), nullable=False)
    )
    started_at: datetime | None = SqlField(default=None, sa_column=Column(sa.DateTime(timezone=True), nullable=True))
    finished_at: datetime | None = SqlField(default=None, sa_column=Column(sa.DateTime(timezone=True), nullable=True))


class TemplateCheckKey(BaseModel, table=True):
    __tablename__: str = "template_check_key"
    __table_args__ = (
        sa.UniqueConstraint(
            "organization_id", name="uq_template_check_key_organization", postgresql_nulls_not_distinct=True
        ),
    )

    organization_id: UUID | None = SqlField(default=None, foreign_key="organization.id", ondelete="CASCADE")
    key_encrypted: str = SqlField(nullable=False, repr=False)
    key_hash: str = SqlField(max_length=64, nullable=False)


class TemplateCheckDismissal(BaseModel, table=True):
    __tablename__: str = "template_check_dismissal"
    __table_args__ = (
        sa.Index("ix_template_check_dismissal_template", "organization_id", "template_key"),
        sa.Index("ix_template_check_dismissal_agent", "agent_id"),
    )

    organization_id: UUID | None = SqlField(default=None, foreign_key="organization.id", ondelete="CASCADE")
    agent_id: UUID | None = SqlField(default=None, foreign_key="agent.id", ondelete="CASCADE")
    template_key: str = SqlField(max_length=255, nullable=False)
    file: str = SqlField(max_length=64, nullable=False)
    rule_id: str = SqlField(max_length=64, nullable=False)
    quote: str = SqlField(sa_column=Column(sa.Text(), nullable=False))
    dismissed_by: UUID | None = SqlField(default=None, foreign_key="user.id", ondelete="SET NULL")


class TemplateConflictRead(PydanticBaseModel):
    id: str
    file: str
    quote: str
    first_line: int
    last_line: int
    rule: str
    suggestion: str | None
    dismissed: bool


class TemplateCheckRead(PydanticBaseModel):
    status: TemplateCheckState
    error_code: TemplateCheckError | None = None
    conflicts: list[TemplateConflictRead] = []
    finished_at: datetime | None = None
