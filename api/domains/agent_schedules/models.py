from __future__ import annotations

import enum
import re
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal
from uuid import UUID

import sqlalchemy as sa
from pydantic import BaseModel as PydanticBaseModel
from pydantic import ConfigDict, Field, StringConstraints, field_validator, model_validator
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
# Hermes refuses a longer prompt, so an edit is held to it on both runtimes. A listed prompt
# may be longer (an Agent wrote it); the trigger server cuts it to MAX_LISTED_PROMPT.
MAX_PROMPT_LENGTH = 5_000
MAX_LISTED_PROMPT = 20_000
MAX_JOB_SKILLS = 50
SkillName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9._-]{1,100}$")]
# OpenClaw tool ids, plugins' and MCP servers' included; the Agent checks them against its catalog.
ToolName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9._:-]{1,100}$")]
MAX_JOB_TOOLS = 200
_EVERY = re.compile(r"every [1-9][0-9]{0,4}[mhd]")
_ZONE = re.compile(r"[A-Za-z0-9_+\-]+(?:/[A-Za-z0-9_+\-]+)*")
# Minute, hour, day of month, month, day of week (0 and 7 are Sunday).
_CRON_RANGES = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))
_CRON_ITEM = re.compile(r"(\*|(\d+)(?:-(\d+))?)(?:/(\d+))?")


class ScheduleState(enum.StrEnum):
    ACTIVE = "active"
    PAUSED = "paused"
    # A one-shot that has run; it stays listed until the runtime drops it.
    FINISHED = "finished"


class ScheduleAction(enum.StrEnum):
    PAUSE = "pause"
    RESUME = "resume"
    REMOVE = "remove"


def _cron_field_valid(field: str, low: int, high: int) -> bool:
    for item in field.split(","):
        match = _CRON_ITEM.fullmatch(item)
        if match is None:
            return False
        _, start, end, step = match.groups()
        if step is not None and int(step) == 0:
            return False
        if start is not None and not low <= int(start) <= high:
            return False
        if end is not None and not (low <= int(end) <= high and int(start) <= int(end)):
            return False
    return True


def valid_schedule(text: str) -> bool:
    """`every <n>m|h|d`, or a five-field cron expression of numbers, `*`, ranges, lists and
    steps. Both runtimes take these as they are; anything else is refused before the pod."""
    if _EVERY.fullmatch(text):
        return True
    fields = text.split(" ")
    return len(fields) == 5 and all(
        _cron_field_valid(field, low, high) for field, (low, high) in zip(fields, _CRON_RANGES, strict=True)
    )


class ScheduleEdit(PydanticBaseModel):
    """What may be changed in a job: its timing, what it asks the Agent to do, and what it may use."""

    model_config = ConfigDict(extra="forbid")

    schedule: str | None = Field(default=None, max_length=100)
    prompt: str | None = Field(default=None, max_length=MAX_PROMPT_LENGTH)
    # The IANA zone a cron schedule runs in. Only OpenClaw keeps one per job; Hermes refuses it.
    timezone: str | None = Field(default=None, max_length=64)
    # Skills attached to a Hermes job, replacing those it has; OpenClaw refuses them.
    skills: list[SkillName] | None = Field(default=None, max_length=MAX_JOB_SKILLS)
    # The tools an OpenClaw job is limited to, or "all" for every tool; Hermes refuses them.
    tools: Literal["all"] | Annotated[list[ToolName], Field(min_length=1, max_length=MAX_JOB_TOOLS)] | None = None

    @field_validator("schedule", "prompt")
    @classmethod
    def _stripped(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not value.strip():
            raise ValueError("must not be blank")
        return value.strip()

    @field_validator("schedule")
    @classmethod
    def _a_schedule(cls, value: str | None) -> str | None:
        if value is not None and not valid_schedule(value):
            raise ValueError("must be `every <n>m|h|d` or a five-field cron expression")
        return value

    @field_validator("timezone")
    @classmethod
    def _a_timezone(cls, value: str | None) -> str | None:
        # The shape of an IANA name only: browsers send older names (Asia/Calcutta) that the
        # API image's zone database may lack, and the runtime that keeps the zone judges it.
        if value is not None and not _ZONE.fullmatch(value):
            raise ValueError("must be an IANA timezone such as Europe/Berlin")
        return value

    @model_validator(mode="after")
    def _something(self) -> ScheduleEdit:
        if all(value is None for value in (self.schedule, self.prompt, self.skills, self.tools)):
            raise ValueError("give a schedule, prompt, skills or tools")
        if self.timezone is not None and (self.schedule is None or _EVERY.fullmatch(self.schedule)):
            raise ValueError("a timezone goes with a cron schedule")
        return self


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
    # What the job asks the Agent to do; None for a job that runs no prompt.
    prompt: str | None = Field(default=None, max_length=MAX_LISTED_PROMPT)
    # Skills attached to a Hermes job; the tools an OpenClaw job is limited to, None for every tool.
    skills: list[Annotated[str, Field(max_length=100)]] | None = Field(default=None, max_length=500)
    tools: list[Annotated[str, Field(max_length=100)]] | None = Field(default=None, max_length=500)
    # An OpenClaw job whose command skips the approval check, on an Agent that uses it: it stays paused.
    needs_approvals_off: bool = False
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
    prompt: str | None
    skills: list[str] | None
    tools: list[str] | None
    needs_approvals_off: bool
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


class AgentSkillRead(PydanticBaseModel):
    """A skill installed for a Hermes Agent, which one of its jobs can attach."""

    model_config = ConfigDict(extra="ignore")

    name: SkillName
    description: str = Field(default="", max_length=2_000)
    category: str = Field(default="", max_length=100)


class AgentSkillsRead(PydanticBaseModel):
    skills: list[AgentSkillRead] = Field(default_factory=list, max_length=1_000)


class AgentToolRead(PydanticBaseModel):
    """A tool in an OpenClaw Agent's catalog, which one of its jobs can be limited to."""

    model_config = ConfigDict(extra="ignore")

    name: ToolName
    description: str = Field(default="", max_length=2_000)
    group: str = Field(default="", max_length=200)


class AgentToolsRead(PydanticBaseModel):
    tools: list[AgentToolRead] = Field(default_factory=list, max_length=1_000)
