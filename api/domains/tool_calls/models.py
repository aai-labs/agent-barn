import enum
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from fastapi import Query
from pydantic import BaseModel as PydanticBaseModel
from pydantic import ConfigDict
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Column, Enum, Index, UniqueConstraint
from sqlmodel import Field as SqlField

from api.infrastructure.postgres.models import BaseModel


class ToolCallStatus(str, enum.Enum):
    PENDING = "PENDING"
    SUCCESS = "SUCCESS"
    ERROR = "ERROR"


class ToolCall(BaseModel, table=True):
    __tablename__: str = "tool_call"

    __table_args__ = (
        Index("ix_tool_call_agent_occurred", "agent_id", "occurred_at"),
        Index("ix_tool_call_agent_tool", "agent_id", "tool_name"),
        # Platform View stats (AF-256) read a trailing window across all Agents,
        # which the agent_id-prefixed indexes above can only serve by walking
        # the whole index. organization_id trails so an Organization-filtered
        # read stays index-only — tool_call carries its own org rather than
        # joining Agent, and nothing else indexes that column.
        Index("ix_tool_call_occurred_at_agent", "occurred_at", "agent_id", "organization_id"),
        UniqueConstraint("agent_id", "external_id", name="uq_tool_call_agent_external"),
    )

    organization_id: UUID = SqlField(foreign_key="organization.id", nullable=False, ondelete="CASCADE")
    agent_id: UUID = SqlField(foreign_key="agent.id", nullable=False, ondelete="CASCADE")
    session_id: str = SqlField(nullable=False)
    external_id: str = SqlField(nullable=False)
    tool_name: str = SqlField(nullable=False)
    arguments: dict[str, Any] = SqlField(
        sa_column=Column(JSONB, nullable=False),
    )
    result: Any | None = SqlField(
        default=None,
        sa_column=Column(JSONB, nullable=True),
    )
    status: ToolCallStatus = SqlField(
        sa_column=Column(Enum(ToolCallStatus), nullable=False),
    )
    occurred_at: datetime = SqlField(
        sa_type=sa.DateTime(timezone=True),  # type: ignore
        nullable=False,
    )
    completed_at: datetime | None = SqlField(
        default=None,
        nullable=True,
        sa_type=sa.DateTime(timezone=True),  # type: ignore
    )
    duration_ms: int | None = SqlField(default=None, nullable=True)


class ToolCallRead(PydanticBaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    agent_id: UUID
    session_id: str
    tool_name: str
    arguments: dict[str, Any]
    result: Any | None
    status: ToolCallStatus
    occurred_at: datetime
    completed_at: datetime | None
    duration_ms: int | None


class ToolCallFilter(PydanticBaseModel):
    tool_name: str | None = None
    status: ToolCallStatus | None = None
    from_date: datetime | None = None
    to_date: datetime | None = None


def get_tool_call_filter(
    tool_name: str | None = Query(default=None),
    status: ToolCallStatus | None = Query(default=None),
    from_date: datetime | None = Query(default=None),
    to_date: datetime | None = Query(default=None),
) -> ToolCallFilter:
    return ToolCallFilter(
        tool_name=tool_name,
        status=status,
        from_date=from_date,
        to_date=to_date,
    )


@dataclass(frozen=True)
class HourlyToolActivity:
    """One UTC hour of an Agent's tool calls, by when they ran."""

    hour: datetime
    calls: int
    errors: int


@dataclass(frozen=True)
class StoredToolCall:
    """A tool call as anomaly detection reads it: when it was stored and ran, the tool,
    and only the argument keys the reader asked for."""

    stored_at: datetime
    occurred_at: datetime
    tool_name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class ReviewedToolCall:
    """A tool call in full, as the activity review reads it."""

    id: UUID
    stored_at: datetime
    occurred_at: datetime
    tool_name: str
    arguments: dict[str, Any]
    result: Any | None
    status: ToolCallStatus

    @property
    def running(self) -> bool:
        """Still waiting for its result."""
        return self.status == ToolCallStatus.PENDING
