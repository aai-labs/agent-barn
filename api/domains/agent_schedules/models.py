from __future__ import annotations

import enum
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from pydantic import BaseModel as PydanticBaseModel
from pydantic import ConfigDict, Field
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field as SqlField

from api.infrastructure.postgres.models import BaseModel

# A read younger than this is served from the snapshot rather than asking the pod again.
SNAPSHOT_TTL = timedelta(seconds=15)
# A schedule is flagged noisy when, over the window, it ran at least NOISY_MIN_RUNS times
# and at least NOISY_SILENT_SHARE of those runs said nothing.
NOISY_WINDOW = timedelta(days=7)
NOISY_MIN_RUNS = 5
NOISY_SILENT_SHARE = 0.8
# A background wake this close to a run is counted as that run's. Hermes stamps a run when
# it finishes and OpenClaw when it starts, so the margin covers both sides.
RUN_WAKE_MARGIN = timedelta(minutes=10)
# The runtime's own identifiers are short tokens; anything else never reaches the pod.
SCHEDULE_ID_PATTERN = r"^[A-Za-z0-9_-]{1,128}$"
MAX_SCHEDULES = 200
MAX_RUNS = 50


class ScheduleState(enum.StrEnum):
    ACTIVE = "active"
    PAUSED = "paused"
    # A one-shot that has run; it stays listed until the runtime drops it.
    FINISHED = "finished"


class ScheduleAction(enum.StrEnum):
    PAUSE = "pause"
    RESUME = "resume"
    REMOVE = "remove"


class PodScheduleRun(PydanticBaseModel):
    at: datetime
    useful: bool
    # Absent from pods and snapshots older than failure tracking.
    failed: bool = False


class PodSchedule(PydanticBaseModel):
    """One job as the Agent's trigger server reports it. Untrusted: validated before it is kept."""

    model_config = ConfigDict(extra="ignore")

    id: str = Field(pattern=SCHEDULE_ID_PATTERN)
    name: str = Field(max_length=500)
    schedule: str = Field(max_length=500)
    state: ScheduleState
    # Declared by the runtime's own configuration (an OpenClaw heartbeat): shown, never changed.
    managed: bool
    last_run_at: datetime | None = None
    last_status: str | None = Field(default=None, max_length=64)
    next_run_at: datetime | None = None
    last_output: str | None = Field(default=None, max_length=2_000)
    last_output_at: datetime | None = None
    runs: list[PodScheduleRun] = Field(default_factory=list, max_length=MAX_RUNS)


class PodSchedules(PydanticBaseModel):
    schedules: list[PodSchedule] = Field(max_length=MAX_SCHEDULES)


class AgentScheduleSnapshot(BaseModel, table=True):
    """The last schedules read from one Agent's pod, shown while it is stopped."""

    __tablename__: str = "agent_schedule_snapshot"
    __table_args__ = (
        sa.ForeignKeyConstraint(
            ["agent_id", "organization_id"],
            ["agent.id", "agent.organization_id"],
            name="fk_agent_schedule_snapshot_agent_organization",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("agent_id", name="uq_agent_schedule_snapshot_agent"),
    )

    agent_id: UUID = SqlField(nullable=False)
    organization_id: UUID = SqlField(nullable=False)
    captured_at: datetime = SqlField(sa_column=sa.Column(sa.DateTime(timezone=True), nullable=False))
    schedules: list[dict[str, Any]] = SqlField(default_factory=list, sa_column=sa.Column(JSONB, nullable=False))


class AgentScheduleRead(PydanticBaseModel):
    id: str
    agent_id: UUID
    agent_name: str
    name: str
    schedule: str
    state: ScheduleState
    managed: bool
    last_run_at: datetime | None
    last_status: str | None
    next_run_at: datetime | None
    last_output: str | None
    last_output_at: datetime | None
    # Over NOISY_WINDOW: how often it ran, how many of those runs failed, how many finished
    # but said nothing, and the background wakes found at its run times. Spend is null
    # without `cost.read`.
    recent_runs: int
    failed_runs: int
    silent_runs: int
    background_wakes: int
    background_spend: float | None
    noisy: bool
    # The caller may pause, resume or remove it now.
    can_manage: bool


class AgentScheduleSourceRead(PydanticBaseModel):
    """Whose schedules these are, and how fresh: a stopped or unreachable Agent's are stale."""

    agent_id: UUID
    agent_name: str
    captured_at: datetime | None
    stale: bool


class AgentSchedulesRead(PydanticBaseModel):
    schedules: list[AgentScheduleRead]
    sources: list[AgentScheduleSourceRead]
