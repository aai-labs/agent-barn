"""Read models for the environment health page.

Platform Oversight Data, classified in
`docs/adr/2026-10-20-environment-health-as-platform-oversight-data.md`. Every field is an
explicit allowlist: Kubernetes names that this platform generates, fixed reason words, numbers,
times, and Agents and Organizations named from the database. No free text from the cluster
reaches a client; an Event's message is reduced to a fixed explanation and, for a quota or
LimitRange rejection only, a detail rebuilt from validated fragments.
"""

import enum
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel as PydanticBaseModel
from pydantic import Field

from api.domains.agents.models import AgentStatus
from api.domains.resource_limits.models import ResourceLimitsRead
from api.domains.restore_points.models import StorageRefusal


class EnvironmentSource(str, enum.Enum):
    """Where a part of the page comes from, so a missing part can say why it is missing."""

    PODS = "pods"
    DEPLOYMENTS = "deployments"
    STATEFUL_SETS = "stateful_sets"
    REPLICA_SETS = "replica_sets"
    VOLUME_CLAIMS = "volume_claims"
    SERVICES = "services"
    CRON_JOBS = "cron_jobs"
    JOBS = "jobs"
    RESOURCE_QUOTAS = "resource_quotas"
    EVENTS = "events"
    PROMETHEUS = "prometheus"
    # Each node's volume figures (the kubelet's stats/summary, `nodes/stats`), which only a
    # cluster-level grant allows; without it Agent volumes fall back to their own health server.
    KUBELET = "kubelet"
    # Garage's admin API, for its free space.
    GARAGE = "garage"


class SourceState(str, enum.Enum):
    AVAILABLE = "available"
    # The cluster refused the read (403): the service account has no rule for it.
    FORBIDDEN = "forbidden"
    # The read failed for any other reason: timeout, outage, unexpected answer.
    UNAVAILABLE = "unavailable"
    # No cluster or no Prometheus URL is configured, as in local Docker Compose.
    NOT_CONFIGURED = "not_configured"


class HealthLevel(str, enum.Enum):
    OK = "ok"
    WARNING = "warning"
    CRITICAL = "critical"
    UNKNOWN = "unknown"


class EnvironmentSourceRead(PydanticBaseModel):
    source: EnvironmentSource
    state: SourceState


class AgentRefRead(PydanticBaseModel):
    """An Agent a cluster resource belongs to, named from the database.

    The id comes from a label this platform sets; everything else is looked up by it, never
    taken from a label. With no live Agent behind the id, only the id is known.
    """

    agent_id: UUID
    agent_name: str | None = None
    organization_id: UUID | None = None
    organization_name: str | None = None
    status: AgentStatus | None = None


class RolloutState(str, enum.Enum):
    """A Deployment's `Progressing` condition, reduced to what an administrator acts on."""

    COMPLETE = "complete"
    IN_PROGRESS = "in_progress"
    # The rollout passed its progress deadline: the new pods never became ready.
    STUCK = "stuck"


class CoreServiceRead(PydanticBaseModel):
    """A Deployment or StatefulSet of the platform itself, not an Agent's."""

    name: str
    kind: str
    desired_replicas: int
    ready_replicas: int
    level: HealthLevel
    # The commit the Deployment's pods were built from, from the `build-sha` annotation the
    # charts set. Only a 7 to 40 character hex string is kept.
    build_sha: str | None = None
    rollout: RolloutState | None = None
    # When the last rollout finished. None while one is under way or stuck.
    rolled_out_at: datetime | None = None


class DeployedVersionRead(PydanticBaseModel):
    """The build the platform runs: the one rolled out most recently."""

    build_sha: str
    rolled_out_at: datetime | None = None
    # Some services carry another build, as when one failed to roll out.
    mixed: bool = False
    # The services on another build than `build_sha`.
    behind: list[str] = Field(default_factory=list)


class CronJobState(str, enum.Enum):
    OK = "ok"
    # Its newest run failed.
    FAILING = "failing"
    # No run has succeeded for longer than every platform schedule allows, or none ever has.
    STALLED = "stalled"
    # Switched off on purpose. Not a problem in itself.
    SUSPENDED = "suspended"


class CronJobRead(PydanticBaseModel):
    """One of the platform's scheduled jobs, named as its chart names it."""

    name: str
    # Only a schedule in the cron grammar is kept.
    schedule: str | None = None
    state: CronJobState
    running: bool = False
    last_scheduled_at: datetime | None = None
    last_successful_at: datetime | None = None
    # When its most recent failed run, of those Kubernetes still keeps, failed.
    last_failed_at: datetime | None = None


class BackupFailureRead(PydanticBaseModel):
    """An Agent whose scheduled backups failed in the failure window. The failure text is not carried."""

    agent: AgentRefRead
    failures: int
    last_failed_at: datetime
    # As on `OverdueBackupRead`.
    storage_refusal: StorageRefusal | None = None


class OverdueBackupRead(PydanticBaseModel):
    """A running Agent with no successful scheduled backup for two intervals or more."""

    agent: AgentRefRead
    # None when it never had one.
    last_backup_at: datetime | None = None
    # Why the schedule's next backup of it would be refused for storage now, a fixed word.
    # None when it would not be.
    storage_refusal: StorageRefusal | None = None


class HeldUpBackupRead(PydanticBaseModel):
    """A running Agent whose scheduled backup is due but would be refused for storage now."""

    agent: AgentRefRead
    # None when it never had one.
    last_backup_at: datetime | None = None
    storage_refusal: StorageRefusal


class ScheduledBackupsRead(PydanticBaseModel):
    """Whether the scheduled backups of running Agents are happening, from the database."""

    enabled: bool = False
    interval_minutes: int = 0
    # The window `failed` covers.
    failure_window_hours: int = 24
    # Running Agents, which are the ones the schedule backs up.
    running_agents: int = 0
    # How many Agents fail or are overdue. When every backup fails at once (a full volume
    # quota, say) that is the news, so only the worst few are named in the lists below.
    failed_total: int = 0
    overdue_total: int = 0
    # Agents that neither fail nor are overdue yet, but whose due backup storage would refuse.
    held_up_total: int = 0
    # Across all three, the Agents whose next backup restore point storage would refuse.
    storage_refused_total: int = 0
    # Most failures first. An Agent is named in one list only: the first it belongs in.
    failed: list[BackupFailureRead] = Field(default_factory=list)
    # Never backed up first, then the longest without one.
    overdue: list[OverdueBackupRead] = Field(default_factory=list)
    # Never backed up first, then the longest without one.
    held_up: list[HeldUpBackupRead] = Field(default_factory=list)


class FiringAlertRead(PydanticBaseModel):
    """A firing alert from the monitoring chart's own rules: its name and severity only."""

    name: str
    severity: str | None = None
    agent: AgentRefRead | None = None


class CapacitySource(str, enum.Enum):
    # Read from the namespace's ResourceQuota: the cluster's own figures.
    QUOTA = "quota"
    # A ceiling a Platform Administrator entered, against what the API counts itself.
    ENTERED = "entered"


class CapacityLevel(str, enum.Enum):
    OK = "ok"
    WARNING = "warning"
    CRITICAL = "critical"
    # Above an entered ceiling. A quota cannot be exceeded, so the ceiling is out of date.
    CEILING_OUT_OF_DATE = "ceiling_out_of_date"
    # No ceiling, or nothing known to compare with it.
    UNKNOWN = "unknown"


class CapacityUnit(str, enum.Enum):
    BYTES = "bytes"
    CORES = "cores"
    COUNT = "count"


class CapacityLineRead(PydanticBaseModel):
    """One quota line, named as the quota names it (`requests.storage`, `pods`, ...)."""

    resource: str
    unit: CapacityUnit
    source: CapacitySource
    used: float | None = None
    hard: float | None = None
    ratio: float | None = None
    # The highest `used` reached over the last `peak_window_hours`, from kube-state-metrics,
    # for the lines it can count (CPU, memory and pods). None when it is not known.
    peak: float | None = None
    peak_ratio: float | None = None
    level: CapacityLevel


class VolumeGroup(str, enum.Enum):
    INFRASTRUCTURE = "infrastructure"
    ACTIVE_AGENTS = "active_agents"
    STOPPED_AGENTS = "stopped_agents"
    RESTORE_POINTS = "restore_points"
    # An Agent's claim with no live Agent behind it. It still counts against the quota.
    ORPHANED = "orphaned"


class VolumeGroupRead(PydanticBaseModel):
    group: VolumeGroup
    claims: int = 0
    requested_bytes: int = 0


class VolumeClaimRead(PydanticBaseModel):
    name: str
    group: VolumeGroup
    # Bound, Pending, Lost or Terminating; anything else reads as None.
    phase: str | None = None
    requested_bytes: int | None = None
    agent: AgentRefRead | None = None
    created_at: datetime | None = None


class VolumeUsageLevel(str, enum.Enum):
    """How full a volume is, at the same thresholds as the capacity lines."""

    OK = "ok"
    WARNING = "warning"
    CRITICAL = "critical"
    NOT_MEASURED = "not_measured"


class NotMeasuredReason(str, enum.Enum):
    # No running pod mounts it: a stopped Agent, an idle restore point, an orphan.
    NOT_MOUNTED = "not_mounted"
    # The file system is far larger than the claim, as on storage that does not enforce
    # sizes (local-path, NFS without quotas): the figure would be the host's disk.
    SIZE_NOT_ENFORCED = "size_not_enforced"
    # Mounted, but neither the kubelet nor the Agent's health server gave a figure.
    NO_READING = "no_reading"


class VolumeUsageSource(str, enum.Enum):
    KUBELET = "kubelet"
    # The Agent's own health server. It can only speak for its own volume.
    AGENT = "agent"
    # Beside a platform service: the monitoring chart's volume-stats sidecar, or Garage's own
    # disk figures (AF-544). Only ever for a platform volume.
    PLATFORM = "platform"


class VolumeUsageRead(PydanticBaseModel):
    """How full one claim's volume is, as its storage reports it. Figures are None when not measured."""

    name: str
    group: VolumeGroup
    agent: AgentRefRead | None = None
    requested_bytes: int | None = None
    size_bytes: int | None = None
    used_bytes: int | None = None
    available_bytes: int | None = None
    # Used over used plus available, as `df` shows it: blocks reserved for root count for neither.
    used_ratio: float | None = None
    level: VolumeUsageLevel
    not_measured: NotMeasuredReason | None = None
    source: VolumeUsageSource | None = None
    # Set when the figures are the last the Agent reported before it stopped, not a reading of now.
    last_measured_at: datetime | None = None


class NodeDiskRead(PydanticBaseModel):
    """How full a node's disk is, where its volumes are on storage that doesn't enforce sizes:
    each of them reports the disk instead of itself. The fullest figure on the node, and the
    volume that reported it (AF-544)."""

    node: str
    claim: str
    size_bytes: int
    used_bytes: int
    available_bytes: int
    used_ratio: float
    level: VolumeUsageLevel


class PlatformVolumeUsageRead(PydanticBaseModel):
    """How full the platform's own volumes are, and the disks of nodes whose volumes can't say."""

    volumes: list[VolumeUsageRead] = Field(default_factory=list)
    nodes: list[NodeDiskRead] = Field(default_factory=list)


class VolumeAllocationRead(PydanticBaseModel):
    total_claims: int = 0
    total_requested_bytes: int = 0
    groups: list[VolumeGroupRead] = Field(default_factory=list)
    # Only the claims that are not Bound. A Bound orphan is listed with the leftover objects.
    attention: list[VolumeClaimRead] = Field(default_factory=list)
    # Every claim's fill, fullest first and those not measured last.
    usage: list[VolumeUsageRead] = Field(default_factory=list)


class RestorePointStorageTarget(str, enum.Enum):
    """Where new restore point archives go."""

    PVC = "pvc"
    GARAGE = "garage"


class GarageStorageRead(PydanticBaseModel):
    """The disk of the in-cluster Garage, which holds Agent artifacts and restore point archives.

    The figures are of its fullest node, since a write can land on any of them. None when
    they could not be read.
    """

    # Where new restore point archives go. Captures into Garage are refused once it would
    # keep less than `min_free_bytes` free.
    restore_point_storage: RestorePointStorageTarget
    total_bytes: int | None = None
    available_bytes: int | None = None
    used_bytes: int | None = None
    ratio: float | None = None
    min_free_bytes: int = 0
    # Restore point archives in Garage across every Agent, from the database.
    restore_points: int = 0
    restore_point_bytes: int = 0
    # Moving restore points off their volumes: whether it runs, how many are still on a
    # volume, being moved, stopped after their last allowed attempt (an operator has to
    # look), and moved but still holding their old volume for the grace period.
    transfer_enabled: bool = False
    restore_points_on_volumes: int = 0
    restore_points_moving: int = 0
    transfers_stopped: int = 0
    old_volumes_kept: int = 0
    level: CapacityLevel = CapacityLevel.UNKNOWN


class WorkloadKind(str, enum.Enum):
    AGENT = "agent"
    RESTORE_POINT = "restore_point"
    INFRASTRUCTURE = "infrastructure"


class PodIssueRead(PydanticBaseModel):
    """A pod that is not ready, has stopped on a known failure, or keeps restarting."""

    pod_name: str
    workload_name: str | None = None
    kind: WorkloadKind
    agent: AgentRefRead | None = None
    phase: str | None = None
    ready: bool
    # Unschedulable: no node has room for it, or none matches it.
    unschedulable: bool = False
    # Restarts since the pod was created. Never reset, so a high count may be old news.
    restart_count: int = 0
    # Restarts within the restart window, from kube-state-metrics. None when not known.
    restarts_in_window: int | None = None
    repeatedly_restarting: bool = False
    # A container ran out of memory within the restart window.
    oom_killed: bool = False
    waiting_reason: str | None = None
    termination_reason: str | None = None
    last_restart_at: datetime | None = None
    created_at: datetime | None = None


class WorkloadsRead(PydanticBaseModel):
    pods_total: int = 0
    pods_ready: int = 0
    issues: list[PodIssueRead] = Field(default_factory=list)


class UnhealthyRuntimeRead(PydanticBaseModel):
    """An Agent whose healthz says its runtime is not working, whatever its pod says."""

    agent: AgentRefRead
    pod_ready: bool | None = None
    # False when the runtime has never connected since the pod started, True when it lost
    # a connection it had, None when the healthz server does not report it.
    ever_connected: bool | None = None


class FailedAgentRead(PydanticBaseModel):
    """An Agent in ERROR with the fixed-copy summary of its stored failure."""

    agent: AgentRefRead
    code: str | None = None
    summary: str | None = None
    # Only a detail matching its category's grammar: a quota line and quantities, a
    # LimitRange bound, a denied verb and resource kind, or a fixed exception name.
    detail: str | None = None
    updated_at: datetime


class WarningEventRead(PydanticBaseModel):
    reason: str
    object_kind: str | None = None
    object_name: str | None = None
    agent: AgentRefRead | None = None
    count: int = 1
    last_seen: datetime | None = None
    explanation: str
    detail: str | None = None


class IdleAgentRead(PydanticBaseModel):
    """A running or stopped Agent no one has written to for `idle_after_days`: a cleanup candidate.

    What it holds is what deleting it would free. A figure that could not be read is None.
    """

    agent: AgentRefRead
    # The newest message a person sent it. None when no one ever has.
    last_user_message_at: datetime | None = None
    # Its newest model call, for context. The platform wakes Agents on its own, so a recent
    # call with no user message does not make an Agent in use.
    last_call_at: datetime | None = None
    holds_pod: bool | None = None
    volume_claims: int | None = None
    requested_bytes: int | None = None
    restore_points: int = 0
    restore_point_bytes: int = 0


class HealthSection(str, enum.Enum):
    """The parts of the page beside its overview, each read by its own request."""

    AGENTS = "agents"
    WORKLOADS = "workloads"
    STORAGE = "storage"


class SectionRead(PydanticBaseModel):
    """What every part of the page says about itself."""

    observed_at: datetime
    namespace: str
    # Only the sources this part read.
    sources: list[EnvironmentSourceRead] = Field(default_factory=list)


class EnvironmentStatusRead(SectionRead):
    """Whether the environment is healthy, and where to look when it is not.

    The worst of every part, so it reads what they all read; it has its own request so the
    overview never waits for it.
    """

    level: HealthLevel
    # The other parts that hold something behind the level.
    attention: list[HealthSection] = Field(default_factory=list)


class EnvironmentHealthRead(SectionRead):
    """The overview: the namespace's capacity, the platform's services and the alerts firing."""

    # The window each capacity line's `peak` covers.
    peak_window_hours: int
    # The build the platform's services run, when their Deployments carry one.
    deployed: DeployedVersionRead | None = None
    # The quota ceilings as entered, so the page can edit them whichever source `capacity` used.
    ceilings: ResourceLimitsRead = Field(default_factory=ResourceLimitsRead)
    services: list[CoreServiceRead] = Field(default_factory=list)
    alerts: list[FiringAlertRead] = Field(default_factory=list)
    capacity: list[CapacityLineRead] = Field(default_factory=list)


# A list in the parts below carries at most `LIST_LIMIT` rows, worst first; the totals say how
# many there are.


class AgentTotalsRead(PydanticBaseModel):
    failed_agents: int = 0
    unhealthy_runtimes: int = 0
    idle_agents: int = 0


class AgentsHealthRead(SectionRead):
    unhealthy_runtimes: list[UnhealthyRuntimeRead] = Field(default_factory=list)
    failed_agents: list[FailedAgentRead] = Field(default_factory=list)
    backups: ScheduledBackupsRead = Field(default_factory=ScheduledBackupsRead)
    idle_agents: list[IdleAgentRead] = Field(default_factory=list)
    # How long without a user message before an Agent is listed in `idle_agents`.
    idle_after_days: int = 14
    totals: AgentTotalsRead = Field(default_factory=AgentTotalsRead)


class WorkloadTotalsRead(PydanticBaseModel):
    pod_issues: int = 0
    events: int = 0


class WorkloadsHealthRead(SectionRead):
    # The window a pod's `restarts_in_window` and `oom_killed` cover.
    restart_window_days: int
    workloads: WorkloadsRead = Field(default_factory=WorkloadsRead)
    cron_jobs: list[CronJobRead] = Field(default_factory=list)
    # The job engine's dashboard, where the platform's own jobs and their runs are, since the
    # cluster's CronJobs no longer show them. Deployment configuration, not read from the
    # cluster; null where the environment gives it no address.
    job_engine_dashboard_url: str | None = None
    events: list[WarningEventRead] = Field(default_factory=list)
    totals: WorkloadTotalsRead = Field(default_factory=WorkloadTotalsRead)


class LeftoverVerdict(str, enum.Enum):
    """The leftover report's verdict on a deleted Agent's objects
    (docs/features/agents.md#leftover-report)."""

    # The Agent's row is deleted, or there is no row but an `agent.deleted` event.
    LEFTOVER = "leftover"
    # No row and no event: nothing proves the Agent gone, so nothing may remove its objects.
    NO_PROOF = "no_proof"


class LeftoverKind(str, enum.Enum):
    DEPLOYMENT = "deployment"
    SERVICE = "service"
    VOLUME = "volume"
    CONFIG_MAP = "config_map"
    SECRET = "secret"


class LeftoverAgentRead(PydanticBaseModel):
    """A deleted Agent's objects still in the namespace. Only its id is known: it is not live."""

    agent_id: UUID
    verdict: LeftoverVerdict
    kinds: list[LeftoverKind] = Field(default_factory=list)


class LeftoversRead(PydanticBaseModel):
    """Deleted Agents' objects. Deployments, Services and volumes are judged on each load;
    ConfigMaps and Secrets are as the last leftover report found them, at `reported_at`
    (None: no report has run)."""

    reported_at: datetime | None = None
    agents: list[LeftoverAgentRead] = Field(default_factory=list)


class StorageTotalsRead(PydanticBaseModel):
    volume_claims: int = 0
    volume_usage: int = 0
    leftovers: int = 0


class StorageHealthRead(SectionRead):
    volumes: VolumeAllocationRead = Field(default_factory=VolumeAllocationRead)
    leftovers: LeftoversRead = Field(default_factory=LeftoversRead)
    garage: GarageStorageRead | None = None
    totals: StorageTotalsRead = Field(default_factory=StorageTotalsRead)
