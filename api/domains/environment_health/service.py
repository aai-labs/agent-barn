import logging
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID

from injector import inject, singleton
from kubernetes.client import (
    V1Deployment,
    V1Job,
    V1PersistentVolumeClaim,
    V1Pod,
    V1ReplicaSet,
    V1ResourceQuota,
    V1Service,
    V1StatefulSet,
)

from api.core.config import Config
from api.domains.activity.service import ActivityService
from api.domains.agents.leftover_report import LeftoverFinder, ObjectKind
from api.domains.agents.models import PlatformAgentIdentity
from api.domains.agents.repository import AgentRepository
from api.domains.conversations.service import ConversationService
from api.domains.environment_health import cluster, volume_usage
from api.domains.environment_health.history import RecentRead
from api.domains.environment_health.models import (
    AgentsHealthRead,
    AgentTotalsRead,
    CapacityLevel,
    CapacityLineRead,
    CoreServiceRead,
    CronJobRead,
    CronJobState,
    DeployedVersionRead,
    EnvironmentHealthRead,
    EnvironmentSource,
    EnvironmentSourceRead,
    EnvironmentStatusRead,
    FailedAgentRead,
    FiringAlertRead,
    GarageStorageRead,
    HealthLevel,
    HealthSection,
    IdleAgentRead,
    LeftoverAgentRead,
    LeftoverKind,
    LeftoversRead,
    LeftoverVerdict,
    PlatformVolumeUsageRead,
    RolloutState,
    ScheduledBackupsRead,
    SourceState,
    StorageHealthRead,
    StorageTotalsRead,
    UnhealthyRuntimeRead,
    VolumeAllocationRead,
    VolumeGroup,
    VolumeUsageLevel,
    VolumeUsageRead,
    WarningEventRead,
    WorkloadsHealthRead,
    WorkloadsRead,
    WorkloadTotalsRead,
)
from api.domains.environment_health.reads import ConcurrentReads, timed
from api.domains.environment_health.reads import kubelet_summaries as read_summaries
from api.domains.environment_health.repository import EnvironmentHealthRepository
from api.domains.resource_limits.models import ResourceLimitsRead
from api.domains.resource_limits.service import ResourceLimitsService
from api.domains.resource_usage.models import NamespacePeaksRead, PlatformCapacityRead
from api.domains.resource_usage.platform_service import PlatformResourceUsageService
from api.domains.restore_points.service import RestorePointService
from api.infrastructure.prometheus.client import PrometheusError, PrometheusSample
from api.infrastructure.s3.provisioner import GarageDiskSpace

logger = logging.getLogger(__name__)

# How far back each capacity line's peak looks: long enough to hold a day of cron schedules.
PEAK_WINDOW_HOURS = 24
RESTART_WINDOW_DAYS = cluster.RESTART_HISTORY_WINDOW.days
# How far back a failed scheduled backup is news.
BACKUP_FAILURE_WINDOW_HOURS = 24
# How long with no message from a person before a running or stopped Agent is a cleanup candidate.
IDLE_AFTER_DAYS = 14
# Threads for the reads behind the volume alerts.
_VOLUME_WORKERS = 8


def sections_needing_attention(
    *,
    workloads: WorkloadsRead,
    unhealthy_runtimes: Sequence[UnhealthyRuntimeRead],
    failed_agents: Sequence[FailedAgentRead],
    volumes: VolumeAllocationRead,
    events: Sequence[WarningEventRead],
    cron_jobs: Sequence[CronJobRead],
    backups: ScheduledBackupsRead,
    garage: GarageStorageRead | None,
    garage_state: SourceState | None,
) -> list[HealthSection]:
    """The parts of the page with something in them that needs a look, so the overview can point there."""
    needs: dict[HealthSection, object] = {
        HealthSection.AGENTS: unhealthy_runtimes
        or failed_agents
        or backups.failed_total
        or backups.overdue_total
        or backups.held_up_total,
        HealthSection.WORKLOADS: workloads.issues
        or events
        or any(cron.state in {CronJobState.FAILING, CronJobState.STALLED} for cron in cron_jobs),
        # A stopped Agent's last figure is no reading of now: nothing writes to it.
        # An orphaned claim still needs a look; the leftover objects list it.
        HealthSection.STORAGE: volumes.attention
        or any(group.group == VolumeGroup.ORPHANED and group.claims for group in volumes.groups)
        or any(
            row.level in {VolumeUsageLevel.WARNING, VolumeUsageLevel.CRITICAL} and row.last_measured_at is None
            for row in volumes.usage
        )
        or (garage is not None and garage.level in {CapacityLevel.WARNING, CapacityLevel.CRITICAL})
        # Its disk is the storage part's, though the Agents part says when it could not be read too.
        or garage_state == SourceState.UNAVAILABLE,
    }
    return [section for section, needed in needs.items() if needed]


def overall_level(
    *,
    sources: dict[EnvironmentSource, SourceState],
    services: Sequence[CoreServiceRead],
    capacity: Sequence[CapacityLineRead],
    workloads: WorkloadsRead,
    unhealthy_runtimes: Sequence[UnhealthyRuntimeRead],
    failed_agents: Sequence[FailedAgentRead],
    alerts: Sequence[FiringAlertRead],
    volumes: VolumeAllocationRead,
    events: Sequence[WarningEventRead],
    deployed: DeployedVersionRead | None,
    cron_jobs: Sequence[CronJobRead],
    backups: ScheduledBackupsRead,
    garage: GarageStorageRead | None,
) -> HealthLevel:
    """The worst of what the page shows.

    Critical when a platform service has no ready replica, a quota line or Garage's disk is
    at or past 90%, a platform volume is at or past 90% full, or a critical alert is firing.
    An Agent's volume filling up stops only that Agent, so it is a warning however full it
    is, and a stopped Agent's last figure is none at all: nothing writes to it while it is
    stopped. A warning for anything else that needs a look; when Prometheus could not
    answer, since a critical alert may be firing unseen; when Garage could not answer, since
    artifacts and restore points need it; and when some
    services are left on an older build with no rollout under way. Unknown when
    neither pods nor Deployments could be read, since nothing else says whether the platform runs.
    """
    if (
        sources.get(EnvironmentSource.PODS) != SourceState.AVAILABLE
        and sources.get(EnvironmentSource.DEPLOYMENTS) != SourceState.AVAILABLE
    ):
        return HealthLevel.UNKNOWN
    if (
        any(service.level == HealthLevel.CRITICAL for service in services)
        or any(line.level == CapacityLevel.CRITICAL for line in capacity)
        or any(alert.severity == "critical" for alert in alerts)
        or any(
            row.group == VolumeGroup.INFRASTRUCTURE and row.level == VolumeUsageLevel.CRITICAL for row in volumes.usage
        )
        or (garage is not None and garage.level == CapacityLevel.CRITICAL)
    ):
        return HealthLevel.CRITICAL
    if (
        sources.get(EnvironmentSource.PROMETHEUS) == SourceState.UNAVAILABLE
        or any(service.level == HealthLevel.WARNING for service in services)
        or any(line.level in {CapacityLevel.WARNING, CapacityLevel.CEILING_OUT_OF_DATE} for line in capacity)
        or alerts
        or sections_needing_attention(
            workloads=workloads,
            unhealthy_runtimes=unhealthy_runtimes,
            failed_agents=failed_agents,
            volumes=volumes,
            events=events,
            cron_jobs=cron_jobs,
            backups=backups,
            garage=garage,
            garage_state=sources.get(EnvironmentSource.GARAGE),
        )
        or (
            deployed is not None and deployed.mixed and not any(s.rollout == RolloutState.IN_PROGRESS for s in services)
        )
    ):
        return HealthLevel.WARNING
    return HealthLevel.OK


def _source_rows(sources: dict[EnvironmentSource, SourceState]) -> list[EnvironmentSourceRead]:
    return [EnvironmentSourceRead(source=source, state=state) for source, state in sources.items()]


@dataclass(frozen=True)
class _OverviewReads:
    """The overview's reads, started: each answers when called."""

    pods: Callable[[], list[V1Pod] | None]
    deployments: Callable[[], list[V1Deployment] | None]
    stateful_sets: Callable[[], list[V1StatefulSet] | None]
    replica_sets: Callable[[], list[V1ReplicaSet] | None]
    claims: Callable[[], list[V1PersistentVolumeClaim] | None]
    kube_services: Callable[[], list[V1Service] | None]
    quotas: Callable[[], list[V1ResourceQuota] | None]
    alerts: Callable[[], list[PrometheusSample] | None]
    peaks: Callable[[], NamespacePeaksRead]
    usage: Callable[[], PlatformCapacityRead]


@dataclass(frozen=True)
class _Overview:
    """What the overview shows, and the pods and claims the level reads again."""

    pods: list[V1Pod] | None
    claims: list[V1PersistentVolumeClaim] | None
    services: list[CoreServiceRead]
    deployed: DeployedVersionRead | None
    alerts: list[FiringAlertRead]
    ceilings: ResourceLimitsRead
    capacity: list[CapacityLineRead]


@inject
@singleton
@dataclass
class EnvironmentHealthService:
    """The health and capacity of the namespace the platform runs in, for Platform Administrators.

    Read-only, and Platform Oversight Data under
    `docs/adr/2026-10-20-environment-health-as-platform-oversight-data.md`. Authorization is
    the route's `require_platform_admin`; nothing here re-scopes by membership, because a
    Platform Administrator deliberately has none.

    Each source is read on its own. One that is refused or cannot answer leaves its part of
    the page empty and says so in `sources`; the rest of the page still renders. Agents and
    Organizations are named from the database, never from a label.
    """

    repository: EnvironmentHealthRepository
    agent_repository: AgentRepository
    leftover_finder: LeftoverFinder
    # Composed as services, never through their repositories, as the stats service does.
    resource_limits_service: ResourceLimitsService
    platform_usage_service: PlatformResourceUsageService
    restore_point_service: RestorePointService
    conversation_service: ConversationService
    activity_service: ActivityService
    config: Config
    # Peaks with no figure at all are a failed read, which the next load asks for again.
    _peaks: RecentRead[NamespacePeaksRead] = field(
        init=False,
        default_factory=lambda: RecentRead(lambda peaks: peaks != NamespacePeaksRead(window_hours=PEAK_WINDOW_HOURS)),
    )
    _restarts: RecentRead[list[PrometheusSample]] = field(init=False, default_factory=RecentRead)

    def get_overview(self) -> EnvironmentHealthRead:
        """The namespace's capacity, the platform's services and the alerts firing.

        Only what the overview shows: the level, which needs every part, is `get_status`, so
        the slow history and every node's kubelet never hold this one.
        """
        now = datetime.now(UTC)
        identities = self._identities()
        with ConcurrentReads(self.repository) as reads:
            overview = self._settle_overview(self._start_overview(reads, now), now, identities)
        return EnvironmentHealthRead(
            observed_at=now,
            namespace=self.repository.namespace,
            sources=_source_rows(reads.sources),
            peak_window_hours=PEAK_WINDOW_HOURS,
            deployed=overview.deployed,
            ceilings=overview.ceilings,
            services=overview.services,
            alerts=overview.alerts,
            capacity=overview.capacity,
        )

    def get_status(self) -> EnvironmentStatusRead:
        """Whether the environment is healthy, and which parts hold something behind that.

        The level is the worst of every part, so this reads what the other parts read, all but
        what never decides it: the idle Agents and a stopped Agent's last volume figure.
        """
        now = datetime.now(UTC)
        repository = self.repository
        identities = self._identities()
        with ConcurrentReads(repository) as reads:
            started = self._start_overview(reads, now)
            crons_read = reads.cluster(EnvironmentSource.CRON_JOBS, repository.cron_jobs)
            jobs_read = reads.cluster(EnvironmentSource.JOBS, repository.jobs)
            events_read = reads.cluster(EnvironmentSource.EVENTS, repository.warning_events)
            runtime_read = reads.prometheus("runtime_health", lambda: repository.runtime_health(at=now))
            restarts_read = reads.prometheus("restart_history", lambda: self._restart_history(now), times_itself=True)
            agent_volumes_read = reads.prometheus("agent_volumes", lambda: repository.agent_volumes(at=now))
            platform_volumes_read = reads.prometheus("platform_volumes", lambda: repository.platform_volumes(at=now))
            garage_read = self._start_garage(reads)

            overview = self._settle_overview(started, now, identities)
            kubelet_read = reads.kubelets(overview.pods)
            crons, jobs, events = crons_read(), jobs_read(), events_read()
            runtime_samples, restart_samples = runtime_read(), restarts_read()
            agent_volume_samples, platform_volume_samples = agent_volumes_read(), platform_volumes_read()
            kubelet_summaries = kubelet_read()
            garage = garage_read()

        pods = overview.pods
        workloads = self._workloads(now, identities, pods, jobs, restart_samples)
        unhealthy = cluster.unhealthy_runtimes(
            runtime_samples or [], identities, cluster.agent_pod_readiness(pods or [])
        )
        failed = self._failed_agents()
        volumes = self._volumes(
            overview.claims,
            identities,
            pods,
            kubelet_summaries=kubelet_summaries,
            agent_samples=agent_volume_samples or [],
            last_samples=[],
            platform_samples=platform_volume_samples or [],
        )
        warnings = cluster.warning_events(events or [], identities, now)
        cron_jobs = cluster.cron_jobs(crons, jobs or [], now) if crons is not None else []
        backups = self._backups(now, identities)
        return EnvironmentStatusRead(
            observed_at=now,
            namespace=repository.namespace,
            sources=_source_rows(reads.sources),
            level=overall_level(
                sources=reads.sources,
                services=overview.services,
                capacity=overview.capacity,
                workloads=workloads,
                unhealthy_runtimes=unhealthy,
                failed_agents=failed,
                alerts=overview.alerts,
                volumes=volumes,
                events=warnings,
                deployed=overview.deployed,
                cron_jobs=cron_jobs,
                backups=backups,
                garage=garage,
            ),
            attention=sections_needing_attention(
                workloads=workloads,
                unhealthy_runtimes=unhealthy,
                failed_agents=failed,
                volumes=volumes,
                events=warnings,
                cron_jobs=cron_jobs,
                backups=backups,
                garage=garage,
                garage_state=reads.sources.get(EnvironmentSource.GARAGE),
            ),
        )

    def _start_overview(self, reads: ConcurrentReads, now: datetime) -> _OverviewReads:
        """The overview's reads, started; `get_status` starts its own beside them."""
        repository = self.repository
        return _OverviewReads(
            pods=reads.cluster(EnvironmentSource.PODS, repository.pods),
            deployments=reads.cluster(EnvironmentSource.DEPLOYMENTS, repository.deployments),
            stateful_sets=reads.cluster(EnvironmentSource.STATEFUL_SETS, repository.stateful_sets),
            replica_sets=reads.cluster(EnvironmentSource.REPLICA_SETS, repository.replica_sets),
            claims=reads.cluster(EnvironmentSource.VOLUME_CLAIMS, repository.volume_claims),
            kube_services=reads.cluster(EnvironmentSource.SERVICES, repository.services),
            quotas=reads.cluster(EnvironmentSource.RESOURCE_QUOTAS, repository.resource_quotas),
            alerts=reads.prometheus("firing_alerts", lambda: repository.firing_alerts(at=now)),
            peaks=reads.start("capacity_peaks", lambda: self._capacity_peaks(now), times_itself=True),
            usage=reads.start("capacity_now", lambda: self.platform_usage_service.namespace_capacity(now)),
        )

    def _settle_overview(
        self, started: _OverviewReads, now: datetime, identities: dict[UUID, PlatformAgentIdentity]
    ) -> _Overview:
        pods, claims = started.pods(), started.claims()
        services = cluster.core_services(
            started.deployments() or [], started.stateful_sets() or [], started.replica_sets()
        )
        ceilings = timed("ceilings", self.resource_limits_service.get_limits)
        capacity = self._capacity(
            ceilings, started.peaks(), started.usage(), started.quotas(), claims, pods, started.kube_services()
        )
        return _Overview(
            pods=pods,
            claims=claims,
            services=services,
            deployed=cluster.deployed_version(services),
            alerts=cluster.firing_alerts(started.alerts() or [], identities),
            ceilings=ceilings,
            capacity=capacity,
        )

    def get_agents(self) -> AgentsHealthRead:
        """Agents that failed or lost their runtime, their scheduled backups, and the idle ones."""
        now = datetime.now(UTC)
        repository = self.repository
        identities = self._identities()
        with ConcurrentReads(repository) as reads:
            pods_read = reads.cluster(EnvironmentSource.PODS, repository.pods)
            claims_read = reads.cluster(EnvironmentSource.VOLUME_CLAIMS, repository.volume_claims)
            runtime_read = reads.prometheus("runtime_health", lambda: repository.runtime_health(at=now))
            # Whether storage holds a backup up is worked out from this same reading, further down.
            garage_read = (
                self._start_garage_disk(reads) if self.restore_point_service.scheduled_backups_use_garage else None
            )
            pods, claims, runtime_samples = pods_read(), claims_read(), runtime_read()
            if garage_read is not None:
                garage_read()

        unhealthy = cluster.unhealthy_runtimes(
            runtime_samples or [], identities, cluster.agent_pod_readiness(pods or [])
        )
        failed = self._failed_agents()
        idle = timed("idle_agents", lambda: self._idle_agents(now, identities, pods, claims))
        limit = cluster.LIST_LIMIT
        return AgentsHealthRead(
            observed_at=now,
            namespace=repository.namespace,
            sources=_source_rows(reads.sources),
            unhealthy_runtimes=unhealthy[:limit],
            failed_agents=failed[:limit],
            backups=self._backups(now, identities),
            idle_agents=idle[:limit],
            idle_after_days=IDLE_AFTER_DAYS,
            totals=AgentTotalsRead(failed_agents=len(failed), unhealthy_runtimes=len(unhealthy), idle_agents=len(idle)),
        )

    def get_workloads(self) -> WorkloadsHealthRead:
        """Pods that need a look, the scheduled jobs, and what the cluster has been warning about."""
        now = datetime.now(UTC)
        repository = self.repository
        identities = self._identities()
        with ConcurrentReads(repository) as reads:
            pods_read = reads.cluster(EnvironmentSource.PODS, repository.pods)
            crons_read = reads.cluster(EnvironmentSource.CRON_JOBS, repository.cron_jobs)
            jobs_read = reads.cluster(EnvironmentSource.JOBS, repository.jobs)
            events_read = reads.cluster(EnvironmentSource.EVENTS, repository.warning_events)
            # These only name the workload a warning is about.
            deployments_read = reads.cluster(EnvironmentSource.DEPLOYMENTS, repository.deployments)
            stateful_sets_read = reads.cluster(EnvironmentSource.STATEFUL_SETS, repository.stateful_sets)
            replica_sets_read = reads.cluster(EnvironmentSource.REPLICA_SETS, repository.replica_sets)
            restarts_read = reads.prometheus("restart_history", lambda: self._restart_history(now), times_itself=True)
            pods, crons, jobs, events = pods_read(), crons_read(), jobs_read(), events_read()
            owners = cluster.workload_owners(
                deployments=deployments_read() or [],
                stateful_sets=stateful_sets_read() or [],
                cron_jobs=crons or [],
                replica_sets=replica_sets_read() or [],
                jobs=jobs or [],
                pods=pods or [],
            )
            restart_samples = restarts_read()

        workloads = self._workloads(now, identities, pods, jobs, restart_samples)
        warnings = cluster.warning_events(events or [], identities, now, owners=owners)
        limit = cluster.LIST_LIMIT
        return WorkloadsHealthRead(
            observed_at=now,
            namespace=repository.namespace,
            sources=_source_rows(reads.sources),
            restart_window_days=RESTART_WINDOW_DAYS,
            workloads=workloads.model_copy(update={"issues": workloads.issues[:limit]}),
            cron_jobs=cluster.cron_jobs(crons, jobs or [], now) if crons is not None else [],
            job_engine_dashboard_url=self.config.job_engine_dashboard_url.strip() or None,
            events=warnings[:limit],
            totals=WorkloadTotalsRead(pod_issues=len(workloads.issues), events=len(warnings)),
        )

    def get_storage(self) -> StorageHealthRead:
        """What the volume claims ask for, by owner, how full each volume is, Garage's disk, and deleted Agents' leftovers."""
        now = datetime.now(UTC)
        repository = self.repository
        identities = self._identities()
        with ConcurrentReads(repository) as reads:
            pods_read = reads.cluster(EnvironmentSource.PODS, repository.pods)
            claims_read = reads.cluster(EnvironmentSource.VOLUME_CLAIMS, repository.volume_claims)
            # These only find the objects deleted Agents left behind.
            deployments_read = reads.cluster(EnvironmentSource.DEPLOYMENTS, repository.deployments)
            services_read = reads.cluster(EnvironmentSource.SERVICES, repository.services)
            agent_read = reads.prometheus("agent_volumes", lambda: repository.agent_volumes(at=now))
            # Only a stopped Agent's figure depends on it, so a failure leaves monitoring available.
            last_read = reads.prometheus(
                "last_agent_volumes", lambda: repository.last_agent_volumes(at=now), optional=True
            )
            platform_read = reads.prometheus("platform_volumes", lambda: repository.platform_volumes(at=now))
            garage_read = self._start_garage(reads)
            pods, claims = pods_read(), claims_read()
            kubelet_read = reads.kubelets(pods)
            volumes = self._volumes(
                claims,
                identities,
                pods,
                kubelet_summaries=kubelet_read(),
                agent_samples=agent_read() or [],
                last_samples=last_read() or [],
                platform_samples=platform_read() or [],
            )
            leftovers = self._leftovers(now, deployments_read(), services_read(), claims)
            garage = garage_read()

        limit = cluster.LIST_LIMIT
        return StorageHealthRead(
            observed_at=now,
            namespace=repository.namespace,
            sources=_source_rows(reads.sources),
            volumes=volumes.model_copy(update={"attention": volumes.attention[:limit], "usage": volumes.usage[:limit]}),
            garage=garage,
            leftovers=leftovers.model_copy(update={"agents": leftovers.agents[:limit]}),
            totals=StorageTotalsRead(
                volume_claims=len(volumes.attention), volume_usage=len(volumes.usage), leftovers=len(leftovers.agents)
            ),
        )

    def _leftovers(
        self,
        now: datetime,
        deployments: list[V1Deployment] | None,
        services: list[V1Service] | None,
        claims: list[V1PersistentVolumeClaim] | None,
    ) -> LeftoversRead:
        """Deleted Agents' objects, judged as the leftover report judges them. A list that could not
        be read adds nothing, and `sources` says so."""
        listed = [
            (ObjectKind.DEPLOYMENT, deployments or []),
            (ObjectKind.SERVICE, services or []),
            (ObjectKind.VOLUME, claims or []),
        ]
        found = timed("leftovers", lambda: self.leftover_finder.find(listed, self.repository.namespace, now))
        return LeftoversRead(
            reported_at=found.reported_at,
            agents=[
                LeftoverAgentRead(
                    agent_id=agent.agent_id,
                    verdict=LeftoverVerdict(agent.verdict.value),
                    kinds=[LeftoverKind(kind.value) for kind in agent.kinds],
                )
                for agent in found.agents
            ],
        )

    def _start_garage(self, reads: ConcurrentReads) -> Callable[[], GarageStorageRead]:
        """Garage's disk, started. What restore points take of it is known without Garage."""
        disk_read = self._start_garage_disk(reads)
        return lambda: cluster.garage_storage(
            timed("restore_points", self.restore_point_service.storage_health), disk_read()
        )

    def _start_garage_disk(self, reads: ConcurrentReads) -> Callable[[], GarageDiskSpace | None]:
        """Garage's free space, started, with how it went in the load's `sources`."""
        disk_read = reads.cluster(EnvironmentSource.GARAGE, self.restore_point_service.garage_disk_space)

        def settle() -> GarageDiskSpace | None:
            disk = disk_read()
            if disk is None and reads.sources[EnvironmentSource.GARAGE] == SourceState.AVAILABLE:
                reads.sources[EnvironmentSource.GARAGE] = SourceState.NOT_CONFIGURED
            return disk

        return settle

    def _identities(self) -> dict[UUID, PlatformAgentIdentity]:
        return cluster.identities_by_id(timed("identities", self.agent_repository.find_live_for_platform_usage))

    def _failed_agents(self) -> list[FailedAgentRead]:
        return cluster.failed_agents(timed("failed_agents", self.agent_repository.find_failed_for_platform))

    def _backups(self, now: datetime, identities: dict[UUID, PlatformAgentIdentity]) -> ScheduledBackupsRead:
        window = timedelta(hours=BACKUP_FAILURE_WINDOW_HOURS)
        return cluster.scheduled_backups(
            timed("backups", lambda: self.restore_point_service.scheduled_backup_health(now, failure_window=window)),
            identities,
            failure_window_hours=BACKUP_FAILURE_WINDOW_HOURS,
        )

    def _restart_history(self, now: datetime) -> list[PrometheusSample]:
        def read() -> list[PrometheusSample]:
            return self.repository.restart_history(at=now, window_days=RESTART_WINDOW_DAYS)

        return self._restarts.get(lambda: timed("restart_history", read))

    def _capacity_peaks(self, now: datetime) -> NamespacePeaksRead:
        def read() -> NamespacePeaksRead:
            return self.platform_usage_service.namespace_peaks(now, window_hours=PEAK_WINDOW_HOURS)

        return self._peaks.get(lambda: timed("capacity_peaks", read))

    def _workloads(
        self,
        now: datetime,
        identities: dict[UUID, PlatformAgentIdentity],
        pods: list[V1Pod] | None,
        jobs: list[V1Job] | None,
        restart_samples: list[PrometheusSample] | None,
    ) -> WorkloadsRead:
        if pods is None:
            return WorkloadsRead()
        restarts = cluster.pod_restarts(restart_samples) if restart_samples is not None else None
        workloads = cluster.workloads(pods, identities, now, restarts)
        return workloads if jobs is None else cluster.without_cron_runs(workloads, cluster.finished_cron_runs(jobs))

    def _volumes(
        self,
        claims: list[V1PersistentVolumeClaim] | None,
        identities: dict[UUID, PlatformAgentIdentity],
        pods: list[V1Pod] | None,
        *,
        kubelet_summaries: list[object],
        agent_samples: list[PrometheusSample],
        last_samples: list[PrometheusSample],
        platform_samples: list[PrometheusSample],
    ) -> VolumeAllocationRead:
        usage = self._usage_rows(
            claims or [],
            identities,
            pods or [],
            kubelet_summaries=kubelet_summaries,
            agent_samples=agent_samples,
            last_samples=last_samples,
            platform_samples=platform_samples,
        )
        return cluster.volume_allocation(claims or [], identities).model_copy(update={"usage": usage})

    def agent_volume_usage(self) -> dict[UUID, VolumeUsageRead]:
        """How full each live Agent's own volume is, measured as the page measures it.

        For the storage alerts and an Agent's storage tile. Only an Agent's own claim, never a
        restore point's or the platform's. The kubelet and a stopped Agent's last figure are
        optional, as on the page. A failed read of the pods, the claims or the Agents' figures
        raises: read as "not measured" it would look like every volume emptying at once.
        """
        now = datetime.now(UTC)
        repository = self.repository
        identities = cluster.identities_by_id(self.agent_repository.find_live_for_platform_usage())
        with ThreadPoolExecutor(max_workers=_VOLUME_WORKERS, thread_name_prefix="agent-volumes") as pool:
            pods_read = pool.submit(repository.pods)
            claims_read = pool.submit(repository.volume_claims)
            prometheus = repository.prometheus_configured
            agent_read = pool.submit(repository.agent_volumes, at=now) if prometheus else None
            last_read = pool.submit(repository.last_agent_volumes, at=now) if prometheus else None
            pods = pods_read.result()
            claims = claims_read.result()
            kubelet_reads = (
                {
                    node: pool.submit(repository.kubelet_summary, address)
                    for node, address in sorted(volume_usage.kubelet_addresses(pods).items())
                }
                if repository.kubelet_stats_enabled
                else None
            )
            agent_samples = agent_read.result() if agent_read is not None else []
            try:
                last_samples = last_read.result() if last_read is not None else []
            except PrometheusError:
                logger.warning("Agent volume usage cannot read the last figures", exc_info=True)
                last_samples = []
            kubelet_summaries = read_summaries(kubelet_reads, {}) if kubelet_reads is not None else []
        rows = self._usage_rows(
            claims,
            identities,
            pods,
            kubelet_summaries=kubelet_summaries,
            agent_samples=agent_samples,
            last_samples=last_samples,
        )
        return {
            row.agent.agent_id: row
            for row in rows
            if row.agent is not None and row.group in {VolumeGroup.ACTIVE_AGENTS, VolumeGroup.STOPPED_AGENTS}
        }

    def _usage_rows(
        self,
        claims: list[V1PersistentVolumeClaim],
        identities: dict[UUID, PlatformAgentIdentity],
        pods: list[V1Pod],
        *,
        kubelet_summaries: list[object],
        agent_samples: list[PrometheusSample],
        last_samples: list[PrometheusSample],
        platform_samples: list[PrometheusSample] | None = None,
    ) -> list[VolumeUsageRead]:
        return volume_usage.volume_usage(
            claims,
            identities,
            pods,
            kubelet=volume_usage.kubelet_volume_stats(kubelet_summaries, self.repository.namespace),
            agent=volume_usage.agent_volume_stats(agent_samples, pods),
            last=volume_usage.last_agent_volume_stats(last_samples, claims),
            platform=volume_usage.platform_volume_stats(platform_samples or []),
        )

    def platform_volume_usage(self) -> PlatformVolumeUsageRead:
        """How full the platform's own volumes are, measured as the page measures them, and the
        disk of each node whose volumes are on storage that doesn't enforce sizes (AF-544).

        For the platform storage alerts. The kubelet is optional, as on the page. A failed read of
        the pods, the claims or the platform's figures raises: read as "not measured" it would
        look like every volume emptying at once.
        """
        now = datetime.now(UTC)
        repository = self.repository
        with ThreadPoolExecutor(max_workers=_VOLUME_WORKERS, thread_name_prefix="platform-volumes") as pool:
            pods_read = pool.submit(repository.pods)
            claims_read = pool.submit(repository.volume_claims)
            prometheus = repository.prometheus_configured
            agent_read = pool.submit(repository.agent_volumes, at=now) if prometheus else None
            platform_read = pool.submit(repository.platform_volumes, at=now) if prometheus else None
            pods = pods_read.result()
            claims = claims_read.result()
            kubelet_reads = (
                {
                    node: pool.submit(repository.kubelet_summary, address)
                    for node, address in sorted(volume_usage.kubelet_addresses(pods).items())
                }
                if repository.kubelet_stats_enabled
                else None
            )
            agent_samples = agent_read.result() if agent_read is not None else []
            platform_samples = platform_read.result() if platform_read is not None else []
            kubelet_summaries = read_summaries(kubelet_reads, {}) if kubelet_reads is not None else []
        kubelet = volume_usage.kubelet_volume_stats(kubelet_summaries, repository.namespace)
        agent = volume_usage.agent_volume_stats(agent_samples, pods)
        platform = volume_usage.platform_volume_stats(platform_samples)
        rows = volume_usage.volume_usage(claims, {}, pods, kubelet=kubelet, agent=agent, last={}, platform=platform)
        return PlatformVolumeUsageRead(
            volumes=[row for row in rows if row.group == VolumeGroup.INFRASTRUCTURE],
            nodes=volume_usage.node_disks(claims, pods, kubelet=kubelet, agent=agent, platform=platform),
        )

    def _idle_agents(
        self,
        now: datetime,
        identities: dict[UUID, PlatformAgentIdentity],
        pods: list[V1Pod] | None,
        claims: list[V1PersistentVolumeClaim] | None,
    ) -> list[IdleAgentRead]:
        """Cleanup candidates. Every read is of the database except what each one holds in the cluster."""
        candidates = [agent_id for agent_id, identity in identities.items() if identity.status in cluster.IDLE_STATUSES]
        return cluster.idle_agents(
            identities,
            last_user_message=self.conversation_service.latest_inbound_times_for_platform(candidates),
            last_call=self.activity_service.latest_call_times_for_platform(candidates),
            pods=pods,
            claims=claims,
            restore_points=self.restore_point_service.ready_totals_for_platform(candidates),
            now=now,
            idle_after=timedelta(days=IDLE_AFTER_DAYS),
        )

    def _capacity(
        self,
        ceilings: ResourceLimitsRead,
        peaks: NamespacePeaksRead,
        usage: PlatformCapacityRead,
        quotas: list[V1ResourceQuota] | None,
        claims: list[V1PersistentVolumeClaim] | None,
        pods: list[V1Pod] | None,
        kube_services: list[V1Service] | None,
    ) -> list[CapacityLineRead]:
        """The namespace's quota when it can be read, otherwise the ceilings entered by hand.

        The tenant account has no `resourcequotas` rule today, so the entered ceilings are the
        usual answer (see `docs/adr/2026-10-01-capacity-limits-entered-by-hand.md`). Once the
        cluster's owners grant the read, the quota's own figures take over with no change here.
        """
        by_resource = {
            "limits.memory": cluster.as_float(peaks.limits_memory_bytes),
            "requests.memory": cluster.as_float(peaks.requests_memory_bytes),
            "limits.cpu": peaks.limits_cpu_cores,
            "requests.cpu": peaks.requests_cpu_cores,
            "pods": cluster.as_float(peaks.pods),
        }
        if quotas:
            return cluster.with_peaks(cluster.quota_lines(quotas), by_resource)
        lines = cluster.entered_lines(
            usage,
            storage_requested=cluster.storage_committed(claims) if claims is not None else None,
            pods_counted=cluster.pods_committed(pods) if pods is not None else None,
            storage_ceiling=ceilings.requests_storage_bytes,
            pods_ceiling=ceilings.pods,
            claims_counted=len(claims) if claims is not None else None,
            claims_ceiling=ceilings.persistentvolumeclaims,
            services_counted=cluster.services_committed(kube_services) if kube_services is not None else None,
            services_ceiling=ceilings.services,
        )
        return cluster.with_peaks(lines, by_resource)
