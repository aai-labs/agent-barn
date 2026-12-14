import enum
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import sqlalchemy as sa
from pydantic import BaseModel as PydanticBaseModel
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Column, Enum, SQLModel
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


class TemplateCheck(BaseModel, table=True):
    __tablename__: str = "template_check"
    __table_args__ = (sa.UniqueConstraint("template_key", "input_hash", name="uq_template_check_input"),)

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


class TemplateCheckKey(SQLModel, table=True):
    __tablename__: str = "template_check_key"
    __table_args__ = (sa.CheckConstraint("id = 1", name="ck_template_check_key_singleton"),)

    id: int = SqlField(default=1, primary_key=True)
    key_encrypted: str = SqlField(nullable=False)
    created_at: datetime = SqlField(sa_column=Column(sa.DateTime(timezone=True), nullable=False))


class TemplateConflictRead(PydanticBaseModel):
    file: str
    quote: str
    first_line: int
    last_line: int
    rule: str


class TemplateCheckRead(PydanticBaseModel):
    status: TemplateCheckState
    error_code: TemplateCheckError | None = None
    conflicts: list[TemplateConflictRead] = []
    finished_at: datetime | None = None
