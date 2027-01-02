import enum
import json
import logging
import re
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid7

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import HTTPException, status
from injector import inject, singleton
from kubernetes.client import V1Job
from kubernetes.utils import parse_quantity
from sqlalchemy.exc import IntegrityError

from api.core.config import Config
from api.domains.agent_storage_sizes.lookup import AgentStorageSizeLookupService
from api.domains.agents.authorization import AgentAuthorization
from api.domains.agents.builders.restore_point import (
    COMPONENT_LABEL,
    COMPONENT_LABEL_KEY,
    GarageAccess,
    JobCredentials,
    build_capture_job,
    build_job_secret,
    build_restore_job,
    build_restore_point_pvc,
    build_transfer_job,
    capture_job_name,
    job_secret_name,
    restore_job_name,
    restore_point_resource_name,
    transfer_job_name,
)
from api.domains.agents.error_messages import friendly_k8s_error
from api.domains.agents.exceptions import refuse_during_storage_move, refuse_on_bot
from api.domains.agents.models import (
    Agent,
    AgentRestorePoint,
    AgentStatus,
    RestorePointArchiveFormat,
    RestorePointOrigin,
    RestorePointStatus,
    RestorePointStorage,
    managed_update_in_flight,
    storage_move_unfinished,
)
from api.domains.agents.override_repository import AgentOverrideRepository
from api.domains.agents.provisioning_errors import AgentProvisioningOperation
from api.domains.agents.repository import AgentRepository
from api.domains.agents.restore_point_job import (
    ENV_BACKUP,
    ENV_BACKUP_OBJECT,
    EXIT_BACKUP_FAILED,
    EXIT_RESTORE_FAILED,
    EXIT_RESTORE_TOO_LARGE,
)
from api.domains.agents.selection import SelectionValidator
from api.domains.auth.models import CurrentUserContext
from api.domains.events import ActorIdentity, ActorIdentityType
from api.domains.events.catalog import (
    AGENT_RESTORE_POINT_CREATED,
    AGENT_RESTORE_POINT_DELETED,
    AGENT_RESTORE_POINT_RESTORED,
)
from api.domains.events.dispatch import EventDeliveryDispatcher, resolve_actor_identity
from api.domains.rbac.catalog import PermissionKey
from api.domains.restore_points.buckets import RestorePointBucketRepository
from api.domains.restore_points.capacity import GarageCapacity, estimate_archive_bytes
from api.domains.restore_points.constants import (
    RESTORE_POINT_ARCHIVE_MARGIN_BYTES,
    RESTORE_POINT_ARCHIVE_MARGIN_PERCENT,
    RESTORE_POINT_ARCHIVE_ROUNDING_BYTES,
    RESTORE_POINT_COPY_LOST_DETAIL,
    RESTORE_POINT_POD_TERMINATION_POLL_SECONDS,
    RESTORE_POINT_POD_TERMINATION_TIMEOUT_SECONDS,
    RESTORE_POINT_RECONCILIATION_PENDING_GRACE_SECONDS,
)
from api.domains.restore_points.garage import RestorePointBuckets, archive_object_key, transferred_object_key
from api.domains.restore_points.models import (
    ACTIVE_CAPTURE_STATUSES,
    AUTOMATIC_BACKUP_ORIGINS,
    MANUAL_GROUP_ORIGINS,
    NON_TERMINAL_STATUSES,
    TERMINAL_STATUSES,
    AgentRestorePointCreate,
    AgentRestorePointList,
    AgentRestorePointRead,
    AgentRestorePointRestore,
    ContentMeasurement,
    HeldUpScheduledBackup,
    RestorePointBucket,
    RestorePointConfigManifest,
    RestorePointSkill,
    RestorePointStorageHealth,
    ScheduledBackupHealth,
    StorageRefusal,
    selection_from_manifest,
)
from api.domains.restore_points.repository import RestorePointRepository
from api.domains.skills.repository import SkillRepository
from api.domains.templates.repository import TemplateRepository
from api.infrastructure.kubernetes import KubernetesClient
from api.infrastructure.s3.provisioner import GarageDiskSpace
from api.infrastructure.s3.restore_points import RestorePointObjects
from api.infrastructure.shared.models import Pagination

logger = logging.getLogger(__name__)

_MAX_FAILURE_REASON = 500

CAPTURE_TIMEOUT_SETTING = "RESTORE_POINT_CAPTURE_TIMEOUT_SECONDS"
RESTORE_TIMEOUT_SETTING = "RESTORE_POINT_RESTORE_TIMEOUT_SECONDS"

NOTHING_TO_CAPTURE_DETAIL = "This Agent has never run, so there is nothing to capture."
AGENT_RUNNING_DETAIL = "Stop the Agent before capturing a restore point."
AGENT_RUNNING_RESTORE_DETAIL = "Stop the Agent before restoring a restore point."
CAPTURE_IN_FLIGHT_DETAIL = "A restore point operation is already in progress for this Agent."
NOT_READY_DETAIL = "Only a ready restore point can be restored."
DELETE_IN_FLIGHT_DETAIL = "This restore point is still being worked on. Wait for it to finish, then delete it."
PRE_RESTORE_LABEL = "Automatic backup before restore"
NOT_REPLAYABLE_DETAIL = "This restore point predates the recorded configuration, so there is nothing to re-apply."
STILL_SHUTTING_DOWN_DETAIL = "The Agent is still shutting down. Try again in a moment."
MANAGED_UPDATE_IN_FLIGHT_DETAIL = "A managed update is in progress for this Agent. Wait for it to finish."
SCHEDULED_LABEL = "Scheduled snapshot"
STORAGE_MOVE_LABEL = "Automatic backup before storage change"
SCHEDULED_DID_NOT_RUN_DETAIL = (
    "The scheduled snapshot did not finish in time. The Agent may have stopped before it could run, "
    f"or its files need longer to archive: raise {CAPTURE_TIMEOUT_SETTING}."
)
SYSTEM_ACTOR_DISPLAY = "Agent Barn"
RESTORE_POINT_TOO_LARGE = "RESTORE_POINT_TOO_LARGE"
NOT_TAKEN_TOO_LARGE_DETAIL = "Not taken: the restore it was for did not fit the Agent's storage, so nothing changed."


class RestorePointTooLarge(HTTPException):
    """A restore point whose files take more than the storage the Agent has now, as after a move
    to a smaller size. Refused before anything changes; it fits again once the Agent has more."""

    def __init__(self, content_bytes: int, provisioned_storage_bytes: int) -> None:
        super().__init__(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": RESTORE_POINT_TOO_LARGE,
                "message": (
                    "This restore point holds more than this agent's storage does now. "
                    "Give the agent more storage to restore it."
                ),
                "content_bytes": content_bytes,
                "provisioned_storage_bytes": provisioned_storage_bytes,
            },
        )


def fits_storage(content_bytes: int | None, provisioned_storage_bytes: int | None) -> bool | None:
    """Whether a restore point's files fit the size the Agent's storage asks for; None when either
    is unknown. What the file system keeps for itself is left to the restore Job, which reads the
    real volume: storage formatted without a root reserve, or grown since, holds more than an
    estimate from the size would allow."""
    if content_bytes is None or provisioned_storage_bytes is None:
        return None
    return content_bytes <= provisioned_storage_bytes


STORAGE_NOT_CONFIGURED_DETAIL = (
    "Restore points are stored in Garage, which is not configured here (ARTIFACT_S3_ENDPOINT_URL)."
)
STORAGE_UNAVAILABLE_DETAIL = "Restore point storage is unavailable right now. Try again in a few minutes."
AGENT_STORAGE_FULL_DETAIL = (
    "This Agent's restore points have reached their storage limit. Delete older restore points first."
)
GARAGE_FULL_DETAIL = (
    "Restore point storage is too full for another restore point of this Agent. Delete older restore points, "
    "or ask a platform administrator to add storage."
)
ARCHIVE_NOT_STORED_DETAIL = "The capture finished, but its archive was not stored."
MOVING_DETAIL = "This restore point is being moved to new storage. Try again in a minute."
TRANSFER_JOB_GONE_DETAIL = "The transfer Job is no longer in the cluster."
TRANSFER_NOT_CONFIRMED_DETAIL = "The transfer finished, but its copy in Garage could not be confirmed."
TRANSFER_SIZE_DETAIL = "The archive on the volume is not the size its capture recorded, so it was not moved."
TRANSFER_TIMEOUT_DETAIL = (
    f"The transfer did not finish within its time limit. Raise {CAPTURE_TIMEOUT_SETTING} for large archives."
)
# A transfer's Job is created right after its row is claimed; until then, no Job is no news.
_TRANSFER_START_GRACE = timedelta(minutes=2)
# A Job's Garage key outlives the Job's own deadline by this much, for scheduling and start-up.
_JOB_KEY_GRACE = timedelta(minutes=15)


class RestorePointStorageRefused(HTTPException):
    """Restore point storage can't take another archive right now."""


@dataclass(frozen=True)
class _GarageCapture:
    """A capture into Garage that may go ahead, and the most its archive may take."""

    bucket: RestorePointBucket
    max_archive_bytes: int
    limited_by_agent: bool


def _display(context: CurrentUserContext) -> str:
    return context.user.full_name or context.user.email


def _selection_type(agent: Agent) -> str:
    """The pin's origin as ``select_agent_template`` names it.

    The display pin type collapses platform and organization templates into
    "shared", which is enough to render but not enough to re-apply.
    """
    if agent.platform_template_id is not None:
        return "platform"
    if agent.agent_template_id is not None:
        return "organization"
    if agent.agent_template_override_version_id is not None:
        return "override"
    return ""


class _RestoreOutcome(str, enum.Enum):
    BACKUP_FAILED = "BACKUP_FAILED"
    EXTRACTION_FAILED = "EXTRACTION_FAILED"
    # The archive would not fit the Agent's volume; refused before the safety copy or the wipe.
    TOO_LARGE = "TOO_LARGE"
    UNKNOWN = "UNKNOWN"


def _manifest_from_line(line: str) -> dict | None:
    line = line.strip()
    if not line.startswith("{"):
        return None
    try:
        parsed = json.loads(line)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _parse_manifest(logs: str) -> dict:
    for line in reversed(logs.splitlines()):
        manifest = _manifest_from_line(line)
        if manifest is not None:
            return manifest
    return {}


def _without_module_path(line: str) -> str:
    return re.sub(r"^(?:\w+\.)+(?=\w*(?:Error|Exception):)", "", line)


def _deadline_exceeded(job: V1Job) -> bool:
    conditions = job.status.conditions if job.status is not None else None
    return any(c.type == "Failed" and c.status == "True" and c.reason == "DeadlineExceeded" for c in conditions or [])


def _pvc_name(row: AgentRestorePoint) -> str:
    """The volume of a restore point stored on a PVC. Every PVC row has one."""
    if row.pvc_name is None:
        raise ValueError(f"Restore point {row.id} has no volume")
    return row.pvc_name


def _mounted_claims(job: V1Job) -> set[str]:
    template = job.spec.template if job.spec is not None else None
    volumes = template.spec.volumes if template is not None and template.spec is not None else None
    return {v.persistent_volume_claim.claim_name for v in volumes or [] if v.persistent_volume_claim is not None}


def _failed(job: V1Job) -> bool:
    """Whether the Job has given up, read from its Failed condition. Its count of failed pods is
    already 1 while a capture's second try starts, so the count alone does not say so."""
    conditions = job.status.conditions if job.status is not None else None
    return any(c.type == "Failed" and c.status == "True" for c in conditions or [])


def _finished(job: V1Job) -> bool:
    """Whether the Job has ended, read from its Complete or Failed condition. A Job between
    retries has neither, so it counts as running."""
    conditions = job.status.conditions if job.status is not None else None
    return any(c.type in ("Complete", "Failed") and c.status == "True" for c in conditions or [])


def _ran_safety_copy(job: V1Job) -> bool:
    """Whether this restore Job copied the volume aside before wiping it.

    Read from the Job itself, because a managed-update rollback restores without
    one. A Job whose spec cannot be read counts as having none, which is the
    side that destroys nothing.
    """
    template = job.spec.template if job.spec is not None else None
    containers = template.spec.containers if template is not None and template.spec is not None else None
    return any(
        env.name in (ENV_BACKUP, ENV_BACKUP_OBJECT) for container in containers or [] for env in container.env or []
    )


# Missed turns before a running Agent's scheduled backup counts as overdue.
SCHEDULED_BACKUP_OVERDUE_INTERVALS = 2

MIB = 1024**2


def archive_volume_bytes(storage_bytes: int) -> int:
    """A backup volume for this much Agent storage: it, a tenth more and 512MiB, rounded up to
    256MiB. See `RESTORE_POINT_ARCHIVE_MARGIN_PERCENT`."""
    wanted = storage_bytes + storage_bytes * RESTORE_POINT_ARCHIVE_MARGIN_PERCENT // 100
    wanted += RESTORE_POINT_ARCHIVE_MARGIN_BYTES
    return -(-wanted // RESTORE_POINT_ARCHIVE_ROUNDING_BYTES) * RESTORE_POINT_ARCHIVE_ROUNDING_BYTES


class TransferOutcome(str, enum.Enum):
    RUNNING = "running"
    MOVED = "moved"
    FAILED = "failed"
    # Another pass settled it first, so there was nothing left to record or clean up.
    SETTLED_ELSEWHERE = "settled_elsewhere"


@inject
@singleton
@dataclass
class RestorePointService:
    config: Config
    repository: RestorePointRepository
    agent_repository: AgentRepository
    agent_authorization: AgentAuthorization
    template_repository: TemplateRepository
    skill_repository: SkillRepository
    override_repository: AgentOverrideRepository
    selection: SelectionValidator
    k8s: KubernetesClient
    event_delivery_dispatcher: EventDeliveryDispatcher
    agent_storage_sizes: AgentStorageSizeLookupService
    buckets: RestorePointBuckets
    bucket_repository: RestorePointBucketRepository
    capacity: GarageCapacity

    def scheduled_backup_health(self, now: datetime, *, failure_window: timedelta) -> ScheduledBackupHealth:
        """Scheduled backups that failed within `failure_window`, and running Agents left without one.

        An Agent is overdue once its newest successful scheduled backup is older than
        `SCHEDULED_BACKUP_OVERDUE_INTERVALS` intervals: one missed turn can be a busy schedule,
        two is a backup that is not happening. A turn missed because storage refuses it is
        no busy schedule, so an Agent due one that would be refused is held up at once. For
        Platform Administrators: nothing here is scoped to a Membership, and only ids, counts,
        times and a fixed reason are returned.
        """
        interval = self.config.restore_point_schedule_interval_minutes
        if interval == 0:
            return ScheduledBackupHealth(interval_minutes=0, failures=[], overdue=[])
        overdue_before = now - timedelta(minutes=interval * SCHEDULED_BACKUP_OVERDUE_INTERVALS)
        overdue = self.repository.find_overdue_scheduled_backups(last_ready_before=overdue_before)
        failures = self.repository.find_scheduled_failures_since(now - failure_window)
        if not self.scheduled_backups_use_garage:
            return ScheduledBackupHealth(interval_minutes=interval, failures=failures, overdue=overdue)
        # The schedule's own rule for whose turn it is, so an Agent waiting for no more than
        # its turn is asked about too, and shown only when that turn would be refused.
        due = self.repository.find_agent_ids_due_a_snapshot(last_taken_before=now - timedelta(minutes=interval))
        listed = {row.agent_id for row in failures} | {row.agent_id for row in overdue}
        refusals = self._storage_refusals(list(listed.union(due)))
        held_up = [agent_id for agent_id in due if agent_id not in listed and agent_id in refusals]
        last_backup_at = self.repository.last_scheduled_backup_at_for_agents(held_up)
        return ScheduledBackupHealth(
            interval_minutes=interval,
            failures=[replace(row, storage_refusal=refusals.get(row.agent_id)) for row in failures],
            overdue=[replace(row, storage_refusal=refusals.get(row.agent_id)) for row in overdue],
            held_up=[
                HeldUpScheduledBackup(agent_id, last_backup_at.get(agent_id), refusals[agent_id])
                for agent_id in held_up
            ],
        )

    @property
    def scheduled_backups_use_garage(self) -> bool:
        """Whether scheduled backups run and go to Garage, so whether their health depends on it."""
        return self.config.restore_point_storage == "garage" and self.config.restore_point_schedule_interval_minutes > 0

    @property
    def _garage_configured(self) -> bool:
        return bool(self.config.artifact_s3_endpoint_url and self.config.artifact_provisioner_url)

    def _storage_refusals(self, agent_ids: list[UUID]) -> dict[UUID, StorageRefusal]:
        """Why the schedule's next capture into Garage of each Agent would be refused, as the
        capacity guard decides it now. Agents whose capture would start are left out. A refused
        snapshot writes no row, so this is how a backup held up by storage shows on the
        environment health page.
        """
        if not agent_ids:
            return {}
        if not self._garage_configured:
            return dict.fromkeys(agent_ids, StorageRefusal.NOT_CONFIGURED)
        stored = self.repository.garage_stored_bytes_for_agents(agent_ids)
        last = self.repository.last_ready_archive_bytes_for_agents(agent_ids)
        reserved = self.repository.garage_reserved_bytes_by_agent()
        total_reserved = sum(reserved.values()) + self.repository.transferring_bytes()
        try:
            refusals = {
                agent_id: self.capacity.allowance(
                    estimate=estimate_archive_bytes(last.get(agent_id)),
                    in_flight=total_reserved - reserved.get(agent_id, 0),
                    agent_stored_bytes=stored.get(agent_id, 0),
                ).refusal
                for agent_id in agent_ids
            }
        except Exception:
            logger.warning("Could not read Garage's free space", exc_info=True)
            return dict.fromkeys(agent_ids, StorageRefusal.UNAVAILABLE)
        return {agent_id: refusal for agent_id, refusal in refusals.items() if refusal is not None}

    def storage_health(self) -> RestorePointStorageHealth:
        """Where new archives go and how much of Garage restore points take. For `require_platform_admin` routes only."""
        archives, archive_bytes = self.repository.garage_totals()
        on_volumes, moving, stopped, kept = self.repository.transfer_totals(
            max_attempts=self.config.restore_point_transfer_max_attempts
        )
        return RestorePointStorageHealth(
            storage=self.config.restore_point_storage,
            garage_archives=archives,
            garage_archive_bytes=archive_bytes,
            garage_min_free_bytes=self.config.restore_point_garage_min_free_bytes,
            transfer_enabled=self.config.restore_point_transfer_enabled,
            on_volumes=on_volumes,
            moving=moving,
            transfers_stopped=stopped,
            volumes_kept=kept,
        )

    def garage_disk_space(self) -> GarageDiskSpace | None:
        """The free space of Garage's fullest node, as the capacity guard reads it. None when
        the API has no Garage admin endpoint. Raises when Garage can't be asked, or could not
        be a moment ago."""
        if not self.config.artifact_provisioner_url:
            return None
        return self.capacity.disk_space()

    def ready_totals_for_platform(self, agent_ids: list[UUID]) -> dict[UUID, tuple[int, int]]:
        """(count, archive bytes) of each Agent's READY restore points. For `require_platform_admin` routes only."""
        return self.repository.ready_totals_for_agents(agent_ids)

    def _event_payload(
        self,
        agent: Agent,
        restore_point: AgentRestorePoint,
        actor_display: str,
        *,
        backup_skipped: bool = False,
    ) -> dict:
        return {
            "organization_id": agent.organization_id,
            "agent_id": agent.id,
            "agent_name": agent.name,
            "restore_point_id": restore_point.id,
            "origin": restore_point.origin,
            "label": restore_point.label,
            "actor_display": actor_display,
            "subject_display": agent.name,
            "backup_skipped": backup_skipped,
        }

    def list_restore_points(
        self,
        agent_id: UUID,
        context: CurrentUserContext,
        pagination: Pagination,
    ) -> AgentRestorePointList:
        scope = self._read_scope(agent_id, context)
        self.reconcile_agent(agent_id)
        page = self.repository.find_by_agent(agent_id, pagination, scope)
        has = self._provisioned_storage_bytes(agent_id)
        return AgentRestorePointList(
            page=page.page,
            page_size=page.page_size,
            total=page.total,
            items=[
                item.model_copy(update={"fits_storage": fits_storage(item.content_bytes, has)}) for item in page.items
            ],
            cap=self.config.restore_point_max_per_agent,
            manual_count=self.repository.count_manual_for_agent(agent_id),
            scheduled_cap=self.config.restore_point_scheduled_max_per_agent,
            schedule_interval_minutes=self.config.restore_point_schedule_interval_minutes,
        )

    def reconcile_agent(self, agent_id: UUID) -> None:
        """Resolve non-terminal rows from live Job status.

        Never raises: a reconciliation failure must not fail the read that
        triggered it, so callers still serve the last known status.
        """
        try:
            rows = self.repository.find_non_terminal_for_agent(agent_id)
        except Exception:
            logger.warning("Could not load restore points to reconcile for agent %s", agent_id, exc_info=True)
            return

        for row in rows:
            try:
                self._reconcile_row(row)
            except Exception:
                logger.warning("Could not reconcile restore point %s", row.id, exc_info=True)

        # Separate pass, and driven by the stored intent rather than by what just
        # happened above: a replay owed by an earlier read — or by a process that
        # stopped before writing it — is still found here.
        try:
            owed = self.repository.find_owing_replay_for_agent(agent_id)
        except Exception:
            logger.warning("Could not load pending configuration replays for agent %s", agent_id, exc_info=True)
            return

        for row in owed:
            try:
                self._apply_recorded_configuration_after_restore(row)
            except Exception:
                logger.warning("Could not re-apply the recorded configuration for %s", row.id, exc_info=True)

    def reconcile_row(self, row: AgentRestorePoint, *, respect_grace: bool = True) -> None:
        self._reconcile_row(row, respect_grace=respect_grace)

    def wait_until_terminal(
        self,
        agent_id: UUID,
        restore_point_id: UUID,
        *,
        timeout_seconds: int,
        poll_seconds: int = 5,
        on_poll: Callable[[], None] | None = None,
    ) -> AgentRestorePoint:
        """Block until one restore point row resolves to READY or FAILED.

        Drives `reconcile_agent` on every poll — that is what advances a row
        whose Job has finished but which nobody has read yet. A FAILED row is
        returned, not raised: the caller decides what a failed capture means
        for the operation it was backing. `on_poll` runs on every poll, so a
        long wait can show it is still alive.
        """
        deadline = time.monotonic() + timeout_seconds
        while True:
            if on_poll is not None:
                on_poll()
            self.reconcile_agent(agent_id)
            row = self.repository.get_by_id(restore_point_id)
            if row is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Restore point {restore_point_id} not found",
                )
            if row.status in TERMINAL_STATUSES:
                return row
            if time.monotonic() >= deadline:
                raise HTTPException(
                    status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                    detail=(f"Restore point {restore_point_id} did not finish within {timeout_seconds} seconds"),
                )
            time.sleep(poll_seconds)

    def apply_owed_replay(self, row: AgentRestorePoint) -> None:
        self._apply_recorded_configuration_after_restore(row)

    def _reconcile_row(self, row: AgentRestorePoint, *, respect_grace: bool = True) -> None:
        namespace = self.config.k8s_namespace
        if row.status in TERMINAL_STATUSES:
            # The reconciler also claims terminal rows that still owe a configuration
            # replay. There is no Job left to read — mark_ready and mark_restored clear
            # job_name — so resolving one would fail a healthy row and release the
            # archive it is still holding.
            return

        if row.status == RestorePointStatus.DELETING:
            self._finish_interrupted_prune(row, respect_grace)
            return

        if not row.job_name:
            self._resolve_untracked(row, "The restore point has no job to track.", respect_grace)
            return

        job = self.k8s.get_job(row.job_name, namespace)
        if job is None:
            # Within the grace the Job may be about to be created, with the key it was issued.
            if self._resolve_untracked(
                row, "The job that was running this operation is no longer available.", respect_grace
            ):
                self._revoke_job_key(row, row.job_name)
            return

        status_block = job.status
        if status_block is None:
            return

        if status_block.succeeded:
            if row.status == RestorePointStatus.RESTORING:
                # The configuration is not written here. The intent stays on the row
                # and is picked up below, so work is never lost between the two.
                self.repository.mark_restored(row.id)
            else:
                self._succeed(row)
            self._revoke_job_key(row, row.job_name)
            return

        if _failed(job):
            self._resolve_failure(row, job, namespace)
            self._revoke_job_key(row, row.job_name)
            return

        if row.status == RestorePointStatus.PENDING and status_block.active:
            self.repository.update_status(
                row.id, RestorePointStatus.CAPTURING, from_statuses=(RestorePointStatus.PENDING,)
            )

    def _resolve_untracked(self, row: AgentRestorePoint, reason: str, respect_grace: bool = True) -> bool:
        """Resolve a row with no Job to read — but only once it has had time to get one.
        False while it still has time.

        A row is committed before its Job is created, so a read landing in that
        window would otherwise fail a healthy operation. Past the grace window a
        missing Job is genuine. A restore target keeps its volume; a capture
        releases the one it never finished writing. The target of a restore the
        user ran without a backup stays restorable, since nothing else can undo it.
        """
        grace = timedelta(seconds=RESTORE_POINT_RECONCILIATION_PENDING_GRACE_SECONDS)
        if respect_grace and row.updated_at > datetime.now(UTC) - grace:
            return False
        if row.status == RestorePointStatus.RESTORING and row.backup_skipped_by_user:
            if row.reapply_configuration:
                self.repository.mark_configuration_failed(
                    row.id, "Nothing says the restore finished, so the recorded configuration was not applied."
                )
            self.repository.mark_restore_retryable(row.id, reason[:_MAX_FAILURE_REASON])
        elif row.status == RestorePointStatus.RESTORING:
            self._fail(row, reason)
        else:
            self._fail_capture(row, reason)
        return True

    def _resolve_failure(self, row: AgentRestorePoint, job: V1Job, namespace: str) -> None:
        """Split a failed Job across the rows it serves, destroying nothing on doubt.

        A capture's volume holds no usable archive and is always released. A
        restore is judged by which phase failed: if the safety net never finished,
        the Agent volume was never touched; if it did, the backup is the recovery
        path. When the phase cannot be established the backup volume is kept.
        """
        reason = self._failure_reason(row, job, namespace)
        is_restore = row.status == RestorePointStatus.RESTORING or row.origin == RestorePointOrigin.PRE_RESTORE
        if not is_restore:
            self._fail_capture(row, reason)
            return

        outcome = self._restore_outcome(job, row.job_name or "", namespace)
        if row.status == RestorePointStatus.RESTORING:
            # Neither branch replaced the volume, so any configuration owed for this
            # restore is owed no longer. BACKUP_FAILED returns the row to READY
            # because the archive is still good — not because the restore happened.
            if row.reapply_configuration:
                self.repository.mark_configuration_failed(
                    row.id,
                    "The restore did not complete, so the recorded configuration was not applied.",
                )
            if outcome == _RestoreOutcome.BACKUP_FAILED:
                self.repository.mark_restored(row.id)
            elif outcome == _RestoreOutcome.TOO_LARGE:
                self._resolve_too_large(row, reason)
            elif row.backup_skipped_by_user:
                self.repository.mark_restore_retryable(row.id, reason[:_MAX_FAILURE_REASON])
            else:
                self._fail(row, reason)
            return

        if outcome == _RestoreOutcome.EXTRACTION_FAILED:
            self._succeed(row)
        elif outcome == _RestoreOutcome.TOO_LARGE:
            self._fail_capture(row, NOT_TAKEN_TOO_LARGE_DETAIL)
        elif outcome == _RestoreOutcome.BACKUP_FAILED:
            self._fail_capture(row, reason)
        else:
            self._fail(row, reason)

    def _resolve_too_large(self, row: AgentRestorePoint, reason: str) -> None:
        """A restore its Job refused because the files would not fit: nothing changed, so the
        restore point can be used again once the Agent has more storage, and says why.

        A storage move, and a managed update's rollback, read a ready backup as a restore that
        succeeded, so while either is under way the row fails instead: the move recovers from
        it, and the rollback fails rather than start the Agent on files never restored.
        """
        agent = self.agent_repository.get_by_id(row.agent_id)
        if agent is not None and (storage_move_unfinished(agent) or managed_update_in_flight(agent)):
            self._fail(row, reason)
        else:
            self.repository.mark_restore_retryable(row.id, reason[:_MAX_FAILURE_REASON])

    def _restore_outcome(self, job: V1Job, job_name: str, namespace: str) -> _RestoreOutcome:
        if self.k8s.get_pod_name_for_job(job_name, namespace) is None:
            return _RestoreOutcome.UNKNOWN
        exit_code = self.k8s.get_job_exit_code(job_name, namespace)
        if exit_code == EXIT_BACKUP_FAILED:
            return _RestoreOutcome.BACKUP_FAILED
        if exit_code == EXIT_RESTORE_FAILED:
            return _RestoreOutcome.EXTRACTION_FAILED
        if exit_code == EXIT_RESTORE_TOO_LARGE:
            return _RestoreOutcome.TOO_LARGE
        if not _ran_safety_copy(job):
            # The missing manifest below proves the wipe never ran only because
            # the safety copy prints one first. Without that phase nothing runs
            # before the wipe, so a pod killed mid-extraction (OOM, deadline,
            # eviction) looks the same as one that never started.
            return _RestoreOutcome.EXTRACTION_FAILED
        logs = self.k8s.read_job_logs(job_name, namespace)
        if logs is None:
            return _RestoreOutcome.UNKNOWN
        if _parse_manifest(logs):
            return _RestoreOutcome.EXTRACTION_FAILED
        return _RestoreOutcome.BACKUP_FAILED

    def _failure_reason(self, row: AgentRestorePoint, job: V1Job, namespace: str) -> str:
        if _deadline_exceeded(job) and row.origin == RestorePointOrigin.SCHEDULED:
            return SCHEDULED_DID_NOT_RUN_DETAIL
        if _deadline_exceeded(job):
            is_restore = row.status == RestorePointStatus.RESTORING or row.origin == RestorePointOrigin.PRE_RESTORE
            setting = RESTORE_TIMEOUT_SETTING if is_restore else CAPTURE_TIMEOUT_SETTING
            return f"The operation did not finish within its time limit. Raise {setting} for large Agent volumes."
        return self._job_failure_reason(row.job_name or "", namespace)

    def _succeed(self, row: AgentRestorePoint) -> None:
        manifest = self._read_manifest(row)
        archive_bytes = manifest.get("bytes")
        sha256 = None
        if row.storage_backend == RestorePointStorage.GARAGE:
            # The manifest names the object it wrote. Without one (the Job's log is gone)
            # the object itself says whether the archive was stored.
            if manifest.get("object_key") == row.object_key and manifest.get("sha256"):
                sha256 = manifest["sha256"]
            else:
                objects = self._objects_for(row)
                stored = objects.head(row.object_key) if objects is not None and row.object_key else None
                if stored is None:
                    self._fail_capture(row, ARCHIVE_NOT_STORED_DETAIL)
                    return
                archive_bytes = stored.size
        self.repository.mark_ready(
            row.id,
            archive_bytes=archive_bytes,
            file_count=manifest.get("file_count"),
            changed_file_count=manifest.get("changed"),
            skipped_file_count=manifest.get("skipped"),
            content_bytes=manifest.get("content_bytes"),
            archive_sha256=sha256,
            verified=row.storage_backend == RestorePointStorage.GARAGE,
        )

    def _fail(self, row: AgentRestorePoint, reason: str) -> bool:
        return self.repository.mark_failed(row.id, reason[:_MAX_FAILURE_REASON])

    def _fail_capture(self, row: AgentRestorePoint, reason: str) -> None:
        """Fail a capture and release the volume it was writing into.

        A capture that never finished leaves no usable archive, so its destination
        volume is dead weight. A row failing as a *restore target* keeps its
        volume: that archive is intact and is what the retry reads from.

        The volume goes only when this call is the one that failed the row. A
        conditional update that matched nothing means the row was never ours to
        fail, and releasing storage on that basis destroys an archive something
        else still owns.
        """
        if not self._fail(row, reason):
            return
        if row.pvc_name:
            self.k8s.delete_pvc(row.pvc_name, self.config.k8s_namespace)
        self._discard_object(row, strict=False)

    def _objects_for(self, row: AgentRestorePoint) -> RestorePointObjects | None:
        """The API's access to the bucket holding this row's archive, or None once that
        bucket is being removed with its Agent."""
        agent = self.agent_repository.get_by_id(row.agent_id)
        if agent is None:
            return None
        bucket = self.bucket_repository.get(agent.id, agent.organization_id)
        if bucket is None or bucket.state != "READY":
            return None
        return self.buckets.objects(self.bucket_repository.credentials(bucket))

    def _discard_object(self, row: AgentRestorePoint, *, strict: bool) -> None:
        """Delete a row's archive from Garage, with any upload of it left unfinished.

        `strict` raises when Garage can't be reached, so a removal stays DELETING and
        reconciliation retries it. Otherwise a leftover is only logged: an unfinished
        upload expires by the bucket's lifecycle rule. A restore point returned to its
        volume after a move still names its copy in Garage, which goes with it too.
        """
        if not row.object_key:
            return
        try:
            objects = self._objects_for(row)
            if objects is None:
                return
            self._delete_object(objects, row.object_key)
        except Exception:
            if strict:
                raise
            logger.warning("Could not delete the archive of restore point %s", row.id, exc_info=True)

    @staticmethod
    def _delete_object(objects: RestorePointObjects, key: str) -> None:
        for upload in objects.unfinished_uploads():
            if upload.key == key:
                objects.abort(upload)
        objects.delete(key)

    def _revoke_job_key(self, row: AgentRestorePoint, job_name: str | None) -> None:
        """Revoke a finished Job's Garage key. Its expiry and reconciliation are the backstop."""
        if not job_name or not self.config.artifact_s3_endpoint_url:
            return
        try:
            agent = self.agent_repository.get_by_id(row.agent_id)
            bucket = self.bucket_repository.get(agent.id, agent.organization_id) if agent is not None else None
            if bucket is not None and bucket.state == "READY":
                self.buckets.revoke_job_keys(bucket, job_name)
        except Exception:
            logger.warning("Could not revoke the Garage key of Job %s", job_name, exc_info=True)

    def _read_manifest(self, row: AgentRestorePoint) -> dict:
        if not row.job_name:
            return {}
        logs = self.k8s.read_job_logs(row.job_name, self.config.k8s_namespace)
        return _parse_manifest(logs) if logs else {}

    def _job_failure_reason(self, job_name: str, namespace: str) -> str:
        logs = self.k8s.read_job_logs(job_name, namespace)
        if logs:
            lines = [line.strip() for line in logs.splitlines() if line.strip() and _manifest_from_line(line) is None]
            if lines:
                return _without_module_path(lines[-1])
        return "The operation failed. Check the cluster logs for details."

    def get_restore_point(
        self,
        agent_id: UUID,
        restore_point_id: UUID,
        context: CurrentUserContext,
    ) -> AgentRestorePointRead:
        scope = self._read_scope(agent_id, context)
        self.reconcile_agent(agent_id)
        restore_point = self.repository.get_in_scope(restore_point_id, agent_id, scope)
        if restore_point is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Restore point {restore_point_id} not found",
            )
        return self._read(restore_point)

    def _provisioned_storage_bytes(self, agent_id: UUID) -> int | None:
        agent = self.agent_repository.get_by_id(agent_id)
        return agent.provisioned_storage_bytes if agent is not None else None

    def _read(self, row: AgentRestorePoint) -> AgentRestorePointRead:
        read = AgentRestorePointRead.model_validate(row)
        read.fits_storage = fits_storage(row.content_bytes, self._provisioned_storage_bytes(row.agent_id))
        return read

    def create_restore_point(
        self,
        agent_id: UUID,
        payload: AgentRestorePointCreate,
        context: CurrentUserContext,
        *,
        managed_update: bool = False,
    ) -> AgentRestorePointRead:
        """Capture the Agent's volume.

        `managed_update` marks the capture a managed update takes of its own
        Agent: it is recorded as PRE_UPGRADE and is the one capture allowed
        while that update runs.
        """
        agent = self.agent_authorization.require_action(context, agent_id, PermissionKey.AGENT_LIFECYCLE_MANAGE)
        refuse_on_bot(agent)
        origin = RestorePointOrigin.PRE_UPGRADE if managed_update else RestorePointOrigin.MANUAL

        self._await_agent_volume_release(agent.id)

        with self._locked_agent(agent.id) as current:
            if not managed_update:
                self._refuse_during_managed_update(current)
            refuse_during_storage_move(current)
            garage = self._assert_capturable(current, origin)
            restore_point, delivery_ids = self._begin_backup(
                current,
                origin=origin,
                label=payload.label,
                created_by_user_id=context.user.id,
                actor=resolve_actor_identity(context, current.organization_id),
                actor_display=_display(context),
                garage=garage,
            )

        self._dispatch(delivery_ids)
        return AgentRestorePointRead.model_validate(restore_point)

    # --- what moving an Agent to another storage size runs ------------------------------
    # The move asks for these from a background task. Who may move the Agent was settled when
    # the move was asked for, so they take the actor recorded then and check no permission.

    def last_content_measurement(self, agent_id: UUID) -> ContentMeasurement | None:
        """What the Agent's files took at its latest measured capture, and when; None if never."""
        return self.repository.latest_content_measurement(agent_id)

    def capture_for_storage_move(
        self,
        agent_id: UUID,
        actor: ActorIdentity,
        actor_display: str,
        *,
        restore_point_id: UUID,
        created_by_user_id: UUID | None = None,
    ) -> AgentRestorePoint:
        """Start the backup a move takes of the stopped Agent's volume, under the id the move
        recorded for it beforehand. The caller waits for it."""
        self._await_agent_volume_release(agent_id)
        with self._locked_agent(agent_id) as current:
            self._refuse_during_managed_update(current)
            garage = self._assert_capturable(current, RestorePointOrigin.PRE_STORAGE_MOVE)
            restore_point, delivery_ids = self._begin_backup(
                current,
                origin=RestorePointOrigin.PRE_STORAGE_MOVE,
                label=STORAGE_MOVE_LABEL,
                created_by_user_id=created_by_user_id,
                restore_point_id=restore_point_id,
                actor=actor,
                actor_display=actor_display,
                garage=garage,
            )
        self._dispatch(delivery_ids)
        return restore_point

    def storage_move_backup_exists(self, agent_id: UUID, restore_point_id: UUID) -> bool:
        """Whether the backup a move recorded was taken: it is named before it is."""
        row = self.repository.get_by_id(restore_point_id)
        return row is not None and row.agent_id == agent_id

    def storage_move_restore_running(self, agent_id: UUID, restore_point_id: UUID) -> bool:
        """Whether a move's backup is being restored now, by a restore an earlier attempt started."""
        row = self.repository.get_by_id(restore_point_id)
        return row is not None and row.agent_id == agent_id and row.status == RestorePointStatus.RESTORING

    def restore_for_storage_move(
        self, agent_id: UUID, restore_point_id: UUID, actor: ActorIdentity, actor_display: str
    ) -> None:
        """Start extracting a move's backup onto the Agent's volume. The caller waits for it.

        No safety copy is taken first: the backup is the copy, and the volume it lands on is
        new or holds only what the backup does. A failed restore leaves the backup FAILED with
        its archive intact; `reopen_failed_restore` makes it restorable again.
        """
        self._await_agent_volume_release(agent_id)
        with self._locked_agent(agent_id) as current:
            if current.status == AgentStatus.RUNNING:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=AGENT_RUNNING_RESTORE_DETAIL)
            self._refuse_during_managed_update(current)
            target = self.repository.get_by_id(restore_point_id)
            if target is None or target.agent_id != agent_id:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND, detail=f"Restore point {restore_point_id} not found"
                )
            if target.status != RestorePointStatus.READY:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=NOT_READY_DETAIL)
            self._cancel_scheduled_captures(current)
            if self.repository.has_agent_volume_operation(agent_id):
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=CAPTURE_IN_FLIGHT_DETAIL)
            bucket = self._ready_bucket(current) if target.storage_backend == RestorePointStorage.GARAGE else None
            job_name = restore_job_name(target.id)
            result = self.repository.update_status_with_event(
                target.id,
                RestorePointStatus.RESTORING,
                from_statuses=(RestorePointStatus.READY,),
                job_name=job_name,
                event_name=AGENT_RESTORE_POINT_RESTORED,
                actor=actor,
                payload=self._event_payload(current, target, actor_display, backup_skipped=True),
                restored_by_display=actor_display,
            )
            if result is None:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=NOT_READY_DETAIL)
            self._provision_restore(current, target, None, job_name, bucket, None, recorded_owner=True)
        self._dispatch(result.delivery_ids)

    def discard_storage_move_backup(self, agent_id: UUID, restore_point_id: UUID) -> None:
        """Remove a move's backup once the Agent has its files on the new volume.

        Only a READY backup goes: one still in use, or already gone, is left alone.
        """
        agent = self.agent_repository.get_by_id(agent_id)
        row = self.repository.get_by_id(restore_point_id)
        if agent is None or row is None or row.agent_id != agent_id:
            return
        if self.repository.mark_deleting(row.id, from_statuses=(RestorePointStatus.READY,)):
            self._remove(agent, row)

    def release_agent_volume(self, agent_id: UUID) -> None:
        """Delete the finished restore point Jobs that mount the Agent's volume, so a storage
        move can delete it.

        A finished Job's pod holds the volume's deletion until the Job TTL reaps it, as
        `_release` says of a restore point's own volume. By then the move's backup is READY,
        its measurements read, and any restore has ended, so nothing still needs those Jobs. A
        running one is left alone: the move's wait for the volume ends and the move stops there.
        """
        namespace = self.config.k8s_namespace
        claim = f"agent-{agent_id}"
        for job in self.k8s.list_jobs(namespace, f"{COMPONENT_LABEL_KEY}={COMPONENT_LABEL}"):
            if claim in _mounted_claims(job) and _finished(job):
                self.k8s.delete_job(job.metadata.name, namespace)

    def capture_scheduled(self, agent_id: UUID) -> AgentRestorePoint | None:
        """Take a scheduled snapshot of a running Agent, or None when now is not the moment.

        The capture reads the volume while the Agent keeps writing to it, so a file
        changing mid-capture is caught as it was then. Anything that would make this
        wait or refuse — another operation, a managed update, the lifecycle lock — is a
        skip: the schedule tries again on its next run.

        The cluster reads happen before the lock, so a user's start, stop or delete only
        meets the lock while the capture's volume and Job are created.
        """
        if not self._is_snapshot_candidate(self.agent_repository.get_by_id(agent_id)):
            return None
        if self.k8s.get_pvc(f"agent-{agent_id}", self.config.k8s_namespace) is None:
            return None
        # The capture is placed beside the Agent's running pod. With none (an Agent stuck
        # on quota, or whose pod is still Pending, reads RUNNING) it could never be
        # scheduled, and would hold a concurrency slot until its deadline.
        if self.k8s.get_pod_name_for_deployment(f"agent-{agent_id}", self.config.k8s_namespace) is None:
            return None
        agent = self.agent_repository.get_by_id(agent_id)
        if agent is None:
            return None
        # Raises RestorePointStorageRefused when there is no room; the schedule counts it.
        garage = self._prepare_garage(agent)

        with self.agent_repository.lifecycle_lock(agent_id) as acquired:
            if not acquired:
                return None
            current = self.agent_repository.get_by_id(agent_id)
            if current is None or not self._is_snapshot_candidate(current):
                return None
            try:
                restore_point, delivery_ids = self._begin_backup(
                    current,
                    origin=RestorePointOrigin.SCHEDULED,
                    label=SCHEDULED_LABEL,
                    created_by_user_id=None,
                    actor=self._system_actor(current),
                    actor_display=SYSTEM_ACTOR_DISPLAY,
                    garage=garage,
                    beside_running_agent=True,
                )
            except IntegrityError:
                # Another capture became active between the check and the insert.
                return None

        self._dispatch(delivery_ids)
        return restore_point

    def _is_snapshot_candidate(self, agent: Agent | None) -> bool:
        return (
            agent is not None
            and agent.status == AgentStatus.RUNNING
            and agent.deleted_at is None
            and not managed_update_in_flight(agent)
            and not storage_move_unfinished(agent)
            and not self.repository.has_agent_volume_operation(agent.id)
            and not self.repository.find_owing_replay_for_agent(agent.id)
        )

    @contextmanager
    def _locked_agent(self, agent_id: UUID) -> Iterator[Agent]:
        """Hold the Agent's lifecycle lock and yield the Agent, read again under it.

        Every operation that starts a Job on the Agent's volume checks the Agent's state and
        starts the Job inside this lock, so a start, a stop or a delete cannot land between the
        two. It refuses rather than waits when something else holds the lock.
        """
        with self.agent_repository.lifecycle_lock(agent_id) as acquired:
            if not acquired:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=CAPTURE_IN_FLIGHT_DETAIL)
            current = self.agent_repository.get_by_id(agent_id)
            if current is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Agent {agent_id} not found")
            yield current

    def _begin_backup(
        self,
        agent: Agent,
        *,
        origin: RestorePointOrigin,
        label: str | None,
        created_by_user_id: UUID | None,
        actor: ActorIdentity,
        actor_display: str,
        garage: _GarageCapture | None,
        beside_running_agent: bool = False,
        restore_point_id: UUID | None = None,
    ) -> tuple[AgentRestorePoint, list[UUID]]:
        """Record a capture with its event, then start the Job that writes it.

        The caller dispatches the returned deliveries once it has released the lock.
        """
        restore_point_id = restore_point_id or uuid7()
        restore_point = AgentRestorePoint(
            id=restore_point_id,
            agent_id=agent.id,
            created_by_user_id=created_by_user_id,
            label=label,
            status=RestorePointStatus.PENDING,
            origin=origin,
            agent_type=agent.agent_type,
            **self._storage_fields(restore_point_id, garage),
            job_name=capture_job_name(restore_point_id),
            config_manifest=self._build_config_manifest(agent).model_dump(mode="json"),
        )
        result = self.repository.save_with_event(
            restore_point,
            event_name=AGENT_RESTORE_POINT_CREATED,
            actor=actor,
            payload=self._event_payload(agent, restore_point, actor_display),
        )
        self._provision_backup(
            agent, restore_point, self._capture_job(agent, restore_point, beside_running_agent, garage), garage
        )
        return restore_point, result.delivery_ids

    def _system_actor(self, agent: Agent) -> ActorIdentity:
        return ActorIdentity(
            type=ActorIdentityType.SYSTEM, id="restore-point-schedule", organization_id=agent.organization_id
        )

    def _cancel_scheduled_captures(self, agent: Agent) -> None:
        """Stop a scheduled snapshot in progress, so the operation asking for the volume can run.

        One capture runs per Agent at a time, and a restore must not wipe the volume a snapshot
        is reading. A scheduled snapshot is the one operation that is cheaper to drop than to
        wait for. It is removed rather than failed: being replaced says nothing about whether
        the schedule works, and with no row left the next run takes a snapshot again.
        """
        for row in self.repository.find_non_terminal_for_agent(agent.id):
            if row.origin != RestorePointOrigin.SCHEDULED:
                continue
            self._reconcile_row(row)
            current = self.repository.get_by_id(row.id)
            if current is None or current.status not in NON_TERMINAL_STATUSES:
                continue
            if self.repository.mark_deleting(current.id, from_statuses=ACTIVE_CAPTURE_STATUSES):
                self._remove(agent, current)

    def trim_over_retention(self) -> int:
        """Apply retention to every Agent past a limit, and say how many lost a restore point.

        Runs from the reconciliation job, which is on whether or not scheduled snapshots
        are, and never from a request: removing restore points deletes Jobs and volumes.
        """
        agent_ids = self.repository.find_agent_ids_over_retention(
            scheduled_cap=self.config.restore_point_scheduled_max_per_agent,
            manual_cap=self.config.restore_point_max_per_agent,
        )
        trimmed = 0
        for agent_id in agent_ids:
            try:
                trimmed += self.enforce_retention(agent_id) > 0
            except Exception:
                logger.warning("Could not apply restore point retention for agent %s", agent_id, exc_info=True)
        return trimmed

    def enforce_retention(self, agent_id: UUID) -> int:
        """Remove the restore points an Agent keeps beyond its limits, and say how many went.
        Safe to run again.

        Scheduled snapshots keep the newest `RESTORE_POINT_SCHEDULED_MAX_PER_AGENT`, and only
        the newest failed attempt, which is what tells the user the schedule is failing.
        Restore points a user took share `RESTORE_POINT_MAX_PER_AGENT` with the backups taken
        before an update or a restore; past it the oldest of those backups goes, but never the
        newest one and never one a user took. Only READY rows count, so a capture in progress
        never pushes out the snapshot it may yet fail to replace.

        Nothing is removed while a managed update runs, or before a storage move has its files
        back: their own backup is their way back. The next reconciliation pass removes it once
        they are over.
        """
        agent = self.agent_repository.get_by_id(agent_id)
        if agent is None or managed_update_in_flight(agent) or storage_move_unfinished(agent):
            return 0
        removed = self._prune_oldest(
            agent,
            counted=(RestorePointOrigin.SCHEDULED,),
            removable=(RestorePointOrigin.SCHEDULED,),
            keep=self.config.restore_point_scheduled_max_per_agent,
        )
        removed += self._prune_oldest(
            agent,
            counted=MANUAL_GROUP_ORIGINS,
            removable=AUTOMATIC_BACKUP_ORIGINS,
            keep=self.config.restore_point_max_per_agent,
            spare_newest_removable=True,
        )
        failed = self.repository.find_for_agent_by_origin(
            agent.id, (RestorePointOrigin.SCHEDULED,), (RestorePointStatus.FAILED,)
        )
        for row in failed[:-1]:
            if self.repository.mark_deleting(row.id, from_statuses=(RestorePointStatus.FAILED,)):
                self._remove(agent, row)
                removed += 1
        return removed

    def _prune_oldest(
        self,
        agent: Agent,
        *,
        counted: tuple[RestorePointOrigin, ...],
        removable: tuple[RestorePointOrigin, ...],
        keep: int,
        spare_newest_removable: bool = False,
    ) -> int:
        ready = self.repository.find_for_agent_by_origin(agent.id, counted, (RestorePointStatus.READY,))
        excess = len(ready) - keep
        if excess <= 0:
            return 0
        candidates = [row for row in ready if row.origin in removable and not row.reapply_configuration]
        if spare_newest_removable:
            candidates = candidates[:-1]
        removed = 0
        for row in candidates[:excess]:
            if self.repository.mark_deleting(row.id, from_statuses=(RestorePointStatus.READY,)):
                self._remove(agent, row)
                removed += 1
        return removed

    def _remove(self, agent: Agent, row: AgentRestorePoint) -> None:
        """Delete a DELETING restore point's Job and volume, then its row with its event."""
        self._release(row)
        delivery_ids = self.repository.delete_with_event(
            row,
            event_name=AGENT_RESTORE_POINT_DELETED,
            actor=self._system_actor(agent),
            payload=self._event_payload(agent, row, SYSTEM_ACTOR_DISPLAY),
        )
        self._dispatch(delivery_ids)

    def _release(self, row: AgentRestorePoint) -> None:
        """Delete a restore point's Jobs and volume. The row goes after, so a removal cut short
        stays DELETING and reconciliation finishes it.

        Every Job that mounts the volume goes first: its finished pods otherwise hold the
        volume's deletion until the Job TTL reaps them. A ready row no longer names its capture
        Job, and a restore Job carries the restored snapshot's id while it also writes the
        pre-restore backup's volume, so Jobs are matched by what they mount, not by label.
        """
        namespace = self.config.k8s_namespace
        job_names = [row.job_name] if row.job_name else []
        if row.pvc_name:
            for job in self.k8s.list_jobs(namespace, f"{COMPONENT_LABEL_KEY}={COMPONENT_LABEL}"):
                if row.pvc_name in _mounted_claims(job) and job.metadata.name not in job_names:
                    job_names.append(job.metadata.name)
        for job_name in job_names:
            self.k8s.delete_job(job_name, namespace)
        if row.pvc_name:
            self.k8s.delete_pvc(row.pvc_name, namespace)
        self._discard_object(row, strict=True)

    def _finish_interrupted_prune(self, row: AgentRestorePoint, respect_grace: bool) -> None:
        grace = timedelta(seconds=RESTORE_POINT_RECONCILIATION_PENDING_GRACE_SECONDS)
        if respect_grace and row.updated_at > datetime.now(UTC) - grace:
            return
        agent = self.agent_repository.get_by_id(row.agent_id)
        if agent is None:
            self._release(row)
            self.repository.delete(row.id)
            return
        self._remove(agent, row)

    def restore_restore_point(
        self,
        agent_id: UUID,
        restore_point_id: UUID,
        payload: AgentRestorePointRestore,
        context: CurrentUserContext,
        *,
        managed_update: bool = False,
    ) -> AgentRestorePointRead:
        """Put a restore point's archive back onto the Agent's volume.

        `managed_update` marks a managed update's rollback: it is the one restore
        allowed while that update runs, and it skips the safety copy (see below).
        """
        agent = self.agent_authorization.require_action(context, agent_id, PermissionKey.AGENT_LIFECYCLE_MANAGE)
        refuse_on_bot(agent)
        scope = self.agent_authorization.authorization_scope(context, PermissionKey.ACTIVITY_READ)

        self._await_agent_volume_release(agent.id)

        with self.agent_repository.lifecycle_lock(agent.id) as acquired:
            if not acquired:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=CAPTURE_IN_FLIGHT_DETAIL)

            current = self.agent_repository.get_by_id(agent.id)
            if current is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Agent {agent_id} not found")
            if current.status == AgentStatus.RUNNING:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=AGENT_RUNNING_RESTORE_DETAIL)
            if not managed_update:
                self._refuse_during_managed_update(current)
            refuse_during_storage_move(current)

            target = self.repository.get_in_scope(restore_point_id, agent_id, scope)
            if target is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Restore point {restore_point_id} not found",
                )
            if target.transfer_job_name:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=MOVING_DETAIL)
            if target.status != RestorePointStatus.READY:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=NOT_READY_DETAIL)
            # A managed update rolls back to a backup it took minutes earlier, of this volume.
            if (
                not managed_update
                and target.content_bytes is not None
                and current.provisioned_storage_bytes is not None
                and fits_storage(target.content_bytes, current.provisioned_storage_bytes) is False
            ):
                raise RestorePointTooLarge(target.content_bytes, current.provisioned_storage_bytes)
            if self.repository.find_owing_replay_for_agent(agent_id):
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=CAPTURE_IN_FLIGHT_DETAIL)

            if payload.reapply_configuration:
                # Authorized here, applied later: the write happens in reconciliation
                # once the Job confirms the volume is back, so the permission for it
                # has to be settled while the requester is still on the call.
                self.agent_authorization.require_action_for_visible(context, current, PermissionKey.AGENT_UPDATE)
                # Before the Job, not after it: a configuration that cannot be applied
                # must not cost the Agent its files first.
                self._validate_recorded_configuration(current, target)

            skip_backup = managed_update or payload.skip_backup
            backup_garage = None if skip_backup else self._prepare_garage(current)
            bucket = backup_garage.bucket if backup_garage is not None else None
            if target.storage_backend == RestorePointStorage.GARAGE and bucket is None:
                bucket = self._ready_bucket(current)

            # Last, once nothing else refuses: a refused restore never costs the schedule a snapshot.
            self._cancel_scheduled_captures(current)
            if self.repository.has_agent_volume_operation(agent_id):
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=CAPTURE_IN_FLIGHT_DETAIL)

            job_name = restore_job_name(target.id)
            # The safety copy of the volume exists for restores whose source
            # archive may be worse than what is on the volume now. A managed-update
            # rollback restores the pre-upgrade archive, which is newer and better
            # by construction than whatever the failed update left behind — so it
            # skips the copy instead of paying ~20s and a confusing row for it.
            # Without the copy a failed extraction has nothing to fall back to;
            # the caller keeps the target restorable instead (see
            # `reopen_failed_restore`).
            backup = None if skip_backup else self._create_pre_restore_row(current, job_name, backup_garage)
            result = self.repository.update_status_with_event(
                target.id,
                RestorePointStatus.RESTORING,
                from_statuses=(RestorePointStatus.READY,),
                job_name=job_name,
                event_name=AGENT_RESTORE_POINT_RESTORED,
                actor=resolve_actor_identity(context, current.organization_id),
                payload=self._event_payload(current, target, _display(context), backup_skipped=payload.skip_backup),
                reapply_configuration=payload.reapply_configuration,
                backup_skipped_by_user=payload.skip_backup and not managed_update,
                restored_by_user_id=context.user.id,
                restored_by_display=context.user.full_name or context.user.email,
            )
            if result is None:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=NOT_READY_DETAIL)

            # A rollback puts back the backup it took of this same volume minutes earlier.
            self._provision_restore(
                current, target, backup, job_name, bucket, backup_garage, check_fit=not managed_update
            )

        self._dispatch(result.delivery_ids)

        refreshed = self.repository.get_in_scope(restore_point_id, agent_id, scope)
        return self._read(refreshed or target)

    def _apply_recorded_configuration_after_restore(self, row: AgentRestorePoint) -> None:
        """Write the recorded configuration once the restore has confirmed success.

        Deferred work, not a request: authorization was settled when the restore was
        asked for, and the actor recorded here is the Member who asked. A failure is
        stored on the row rather than raised — reconciliation runs inside somebody
        else's read and must not fail it, and the volume is already back either way.
        """
        # The lock is what keeps this from running beside a start, a delete, or a
        # second reconciler: once the row is terminal nothing else holds the Agent.
        with self.agent_repository.lifecycle_lock(row.agent_id) as acquired:
            if not acquired:
                return
            agent = self.agent_repository.get_by_id(row.agent_id)
            if agent is None or agent.status == AgentStatus.RUNNING:
                return
            # Re-read under the lifecycle lock: another reconciler may have
            # completed this replay since the sweep loaded its copy.
            pending = self.repository.find_owing_replay_for_agent(row.agent_id)
            refreshed = next((pending_row for pending_row in pending if pending_row.id == row.id), None)
            if refreshed is None:
                return
            row = refreshed
            try:
                self._write_recorded_configuration(
                    agent,
                    row,
                    self._replay_actor(row, agent),
                    row.restored_by_display or "Agent Barn",
                )
            except HTTPException as exc:
                self.repository.mark_configuration_failed(row.id, str(exc.detail)[:_MAX_FAILURE_REASON])
            except Exception:
                logger.warning("Could not re-apply the recorded configuration for %s", row.id, exc_info=True)
                self.repository.mark_configuration_failed(row.id, "The recorded configuration could not be re-applied.")

    def _replay_actor(self, row: AgentRestorePoint, agent: Agent) -> ActorIdentity:
        """The Member who asked for the restore, since they authorized this write."""
        if row.restored_by_user_id is None:
            return ActorIdentity(
                type=ActorIdentityType.SYSTEM, id="restore-points", organization_id=agent.organization_id
            )
        return ActorIdentity(
            type=ActorIdentityType.USER,
            id=row.restored_by_user_id,
            organization_id=agent.organization_id,
        )

    def _write_recorded_configuration(
        self,
        agent: Agent,
        target: AgentRestorePoint,
        actor: ActorIdentity,
        actor_display: str = "Agent Barn",
    ) -> None:
        selection = self._recorded_selection(agent, target)
        # Skills the Agent has now but the manifest does not are dropped, so the
        # replay lands on exactly the recorded set rather than a superset.
        recorded = set(selection.skill_ids)
        selection.removed_skill_ids = [
            row.skill_id for row in self.agent_repository.get_skills_for_agent(agent.id) if row.skill_id not in recorded
        ]
        resolved = self.selection.resolve(agent, selection, agent.organization_id)
        model_pool_lock = (
            self.selection.model_pool_lock(agent, selection.model, agent.organization_id)
            if "model" in selection.model_fields_set
            else None
        )
        self.override_repository.select_pin(
            agent.id,
            agent.organization_id,
            selection_type=selection.selection_type,
            selected_id=resolved.selected_id,
            expected_agent_updated_at=agent.updated_at,
            actor=actor,
            actor_display=actor_display,
            template_key=resolved.template_key,
            selected_version=resolved.version,
            skill_pins=[(pin.skill_id, pin.version) for pin in resolved.skill_pins],
            removed_skill_ids=resolved.removed_skill_ids,
            scalar_updates=resolved.scalar_updates,
            restored_configuration_id=target.id,
            in_transaction=model_pool_lock,
        )
        self.selection.apply_parent_settings_to_bots(agent.id, selection.model_dump(exclude_unset=True))

    def apply_recorded_configuration(
        self,
        agent_id: UUID,
        restore_point_id: UUID,
        context: CurrentUserContext,
    ) -> None:
        """Write the configuration this restore point recorded.

        Separate from the restore because the volume comes back first: applying
        before the Job finishes would leave the configuration changed even when the
        files never were. The selection is rebuilt here from the stored manifest
        rather than sent by the client, so what was checked before the Job is what
        gets written after it.
        """
        agent = self.agent_authorization.require_action(context, agent_id, PermissionKey.AGENT_UPDATE)
        scope = self.agent_authorization.authorization_scope(context, PermissionKey.ACTIVITY_READ)

        with self.agent_repository.lifecycle_lock(agent.id) as acquired:
            if not acquired:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=CAPTURE_IN_FLIGHT_DETAIL)
            current = self.agent_repository.get_by_id(agent.id)
            if current is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Agent {agent_id} not found")
            if current.status == AgentStatus.RUNNING:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=AGENT_RUNNING_RESTORE_DETAIL)
            self._refuse_during_managed_update(current)
            refuse_during_storage_move(current)

            target = self.repository.get_in_scope(restore_point_id, agent_id, scope)
            if target is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Restore point {restore_point_id} not found",
                )

            if self.repository.has_agent_volume_operation(agent_id) or self.repository.find_owing_replay_for_agent(
                agent_id
            ):
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=CAPTURE_IN_FLIGHT_DETAIL)

            self._write_recorded_configuration(
                current,
                target,
                resolve_actor_identity(context, current.organization_id),
                context.user.full_name or context.user.email,
            )

    def _recorded_selection(self, agent: Agent, target: AgentRestorePoint):
        selection = selection_from_manifest(target.config_manifest, agent.updated_at)
        if selection is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=NOT_REPLAYABLE_DETAIL)
        return selection

    def _validate_recorded_configuration(self, agent: Agent, target: AgentRestorePoint) -> None:
        self.selection.resolve(agent, self._recorded_selection(agent, target), agent.organization_id)

    def _create_pre_restore_row(self, agent: Agent, job_name: str, garage: _GarageCapture | None) -> AgentRestorePoint:
        backup_id = uuid7()
        backup = AgentRestorePoint(
            id=backup_id,
            agent_id=agent.id,
            label=PRE_RESTORE_LABEL,
            status=RestorePointStatus.PENDING,
            origin=RestorePointOrigin.PRE_RESTORE,
            agent_type=agent.agent_type,
            **self._storage_fields(backup_id, garage),
            job_name=job_name,
            config_manifest=self._build_config_manifest(agent).model_dump(mode="json"),
        )
        return self.repository.save(backup)

    def _provision_restore(
        self,
        agent: Agent,
        target: AgentRestorePoint,
        backup: AgentRestorePoint | None,
        job_name: str,
        bucket: RestorePointBucket | None,
        backup_garage: _GarageCapture | None,
        *,
        recorded_owner: bool = False,
        check_fit: bool = True,
    ) -> None:
        namespace = self.config.k8s_namespace
        backup_in_garage = backup is not None and backup.storage_backend == RestorePointStorage.GARAGE
        target_in_garage = target.storage_backend == RestorePointStorage.GARAGE
        try:
            if backup is not None and not backup_in_garage:
                self.k8s.create_pvc(
                    namespace,
                    build_restore_point_pvc(
                        backup.id,
                        agent.id,
                        agent.organization_id,
                        namespace,
                        self._backup_volume_size(agent),
                        self.config.storage_class or None,
                    ),
                )
            job = build_restore_job(
                job_name=job_name,
                restore_point_id=target.id,
                agent_id=agent.id,
                org_id=agent.organization_id,
                namespace=namespace,
                image=self.config.api_image,
                runtime=agent.agent_type,
                agent_pvc=f"agent-{agent.id}",
                timeout_seconds=self.config.restore_point_restore_timeout_seconds,
                backup_pvc=_pvc_name(backup) if backup is not None and not backup_in_garage else None,
                archive_pvc=None if target_in_garage else _pvc_name(target),
                garage=self._garage_access(bucket, job_name) if bucket is not None else None,
                backup_object=backup.object_key if backup is not None and backup_in_garage else None,
                max_archive_bytes=backup_garage.max_archive_bytes if backup_garage is not None else 0,
                limited_by_agent=backup_garage is None or backup_garage.limited_by_agent,
                archive_object=target.object_key if target_in_garage else None,
                archive_format=target.archive_format.value if target_in_garage and target.archive_format else None,
                archive_sha256=target.archive_sha256 if target_in_garage else None,
                archive_content_bytes=target.content_bytes if target_in_garage else None,
                image_pull_secret=self.config.agent_image_pull_secret or None,
                recorded_owner=recorded_owner,
                check_fit=check_fit,
            )
            self._start_job(job, bucket, self.config.restore_point_restore_timeout_seconds)
        except Exception as exc:
            # The reason stored on the row is sanitized down to fixed copy; the
            # apiserver's account of what it rejected is kept only in the log.
            logger.exception("Could not provision the restore of restore point %s onto agent %s", target.id, agent.id)
            reason = friendly_k8s_error(exc, operation=AgentProvisioningOperation.RESTORE)
            if backup is not None:
                self.repository.mark_failed(backup.id, reason[:_MAX_FAILURE_REASON])
                if backup.pvc_name:
                    self.k8s.delete_pvc(backup.pvc_name, namespace)
            self.repository.mark_restored(target.id, cancel_replay=True)
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=reason) from exc

    def delete_restore_point(
        self,
        agent_id: UUID,
        restore_point_id: UUID,
        context: CurrentUserContext,
    ) -> None:
        refuse_on_bot(self.agent_authorization.require_action(context, agent_id, PermissionKey.AGENT_LIFECYCLE_MANAGE))
        scope = self.agent_authorization.authorization_scope(context, PermissionKey.ACTIVITY_READ)

        self.reconcile_agent(agent_id)
        restore_point = self.repository.get_in_scope(restore_point_id, agent_id, scope)
        if restore_point is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Restore point {restore_point_id} not found",
            )
        if restore_point.status in NON_TERMINAL_STATUSES or restore_point.reapply_configuration:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=DELETE_IN_FLIGHT_DETAIL)
        if restore_point.transfer_job_name:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=MOVING_DETAIL)

        agent = self.agent_repository.get_by_id(agent_id)
        if agent is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Agent {agent_id} not found")
        # Above all the update's own backup, which its rollback restores from, and a storage
        # move's, which may hold the only copy of the Agent's files.
        self._refuse_during_managed_update(agent)
        refuse_during_storage_move(agent)

        try:
            self._release(restore_point)
        except (BotoCoreError, ClientError) as exc:
            logger.warning("Could not delete the archive of restore point %s", restore_point.id, exc_info=True)
            raise RestorePointStorageRefused(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=STORAGE_UNAVAILABLE_DETAIL
            ) from exc

        delivery_ids = self.repository.delete_with_event(
            restore_point,
            event_name=AGENT_RESTORE_POINT_DELETED,
            actor=resolve_actor_identity(context, agent.organization_id),
            payload=self._event_payload(agent, restore_point, _display(context)),
        )
        self._dispatch(delivery_ids)

    def _dispatch(self, delivery_ids: list[UUID]) -> None:
        if not delivery_ids:
            return
        try:
            self.event_delivery_dispatcher.enqueue_immediate(delivery_ids)
        except Exception:
            logger.warning("Could not enqueue restore point event deliveries", exc_info=True)

    def has_blocking_operation(self, agent_id: UUID) -> bool:
        """True while volume work or its requested configuration replay is pending.

        Reconciles first so a finished or ttl-reaped Job resolves to terminal
        rather than blocking the Agent — and its Organization — forever. A
        scheduled snapshot blocks nothing: it only reads the volume, beside the
        running Agent, and whatever needs the volume to itself cancels it.
        """
        self.reconcile_agent(agent_id)
        return self.repository.has_agent_volume_operation(agent_id, ignoring=(RestorePointOrigin.SCHEDULED,)) or bool(
            self.repository.find_owing_replay_for_agent(agent_id)
        )

    def purge_agent(self, agent_id: UUID) -> None:
        """Remove every restore point resource belonging to one Agent.

        Restore point PVCs and Jobs are named by restore point id, so the Agent's
        own `agent-<id>` teardown cannot reach them; they are found by label.
        """
        namespace = self.config.k8s_namespace
        selector = f"agentbarn.io/agent-id={agent_id}"

        for job in self.k8s.list_jobs(namespace, selector):
            self.k8s.delete_job(job.metadata.name, namespace)
        for pvc in self.k8s.list_pvcs(namespace, selector):
            self.k8s.delete_pvc(pvc.metadata.name, namespace)
        self.repository.delete_for_agent(agent_id)

    # --- moving restore points from their volumes into Garage -----------------

    def transfer_in_flight_bytes(self) -> int:
        """The most captures and transfers into Garage still running may write."""
        return sum(self.repository.garage_reserved_bytes_by_agent().values()) + self.repository.transferring_bytes()

    def start_transfer(self, row: AgentRestorePoint, *, in_flight: int) -> bool:
        """Start copying a volume-backed restore point's archive into its Agent's bucket.

        False when it was not started: the Agent is gone, has a capture or restore running,
        or is in a storage move or managed update, whose backup may be restored at any moment
        and must not be refused as moving; or the row is no longer one to move. Raises
        `RestorePointStorageRefused` when Garage has no room for it or can't be reached; that
        costs the row no attempt.
        """
        agent = self.agent_repository.get_by_id(row.agent_id)
        if agent is None or not row.pvc_name or row.archive_bytes is None:
            return False
        if storage_move_unfinished(agent) or managed_update_in_flight(agent):
            return False
        if self.repository.has_agent_volume_operation(agent.id):
            return False
        bucket = self._ready_bucket(agent)
        try:
            allowance = self.capacity.allowance(
                estimate=row.archive_bytes,
                in_flight=in_flight,
                agent_stored_bytes=self.repository.garage_stored_bytes(agent.id),
            )
        except Exception as exc:
            logger.warning("Could not read Garage's free space", exc_info=True)
            raise RestorePointStorageRefused(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=STORAGE_UNAVAILABLE_DETAIL
            ) from exc
        if not allowance.allowed:
            detail = AGENT_STORAGE_FULL_DETAIL if allowance.refusal == StorageRefusal.AGENT_FULL else GARAGE_FULL_DETAIL
            raise RestorePointStorageRefused(status_code=status.HTTP_409_CONFLICT, detail=detail)

        job_name = transfer_job_name(row.id)
        if not self.repository.claim_transfer(row.id, job_name):
            return False
        timeout = self.config.restore_point_capture_timeout_seconds
        job = build_transfer_job(
            job_name=job_name,
            restore_point_id=row.id,
            agent_id=agent.id,
            org_id=agent.organization_id,
            namespace=self.config.k8s_namespace,
            image=self.config.api_image,
            archive_pvc=row.pvc_name,
            garage=self._garage_access(bucket, job_name),
            dest_object=transferred_object_key(row.id),
            max_archive_bytes=allowance.max_archive_bytes,
            timeout_seconds=timeout,
            image_pull_secret=self.config.agent_image_pull_secret or None,
        )
        try:
            self._start_job(job, bucket, timeout)
        except Exception as exc:
            self.repository.fail_transfer(row.id, job_name, f"The transfer Job could not be started: {exc}")
            raise
        return True

    def settle_transfer(self, row: AgentRestorePoint) -> TransferOutcome:
        """Read a running transfer's Job and record how it ended.

        A copy counts only with the manifest the Job prints once Garage returned the
        same bytes the volume holds, at the size the capture recorded, and while Garage
        still has it. Otherwise the row stays on its volume, its partial copy is deleted,
        and the attempt is counted. `row` may be stale: passes can overlap, and the one
        whose update matches the row is the only one that cleans up.
        """
        job_name = row.transfer_job_name
        if not job_name:
            return TransferOutcome.RUNNING
        namespace = self.config.k8s_namespace
        job = self.k8s.get_job(job_name, namespace)
        if job is None:
            attempted = row.transfer_attempted_at
            if attempted is not None and attempted > datetime.now(UTC) - _TRANSFER_START_GRACE:
                return TransferOutcome.RUNNING
            return self._end_transfer(row, job_name, TRANSFER_JOB_GONE_DETAIL)
        status_block = job.status
        if status_block is not None and status_block.succeeded:
            logs = self.k8s.read_job_logs(job_name, namespace)
            manifest = _parse_manifest(logs) if logs else {}
            key = transferred_object_key(row.id)
            if manifest.get("object_key") != key or not manifest.get("sha256"):
                return self._end_transfer(row, job_name, TRANSFER_NOT_CONFIRMED_DETAIL)
            if manifest.get("bytes") != row.archive_bytes:
                return self._end_transfer(row, job_name, TRANSFER_SIZE_DETAIL)
            if not self._copy_intact(row, key):
                return self._end_transfer(row, job_name, TRANSFER_NOT_CONFIRMED_DETAIL)
            moved = self.repository.complete_transfer(
                row.id, job_name, object_key=key, archive_sha256=manifest["sha256"]
            )
            if not moved:
                return TransferOutcome.SETTLED_ELSEWHERE
            self._finish_transfer_job(row, job_name)
            return TransferOutcome.MOVED
        if _failed(job) or _deadline_exceeded(job):
            reason = (
                TRANSFER_TIMEOUT_DETAIL if _deadline_exceeded(job) else self._job_failure_reason(job_name, namespace)
            )
            return self._end_transfer(row, job_name, reason)
        return TransferOutcome.RUNNING

    def _end_transfer(self, row: AgentRestorePoint, job_name: str, reason: str) -> TransferOutcome:
        """Record a failed transfer and delete its partial copy.

        Only when this call is the one that failed it. An update that matched nothing means
        another pass settled the row, and the object may by now be its only archive.
        """
        if not self.repository.fail_transfer(row.id, job_name, reason[:_MAX_FAILURE_REASON]):
            return TransferOutcome.SETTLED_ELSEWHERE
        try:
            objects = self._objects_for(row)
            if objects is not None:
                self._delete_object(objects, transferred_object_key(row.id))
        except Exception:
            logger.warning("Could not delete the partial copy of restore point %s", row.id, exc_info=True)
        self._finish_transfer_job(row, job_name)
        return TransferOutcome.FAILED

    def _copy_intact(self, row: AgentRestorePoint, key: str) -> bool:
        """Whether Garage has the row's archive under `key`, whole. Raises when it can't say."""
        objects = self._objects_for(row)
        stored = objects.head(key) if objects is not None else None
        return stored is not None and stored.size == row.archive_bytes

    def _finish_transfer_job(self, row: AgentRestorePoint, job_name: str) -> None:
        """Revoke the Job's key and delete it, which also frees the volume it mounted."""
        self._revoke_job_key(row, job_name)
        self._quietly(self.k8s.delete_job, job_name, self.config.k8s_namespace)

    def release_moved_volume(self, row: AgentRestorePoint) -> bool:
        """Delete the old volume of a restore point moved into Garage, once its grace period is over.

        Until then the volume is the second copy, so it goes only after Garage is seen to hold
        the archive whole. When it does not, the row goes back to its volume instead. Raises,
        and deletes nothing, when Garage can't be reached. Left for later while the Agent is in
        a storage move or managed update.
        """
        if row.storage_backend != RestorePointStorage.GARAGE or not row.pvc_name or not row.object_key:
            return False
        agent = self.agent_repository.get_by_id(row.agent_id)
        if agent is None or storage_move_unfinished(agent) or managed_update_in_flight(agent):
            return False
        bucket = self.bucket_repository.get(agent.id, agent.organization_id)
        if bucket is None or bucket.state != "READY":
            return False
        if not self._copy_intact(row, row.object_key):
            if self.repository.return_to_volume(row.id, RESTORE_POINT_COPY_LOST_DETAIL):
                logger.error("Garage lost the archive of restore point %s; it is back on its old volume", row.id)
            return False
        if not self.repository.claim_volume_release(row):
            return False
        namespace = self.config.k8s_namespace
        for job in self.k8s.list_jobs(namespace, f"{COMPONENT_LABEL_KEY}={COMPONENT_LABEL}"):
            if row.pvc_name in _mounted_claims(job):
                self.k8s.delete_job(job.metadata.name, namespace)
        self.k8s.delete_pvc(row.pvc_name, namespace)
        return self.repository.finish_volume_release(row.id, row.pvc_name)

    def reopen_failed_restore(self, restore_point_id: UUID) -> bool:
        """Make a restore point restorable again after a restore from it failed.

        A failed restore target keeps its volume, and the restore Job mounts that
        archive read-only, so the archive is intact. A managed-update rollback runs
        without a safety copy, so this archive is the only way back.
        """
        return self.repository.mark_failed_restore_target_ready(restore_point_id)

    def _refuse_during_managed_update(self, agent: Agent) -> None:
        if managed_update_in_flight(agent):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=MANAGED_UPDATE_IN_FLIGHT_DETAIL)

    def _await_agent_volume_release(self, agent_id: UUID) -> None:
        """Block until no Agent pod holds the volume, or refuse.

        Stopping deletes the Deployment and returns; the pod lingers for its grace
        period while the Agent already reads as STOPPED. The volume is ReadWriteOnce
        but local-path is a bind mount, so nothing stops a Job pod mounting it
        alongside a dying Agent and archiving or wiping a directory still being
        written. Waiting outside the lifecycle lock keeps start and stop responsive.
        """
        deadline = time.monotonic() + RESTORE_POINT_POD_TERMINATION_TIMEOUT_SECONDS
        while self.k8s.has_pods_for_deployment(f"agent-{agent_id}", self.config.k8s_namespace):
            if time.monotonic() >= deadline:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=STILL_SHUTTING_DOWN_DETAIL)
            time.sleep(RESTORE_POINT_POD_TERMINATION_POLL_SECONDS)

    def _assert_capturable(self, agent: Agent, origin: RestorePointOrigin) -> _GarageCapture | None:
        """Refuse a capture, or make room for it. A scheduled snapshot in progress is stopped
        last, once nothing else refuses, so a refused capture never costs the schedule one.

        Returns where in Garage the capture goes, or None when it goes to a volume."""
        if agent.status == AgentStatus.RUNNING:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=AGENT_RUNNING_DETAIL)

        # Only what a user takes is refused at the limit. A backup taken before an update makes
        # room for itself afterwards (see enforce_retention), so an update is never blocked by it.
        cap = self.config.restore_point_max_per_agent
        count = self.repository.count_manual_for_agent(agent.id)
        if origin == RestorePointOrigin.MANUAL and count >= cap:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"This Agent has reached its limit of {cap} restore points ({count} of {cap}). Delete one first.",
            )

        if self.k8s.get_pvc(f"agent-{agent.id}", self.config.k8s_namespace) is None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=NOTHING_TO_CAPTURE_DETAIL)

        if self.repository.find_owing_replay_for_agent(agent.id):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=CAPTURE_IN_FLIGHT_DETAIL)
        garage = self._prepare_garage(agent)
        self._cancel_scheduled_captures(agent)
        if self.repository.has_agent_volume_operation(agent.id):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=CAPTURE_IN_FLIGHT_DETAIL)
        return garage

    def _ready_bucket(self, agent: Agent) -> RestorePointBucket:
        """The Agent's restore point bucket, created on its first use."""
        if not self.config.artifact_s3_endpoint_url:
            raise RestorePointStorageRefused(status_code=status.HTTP_409_CONFLICT, detail=STORAGE_NOT_CONFIGURED_DETAIL)
        try:
            return self.buckets.ready(agent.id, agent.organization_id)
        except Exception as exc:
            logger.warning("Could not prepare the restore point bucket of agent %s", agent.id, exc_info=True)
            raise RestorePointStorageRefused(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=STORAGE_UNAVAILABLE_DETAIL
            ) from exc

    def _prepare_garage(self, agent: Agent) -> _GarageCapture | None:
        """Where a new archive of this Agent goes in Garage, after checking there is room.

        None while new archives still go to volumes. Captures and transfers already running
        are not on disk yet, so Garage's free space can't show them; the most each may
        write is subtracted here instead.
        """
        if self.config.restore_point_storage != "garage":
            return None
        bucket = self._ready_bucket(agent)
        stored = self.repository.garage_stored_bytes(agent.id)
        estimate = estimate_archive_bytes(self.repository.last_ready_archive_bytes(agent.id))
        reserved = self.repository.garage_reserved_bytes_by_agent()
        # A scheduled capture of this Agent is stopped for this one, so its own is not counted.
        in_flight = sum(size for other, size in reserved.items() if other != agent.id)
        in_flight += self.repository.transferring_bytes()
        try:
            allowance = self.capacity.allowance(
                estimate=estimate,
                in_flight=in_flight,
                agent_stored_bytes=stored,
                storage_bytes=archive_volume_bytes(self._agent_storage_bytes(agent)),
            )
        except Exception as exc:
            logger.warning("Could not read Garage's free space", exc_info=True)
            raise RestorePointStorageRefused(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=STORAGE_UNAVAILABLE_DETAIL
            ) from exc
        if not allowance.allowed:
            detail = AGENT_STORAGE_FULL_DETAIL if allowance.limited_by_agent else GARAGE_FULL_DETAIL
            raise RestorePointStorageRefused(status_code=status.HTTP_409_CONFLICT, detail=detail)
        return _GarageCapture(bucket, allowance.max_archive_bytes, allowance.limited_by_agent)

    def garage_answers(self) -> bool:
        """Whether Garage itself can be reached, as far as a reading under a minute old says."""
        try:
            self.capacity.disk_space()
        except Exception:
            logger.warning("Garage does not answer", exc_info=True)
            return False
        return True

    def _storage_fields(self, restore_point_id: UUID, garage: _GarageCapture | None) -> dict:
        if garage is None:
            return {
                "storage_backend": RestorePointStorage.PVC,
                "pvc_name": restore_point_resource_name(restore_point_id),
                "archive_format": RestorePointArchiveFormat.TAR_GZ,
            }
        return {
            "storage_backend": RestorePointStorage.GARAGE,
            "pvc_name": None,
            "object_key": archive_object_key(restore_point_id),
            "archive_reserved_bytes": garage.max_archive_bytes,
            "archive_format": RestorePointArchiveFormat.TAR_ZST,
        }

    def _garage_access(self, bucket: RestorePointBucket, job_name: str) -> GarageAccess:
        endpoint = self.config.restore_point_s3_job_endpoint_url or self.config.artifact_s3_endpoint_url
        return GarageAccess(endpoint=endpoint, bucket=bucket.name, secret_name=job_secret_name(job_name))

    def _start_job(self, job: V1Job, bucket: RestorePointBucket | None, timeout_seconds: int) -> None:
        """Create the Job, and with Garage in play its own key and the Secret that carries it.

        The Secret is created after the Job so the Job can own it; the pod waits for it.
        Anything created here is undone when a later step fails.
        """
        namespace = self.config.k8s_namespace
        if bucket is None:
            self.k8s.create_job(namespace, job)
            return
        job_name = job.metadata.name if job.metadata is not None else None
        if not job_name:
            raise ValueError("A restore point Job needs a name")
        key = self.buckets.issue_job_key(bucket, job_name, timedelta(seconds=timeout_seconds) + _JOB_KEY_GRACE)
        created = False
        try:
            job_in_cluster = self.k8s.create_job(namespace, job)
            created = True
            self.k8s.create_secret(
                namespace, build_job_secret(job_in_cluster, JobCredentials(key.access_key, key.secret_key))
            )
        except Exception:
            if created:
                self._quietly(self.k8s.delete_job, job_name, namespace)
            self._quietly(self.buckets.revoke_job_key, key.access_key)
            raise

    @staticmethod
    def _quietly(action: Callable[..., object], *args: object) -> None:
        try:
            action(*args)
        except Exception:
            logger.warning("Could not undo part of a restore point Job", exc_info=True)

    def _capture_job(
        self,
        agent: Agent,
        restore_point: AgentRestorePoint,
        beside_running_agent: bool,
        garage: _GarageCapture | None,
    ) -> V1Job:
        job_name = restore_point.job_name or capture_job_name(restore_point.id)
        return build_capture_job(
            job_name=job_name,
            restore_point_id=restore_point.id,
            agent_id=agent.id,
            org_id=agent.organization_id,
            namespace=self.config.k8s_namespace,
            image=self.config.api_image,
            runtime=agent.agent_type,
            agent_pvc=f"agent-{agent.id}",
            timeout_seconds=self.config.restore_point_capture_timeout_seconds,
            dest_pvc=None if garage is not None else _pvc_name(restore_point),
            garage=self._garage_access(garage.bucket, job_name) if garage is not None else None,
            dest_object=restore_point.object_key if garage is not None else None,
            max_archive_bytes=garage.max_archive_bytes if garage is not None else 0,
            limited_by_agent=garage is None or garage.limited_by_agent,
            image_pull_secret=self.config.agent_image_pull_secret or None,
            beside_running_agent=beside_running_agent,
        )

    def _agent_storage_bytes(self, agent: Agent) -> int:
        """What the Agent can store: the larger of its storage size and what its volume asks for,
        since a volume never shrinks."""
        size = self.agent_storage_sizes.resolve(agent.agent_storage_size_id)
        return max(size.storage_bytes, agent.provisioned_storage_bytes or 0)

    def _backup_volume_size(self, agent: Agent) -> str:
        """How much a backup of this Agent's volume asks for: all the Agent can store and a margin.

        The margin lets an archive of a full volume of incompressible data fit; it is never less
        than `restore_point_size`. On storage that does not enforce sizes (local-path) the
        request is not enforced either.
        """
        archive = archive_volume_bytes(self._agent_storage_bytes(agent))
        if int(parse_quantity(self.config.restore_point_size)) >= archive:
            return self.config.restore_point_size
        return f"{archive // MIB}Mi"

    def _provision_backup(
        self, agent: Agent, restore_point: AgentRestorePoint, job: V1Job, garage: _GarageCapture | None
    ) -> None:
        """Create the volume a capture is written to, or its Garage key, then the Job that writes it."""
        namespace = self.config.k8s_namespace
        try:
            if garage is None:
                self.k8s.create_pvc(
                    namespace,
                    build_restore_point_pvc(
                        restore_point.id,
                        agent.id,
                        agent.organization_id,
                        namespace,
                        self._backup_volume_size(agent),
                        self.config.storage_class or None,
                    ),
                )
            self._start_job(
                job, garage.bucket if garage is not None else None, self.config.restore_point_capture_timeout_seconds
            )
        except Exception as exc:
            # friendly_k8s_error drops the cluster's own text, and RESOURCE_REJECTED
            # carries no detail, so which field the apiserver refused survives only here.
            logger.exception(
                "Could not provision the capture for restore point %s on agent %s", restore_point.id, agent.id
            )
            restore_point.status = RestorePointStatus.FAILED
            restore_point.failure_reason = friendly_k8s_error(exc, operation=AgentProvisioningOperation.BACKUP)
            self.repository.save(restore_point)
            if restore_point.pvc_name:
                self.k8s.delete_pvc(restore_point.pvc_name, namespace)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=restore_point.failure_reason,
            ) from exc

    def _build_config_manifest(self, agent: Agent) -> RestorePointConfigManifest:
        """The Agent's pins at capture time, shaped for display and replay.

        Resolved the same way the Agent read DTO resolves them, so a client can
        diff the two without mapping between vocabularies.
        """
        pin = self.template_repository.get_pinned_template_info_for_agents([agent]).get(agent.id)
        template_key, template_version, _, override_version = pin or ("", 0, "", None)
        return RestorePointConfigManifest(
            agent_type=agent.agent_type,
            template_key=template_key,
            template_version=template_version,
            template_selection_type=_selection_type(agent),
            override_version=override_version,
            model=agent.model or "",
            effective_model=agent.running_model or agent.model or "",
            approval_mode=agent.approval_mode,
            verbose_mode=agent.verbose_mode,
            max_turns=agent.max_turns,
            skills=[
                RestorePointSkill(skill_id=skill.id, name=skill.name, pinned_version=row.pinned_version)
                for row, skill in self.skill_repository.get_agent_skills_with_details(agent.id)
            ],
        )

    def _read_scope(self, agent_id: UUID, context: CurrentUserContext):
        agent = self.agent_authorization.require_visible(context, agent_id)
        return self.agent_authorization.require_action_for_visible(context, agent, PermissionKey.ACTIVITY_READ)
