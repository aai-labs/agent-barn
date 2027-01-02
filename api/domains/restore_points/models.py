import enum
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from pydantic import BaseModel as PydanticBaseModel
from pydantic import ConfigDict, Field
from sqlmodel import Field as SqlField

from api.domains.agents.models import (
    AgentTemplateSelection,
    AgentType,
    CommandApprovalMode,
    RestorePointOrigin,
    RestorePointStatus,
    SkillVersionPin,
)
from api.infrastructure.postgres.models import BaseModel
from api.infrastructure.shared.models import PaginatedItems

CONFIG_MANIFEST_VERSION = 3
OLDEST_REPLAYABLE_MANIFEST_VERSION = 2
OPENCLAW_APPROVAL_MANIFEST_VERSION = 3

TERMINAL_STATUSES = (RestorePointStatus.READY, RestorePointStatus.FAILED)


@dataclass(frozen=True)
class ContentMeasurement:
    """What an Agent's files took when a capture last measured them, and when."""

    content_bytes: int
    measured_at: datetime | None


NON_TERMINAL_STATUSES = (
    RestorePointStatus.PENDING,
    RestorePointStatus.CAPTURING,
    RestorePointStatus.RESTORING,
    RestorePointStatus.DELETING,
)
ACTIVE_CAPTURE_STATUSES = (RestorePointStatus.PENDING, RestorePointStatus.CAPTURING)
# DELETING is left out: retention removing a restore point touches only that restore
# point's own volume, never the Agent's.
AGENT_VOLUME_BUSY_STATUSES = (*ACTIVE_CAPTURE_STATUSES, RestorePointStatus.RESTORING)

# Backups taken before an update or a restore. They share the manual limit with the
# restore points users take, and are the ones removed when that limit is passed.
AUTOMATIC_BACKUP_ORIGINS = (
    RestorePointOrigin.PRE_UPGRADE,
    RestorePointOrigin.PRE_RESTORE,
    RestorePointOrigin.PRE_STORAGE_MOVE,
)
MANUAL_GROUP_ORIGINS = (RestorePointOrigin.MANUAL, *AUTOMATIC_BACKUP_ORIGINS)


class RestorePointBucket(BaseModel, table=True):
    """An Agent's restore-point bucket in Garage, and the API's own key for it.

    No foreign keys: this row is the bucket's deletion journal and has to outlive
    the Agent, so a bucket left behind by a deleted Agent can still be emptied and
    removed.
    """

    __tablename__: str = "restore_point_bucket"
    __table_args__ = (
        sa.CheckConstraint("state IN ('PENDING','READY','DELETING','DELETED')", name="ck_restore_point_bucket_state"),
    )
    organization_id: UUID = SqlField(index=True)
    agent_id: UUID = SqlField(unique=True)
    name: str = SqlField(unique=True)
    access_key: str = SqlField(unique=True)
    secret_key_encrypted: str
    provider_id: str | None = SqlField(default=None, unique=True)
    state: str = "PENDING"
    attempts: int = 0
    retry_at: datetime = SqlField(sa_column=sa.Column(sa.DateTime(timezone=True), nullable=False, index=True))
    last_error: str | None = None


class RestorePointSkill(PydanticBaseModel):
    model_config = ConfigDict(extra="forbid")

    skill_id: UUID
    name: str
    pinned_version: int


class RestorePointConfigManifest(PydanticBaseModel):
    """Display-only record of an Agent's pins at capture time.

    Never holds credentials: the archive is stored apart from this record, and Agent
    Secrets stay in their own encrypted columns.
    """

    model_config = ConfigDict(extra="forbid")

    version: int = CONFIG_MANIFEST_VERSION
    agent_type: str
    template_key: str = ""
    template_version: int = 0
    # How the pin was made, in the vocabulary select_agent_template accepts, so a
    # replay can hand it straight back rather than guessing which of the two
    # shared sources — platform or organization — this version came from.
    template_selection_type: str = ""
    override_version: int | None = None
    model: str = ""
    effective_model: str = ""
    approval_mode: str = ""
    verbose_mode: bool = False
    # None is both "follows the platform default" and "recorded before this field
    # existed"; selection_from_manifest tells them apart by the key's presence.
    max_turns: int | None = None
    skills: list[RestorePointSkill] = Field(default_factory=list)


class AgentRestorePointCreate(PydanticBaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str | None = Field(default=None, max_length=120)


class AgentRestorePointRestore(PydanticBaseModel):
    model_config = ConfigDict(extra="forbid")

    # Checked before the Job starts, and applied by the client once the volume is
    # back. Refusing up front is the point: a configuration that cannot be applied
    # must not cost the Agent its files first.
    reapply_configuration: bool = False
    skip_backup: bool = False


def selection_from_manifest(
    manifest: dict[str, Any],
    expected_agent_updated_at: datetime,
) -> AgentTemplateSelection | None:
    """The recorded configuration as a selection, or None if it cannot be replayed.

    Built here rather than by the client so the check that runs before a restore and
    the write that runs after it are reading the same record the same way.
    """
    parsed = RestorePointConfigManifest.model_validate(manifest)
    if parsed.version < OLDEST_REPLAYABLE_MANIFEST_VERSION or not parsed.template_selection_type:
        return None

    skill_ids = [skill.skill_id for skill in parsed.skills]
    skill_versions = [SkillVersionPin(skill_id=skill.skill_id, version=skill.pinned_version) for skill in parsed.skills]
    approval_mode = CommandApprovalMode(parsed.approval_mode) if parsed.approval_mode else None
    if parsed.agent_type == AgentType.OPENCLAW and parsed.version < OPENCLAW_APPROVAL_MANIFEST_VERSION:
        approval_mode = CommandApprovalMode.OFF
    if parsed.template_selection_type == "override":
        selection = AgentTemplateSelection(
            selection_type="override",
            override_version=parsed.override_version or parsed.template_version,
            expected_agent_updated_at=expected_agent_updated_at,
            skill_ids=skill_ids,
            skill_versions=skill_versions,
            model=parsed.model or None,
            approval_mode=approval_mode,
            verbose_mode=parsed.verbose_mode,
        )
    elif parsed.template_selection_type in ("platform", "organization"):
        selection = AgentTemplateSelection(
            selection_type=parsed.template_selection_type,
            template_key=parsed.template_key,
            template_version=parsed.template_version,
            expected_agent_updated_at=expected_agent_updated_at,
            skill_ids=skill_ids,
            skill_versions=skill_versions,
            model=parsed.model or None,
            approval_mode=approval_mode,
            verbose_mode=parsed.verbose_mode,
        )
    else:
        return None
    # A manifest written before the turn limit existed says nothing about it, and
    # replaying it must not reset a limit the Agent has since been given. Only a
    # recorded key marks the field as set, which is what the selection acts on.
    if "max_turns" in manifest:
        selection = selection.model_copy(update={"max_turns": parsed.max_turns})
    return selection


class AgentRestorePointRead(PydanticBaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    agent_id: UUID
    label: str | None
    status: RestorePointStatus
    origin: RestorePointOrigin
    agent_type: str
    archive_bytes: int | None
    file_count: int | None
    changed_file_count: int | None
    skipped_file_count: int | None
    content_bytes: int | None = None
    # Whether its files fit the storage the Agent has now; None when either is unknown. One
    # that does not, as after a move to a smaller size, cannot be restored until it has more.
    fits_storage: bool | None = None
    failure_reason: str | None
    # True while a confirmed restore still owes the Agent its recorded configuration.
    reapply_configuration: bool = False
    # Set when the volume came back but the configuration did not.
    configuration_error: str | None = None
    config_manifest: dict[str, Any]
    created_at: datetime
    captured_at: datetime | None


@dataclass
class AgentRestorePointList(PaginatedItems[AgentRestorePointRead]):
    """The page, plus what the caller needs to decide whether capture is offered.

    ``total`` counts every row an Agent has, including scheduled snapshots and
    failed captures. ``manual_count`` counts only the ones a user took, which is
    what ``cap`` refuses a capture on, so a client cannot derive its remaining
    headroom from the page alone.
    """

    cap: int
    manual_count: int
    scheduled_cap: int
    # 0 when scheduled snapshots are off.
    schedule_interval_minutes: int


class StorageRefusal(str, enum.Enum):
    """Why restore point storage refuses an Agent's next capture into Garage."""

    # No Garage S3 endpoint or admin endpoint is set.
    NOT_CONFIGURED = "not_configured"
    # Garage could not be asked for its free space.
    UNAVAILABLE = "unavailable"
    # The Agent's archives in Garage are at `RESTORE_POINT_MAX_BYTES_PER_AGENT`.
    AGENT_FULL = "agent_full"
    # Garage would keep less than `RESTORE_POINT_GARAGE_MIN_FREE_BYTES` free.
    GARAGE_FULL = "garage_full"


@dataclass(frozen=True)
class ScheduledBackupFailures:
    """An Agent's scheduled backups that failed within a window: how many, and the latest."""

    agent_id: UUID
    failures: int
    last_failed_at: datetime
    # As on `OverdueScheduledBackup`.
    storage_refusal: StorageRefusal | None = None


@dataclass(frozen=True)
class HeldUpScheduledBackup:
    """A running Agent whose scheduled backup is due and would be refused for storage now."""

    agent_id: UUID
    # Its newest successful scheduled backup. None when it never had one.
    last_backup_at: datetime | None
    storage_refusal: StorageRefusal


@dataclass(frozen=True)
class OverdueScheduledBackup:
    """A running Agent with no successful scheduled backup for longer than the schedule allows."""

    agent_id: UUID
    # Its newest successful scheduled backup. None when it never had one.
    last_backup_at: datetime | None
    # Why the schedule's next capture of it would be refused now. None when it would not be,
    # or when new archives go to volumes.
    storage_refusal: StorageRefusal | None = None


@dataclass(frozen=True)
class ScheduledBackupHealth:
    """Whether scheduled backups are working, for the environment health page."""

    # Minutes between an Agent's scheduled backups. 0 when they are switched off.
    interval_minutes: int
    failures: list[ScheduledBackupFailures]
    overdue: list[OverdueScheduledBackup]
    # Neither failing nor overdue yet, but refused. Longest without a backup first.
    held_up: list[HeldUpScheduledBackup] = field(default_factory=list)


@dataclass(frozen=True)
class RestorePointStorageHealth:
    """Where new archives go and what Garage holds of them, for the environment health page."""

    # `pvc` (a volume each) or `garage` (the Agent's bucket).
    storage: str
    # Archives in Garage and their bytes, as the rows know them.
    garage_archives: int
    garage_archive_bytes: int
    # Captures into Garage are refused once it would keep less than this free.
    garage_min_free_bytes: int
    # Moving restore points off their volumes: whether it runs, how many are still on a
    # volume, being moved, stopped after their last allowed attempt, and moved but still
    # holding their old volume for the grace period.
    transfer_enabled: bool = False
    on_volumes: int = 0
    moving: int = 0
    transfers_stopped: int = 0
    volumes_kept: int = 0
