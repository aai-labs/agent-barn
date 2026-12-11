"""How full each volume is: from the kubelets, from each Agent's own health server, or the
last figures a stopped Agent reported (AF-506). Pure functions over what the cluster and
Prometheus returned, like the rest of environment health's classification in `cluster.py`.
"""

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from kubernetes.client import V1PersistentVolumeClaim, V1Pod

from api.domains.agents.models import PlatformAgentIdentity
from api.domains.environment_health.cluster import (
    CRITICAL_RATIO,
    WARN_RATIO,
    _claim_group,
    _kind,
    _name,
    agent_ref,
    quantity,
    requested_storage,
)
from api.domains.environment_health.models import (
    NodeDiskRead,
    NotMeasuredReason,
    VolumeGroup,
    VolumeUsageLevel,
    VolumeUsageRead,
    VolumeUsageSource,
    WorkloadKind,
)
from api.infrastructure.prometheus.client import PrometheusSample

# The pod volume an Agent's claim is mounted as (builders/hermes.py, builders/openclaw.py).
AGENT_DATA_VOLUME = "data"
# The Agents' health-server gauges (scripts/*/healthz-server.*), by the field each fills.
_AGENT_VOLUME_GAUGES = {
    "agent_volume_size_bytes": "size",
    "agent_volume_used_bytes": "used",
    "agent_volume_available_bytes": "available",
}
# A file system this much larger than its claim is not the claim's: storage that does not
# enforce sizes reports the host's disk. Overhead makes a real one a little smaller, and
# providers round the device up, so a little larger is still the claim.
SIZE_NOT_ENFORCED_RATIO = 1.25


@dataclass(frozen=True)
class VolumeStats:
    size: int
    used: int
    available: int


def _byte_count(value: object) -> int | None:
    """A non-negative, finite number of bytes, or None. JSON and gauges are untrusted input."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    if not math.isfinite(value) or value < 0:
        return None
    return int(value)


def _stats(size: object, used: object, available: object) -> VolumeStats | None:
    size_bytes, used_bytes, available_bytes = _byte_count(size), _byte_count(used), _byte_count(available)
    if size_bytes is None or used_bytes is None or available_bytes is None:
        return None
    return VolumeStats(size=size_bytes, used=used_bytes, available=available_bytes)


def _running(pod: V1Pod) -> bool:
    return pod.status is not None and pod.status.phase == "Running"


def kubelet_addresses(pods: Sequence[V1Pod]) -> dict[str, str]:
    """The nodes running this namespace's pods, the only kubelets worth asking, by the address to ask.

    A pod's `hostIP` is its node's address, so the nodes themselves need not be read, which
    would take a cluster-wide `get nodes`.
    """
    return {
        pod.spec.node_name: pod.status.host_ip
        for pod in pods
        if _running(pod) and pod.spec and pod.spec.node_name and pod.status and pod.status.host_ip
    }


def _mounted_claims(pod: V1Pod, volume_name: str | None = None) -> list[str]:
    volumes = (pod.spec.volumes if pod.spec else None) or []
    return [
        volume.persistent_volume_claim.claim_name
        for volume in volumes
        if volume.persistent_volume_claim is not None and (volume_name is None or volume.name == volume_name)
    ]


def kubelet_volume_stats(summaries: Iterable[object], namespace: str) -> dict[str, VolumeStats]:
    """Each claim's figures from the kubelets' stats/summary, for this namespace's claims only."""
    stats: dict[str, VolumeStats] = {}
    for summary in summaries:
        for pod in _json_list(summary, "pods"):
            for volume in _json_list(pod, "volume"):
                if not isinstance(volume, dict):
                    continue
                ref = volume.get("pvcRef")
                if not isinstance(ref, dict) or ref.get("namespace") != namespace:
                    continue
                claim = ref.get("name")
                figures = _stats(volume.get("capacityBytes"), volume.get("usedBytes"), volume.get("availableBytes"))
                if isinstance(claim, str) and figures is not None:
                    stats.setdefault(claim, figures)
    return stats


def _json_list(value: object, key: str) -> Sequence[object]:
    """`value[key]` when value is a JSON object and that is a list; empty otherwise."""
    items = value.get(key) if isinstance(value, dict) else None
    return items if isinstance(items, list) else []


def _instance_host(instance: str) -> str:
    """The address in a scrape target's `instance`, without its port: `10.42.0.7:8081`, `[fd00::7]:8081`."""
    host = instance.rsplit(":", 1)[0] if ":" in instance else instance
    return host.removeprefix("[").removesuffix("]")


def _pod_series(series: Mapping[str, dict[str, float]], pod: V1Pod) -> dict[str, float] | None:
    """The series the pod itself reported, by its address; the only one, when there is just one."""
    pod_ip = pod.status.pod_ip if pod.status else None
    for instance, figures in series.items():
        if pod_ip and _instance_host(instance) == pod_ip:
            return figures
    return next(iter(series.values())) if len(series) == 1 else None


def agent_volume_stats(samples: Iterable[PrometheusSample], pods: Sequence[V1Pod]) -> dict[str, VolumeStats]:
    """Each Agent's own figures, put on the claim its running pod mounts as its data volume.

    A sample is matched by its target's `app` label, which Prometheus takes from the Agent's
    Service and never from what the pod exports (that would land in `exported_app`). So an
    Agent can only ever speak for its own volume. During a rollout the old and new pods both
    report, so the figures come whole from the running pod's own series, never mixed.
    """
    by_app: dict[str, dict[str, dict[str, float]]] = {}
    for sample in samples:
        field_name = _AGENT_VOLUME_GAUGES.get(sample.labels.get("__name__", ""))
        app = sample.labels.get("app")
        if field_name and app:
            by_app.setdefault(app, {}).setdefault(sample.labels.get("instance", ""), {})[field_name] = sample.value
    stats: dict[str, VolumeStats] = {}
    for pod in pods:
        labels = (pod.metadata.labels if pod.metadata else None) or {}
        if not _running(pod) or _kind(labels) != WorkloadKind.AGENT:
            continue
        reported = _pod_series(by_app.get(labels.get("app", ""), {}), pod) or {}
        figures = _stats(reported.get("size"), reported.get("used"), reported.get("available"))
        if figures is None:
            continue
        for claim in _mounted_claims(pod, AGENT_DATA_VOLUME):
            stats.setdefault(claim, figures)
    return stats


# A platform volume's figures, by the field each fills: the volume-stats sidecar's gauges, and
# Garage's own disk figures, whose used is the total less what is available (AF-544).
_PLATFORM_VOLUME_GAUGES = {
    "platform_volume_size_bytes": "size",
    "platform_volume_used_bytes": "used",
    "platform_volume_available_bytes": "available",
    "garage_local_disk_total": "total",
    "garage_local_disk_avail": "available",
}


def platform_volume_stats(samples: Iterable[PrometheusSample]) -> dict[str, VolumeStats]:
    """Each platform volume's figures, by the claim the scrape labelled them with."""
    by_claim: dict[str, dict[str, float]] = {}
    for sample in samples:
        field_name = _PLATFORM_VOLUME_GAUGES.get(sample.labels.get("__name__", ""))
        claim = sample.labels.get("claim")
        if field_name and claim:
            by_claim.setdefault(claim, {})[field_name] = sample.value
    stats: dict[str, VolumeStats] = {}
    for claim, figures in by_claim.items():
        if "total" in figures and "available" in figures:
            size, available = _byte_count(figures["total"]), _byte_count(figures["available"])
            figure = (
                None
                if size is None or available is None or available > size
                else VolumeStats(size=size, used=size - available, available=available)
            )
        else:
            figure = _stats(figures.get("size"), figures.get("used"), figures.get("available"))
        if figure is not None:
            stats[claim] = figure
    return stats


@dataclass(frozen=True)
class LastVolumeStats:
    """An Agent's last figures before it stopped reporting, and when they were taken."""

    stats: VolumeStats
    measured_at: datetime


# The label the last-figures query puts on the series that says when each was taken.
LAST_MEASURED_AT_FIGURE = "measured_at"


def last_agent_volume_stats(
    samples: Iterable[PrometheusSample], claims: Sequence[V1PersistentVolumeClaim]
) -> dict[str, LastVolumeStats]:
    """Each Agent's last figures, on its own data claim, from the latest of its series.

    Prometheus keeps one series per run of the Agent (each run has a new pod address), so the
    run seen last wins. As for the current figures, a series is the Agent's by its target's
    `app` label, which comes from the Agent's Service, so an Agent only ever speaks for itself.
    A figure taken before the claim was created is left out.
    """
    series: dict[tuple[str, frozenset[tuple[str, str]]], dict[str, float]] = {}
    for sample in samples:
        app = sample.labels.get("app")
        if not app:
            continue
        if sample.labels.get("figure") == LAST_MEASURED_AT_FIGURE:
            field_name = LAST_MEASURED_AT_FIGURE
        else:
            field_name = _AGENT_VOLUME_GAUGES.get(sample.labels.get("__name__", ""), "")
        if not field_name:
            continue
        target = frozenset((key, value) for key, value in sample.labels.items() if key not in {"__name__", "figure"})
        series.setdefault((app, target), {})[field_name] = sample.value
    latest: dict[str, LastVolumeStats] = {}
    for (app, _), figures in series.items():
        stats = _stats(figures.get("size"), figures.get("used"), figures.get("available"))
        seconds = figures.get(LAST_MEASURED_AT_FIGURE)
        if stats is None or seconds is None or seconds <= 0:
            continue
        last = LastVolumeStats(stats=stats, measured_at=datetime.fromtimestamp(seconds, UTC))
        if app not in latest or last.measured_at > latest[app].measured_at:
            latest[app] = last
    by_claim: dict[str, LastVolumeStats] = {}
    for claim in claims:
        labels = claim.metadata.labels or {}
        name = _name(claim.metadata.name)
        created = claim.metadata.creation_timestamp
        last = latest.get(labels.get("app", ""))
        if not name or _kind(labels) != WorkloadKind.AGENT or last is None:
            continue
        # A storage move recreates the claim under the same name and labels: a figure from
        # before it was created is the old volume's.
        if created is None or last.measured_at < created:
            continue
        by_claim[name] = last
    return by_claim


def _usage_level(ratio: float) -> VolumeUsageLevel:
    if ratio >= CRITICAL_RATIO:
        return VolumeUsageLevel.CRITICAL
    if ratio >= WARN_RATIO:
        return VolumeUsageLevel.WARNING
    return VolumeUsageLevel.OK


def _claim_capacity(claim: V1PersistentVolumeClaim) -> float | None:
    """What the volume was given, which can be more than the request; the request otherwise."""
    capacity = (claim.status.capacity if claim.status else None) or {}
    return quantity(capacity.get("storage")) or requested_storage(claim)


_STOPPED_GROUPS = frozenset({VolumeGroup.STOPPED_AGENTS, VolumeGroup.ORPHANED})


def _size_not_enforced(figures: VolumeStats, capacity: float | None) -> bool:
    return capacity is not None and figures.size > capacity * SIZE_NOT_ENFORCED_RATIO


def _current_figures(
    name: str,
    group: VolumeGroup,
    *,
    kubelet: Mapping[str, VolumeStats],
    agent: Mapping[str, VolumeStats],
    platform: Mapping[str, VolumeStats],
) -> tuple[VolumeUsageSource | None, VolumeStats | None]:
    """A reading of now: the kubelet's, else the Agent's own, else, for a platform volume only,
    what is measured beside it. A platform figure naming an Agent's claim is ignored."""
    if name in kubelet:
        return VolumeUsageSource.KUBELET, kubelet[name]
    if name in agent:
        return VolumeUsageSource.AGENT, agent[name]
    if name in platform and group == VolumeGroup.INFRASTRUCTURE:
        return VolumeUsageSource.PLATFORM, platform[name]
    return None, None


_USAGE_ORDER = {
    VolumeUsageLevel.CRITICAL: 0,
    VolumeUsageLevel.WARNING: 1,
    VolumeUsageLevel.OK: 2,
    VolumeUsageLevel.NOT_MEASURED: 3,
}


def volume_usage(
    claims: Sequence[V1PersistentVolumeClaim],
    identities: Mapping[UUID, PlatformAgentIdentity],
    pods: Sequence[V1Pod],
    *,
    kubelet: Mapping[str, VolumeStats],
    agent: Mapping[str, VolumeStats],
    last: Mapping[str, LastVolumeStats],
    platform: Mapping[str, VolumeStats] | None = None,
) -> list[VolumeUsageRead]:
    """How full each claim is: the kubelet's figure, else the Agent's own or, for a platform
    volume, what is measured beside it, else not measured.

    A volume nothing runs on, a stopped or orphaned Agent's, shows the last figure the Agent
    reported instead, marked with when it was taken. A running Agent never does: an old figure
    would hide that it has stopped reporting.
    """
    mounted = {claim for pod in pods if _running(pod) for claim in _mounted_claims(pod)}
    rows: list[VolumeUsageRead] = []
    for claim in claims:
        name = _name(claim.metadata.name)
        if name is None:
            continue
        group, agent_id = _claim_group(claim, identities)
        requested = requested_storage(claim)
        row = VolumeUsageRead(
            name=name,
            group=group,
            agent=agent_ref(agent_id, identities) if agent_id else None,
            requested_bytes=None if requested is None else int(requested),
            level=VolumeUsageLevel.NOT_MEASURED,
        )
        measured_at: datetime | None = None
        source, figures = _current_figures(name, group, kubelet=kubelet, agent=agent, platform=platform or {})
        if figures is None and name in last and name not in mounted and group in _STOPPED_GROUPS:
            source, figures, measured_at = VolumeUsageSource.AGENT, last[name].stats, last[name].measured_at
        capacity = _claim_capacity(claim)
        writable = 0 if figures is None else figures.used + figures.available
        if figures is None:
            reason = NotMeasuredReason.NO_READING if name in mounted else NotMeasuredReason.NOT_MOUNTED
            row = row.model_copy(update={"not_measured": reason})
        elif figures.size == 0 or writable == 0:
            # Zeros come from a volume just mounted or a driver that reports nothing: not a full volume.
            row = row.model_copy(update={"not_measured": NotMeasuredReason.NO_READING})
        elif _size_not_enforced(figures, capacity):
            row = row.model_copy(update={"not_measured": NotMeasuredReason.SIZE_NOT_ENFORCED})
        else:
            ratio = figures.used / writable
            row = row.model_copy(
                update={
                    "size_bytes": figures.size,
                    "used_bytes": figures.used,
                    "available_bytes": figures.available,
                    "used_ratio": ratio,
                    "level": _usage_level(ratio),
                    "source": source,
                    "last_measured_at": measured_at,
                }
            )
        rows.append(row)
    rows.sort(key=lambda row: (_USAGE_ORDER[row.level], -(row.used_ratio or 0.0), row.name))
    return rows


def node_disks(
    claims: Sequence[V1PersistentVolumeClaim],
    pods: Sequence[V1Pod],
    *,
    kubelet: Mapping[str, VolumeStats],
    agent: Mapping[str, VolumeStats],
    platform: Mapping[str, VolumeStats],
) -> list[NodeDiskRead]:
    """Each node's disk, where volumes on it are on storage that doesn't enforce sizes.

    Such a volume reports its node's disk rather than itself, so its figure is the disk's: the
    fullest of them on a node stands for the node, as the monitoring chart's NodeDiskNearlyFull
    does. A volume held to its size says nothing of the disk under it.
    """
    nodes = {
        claim: pod.spec.node_name
        for pod in pods
        if _running(pod) and pod.spec and pod.spec.node_name
        for claim in _mounted_claims(pod)
    }
    fullest: dict[str, NodeDiskRead] = {}
    for claim in claims:
        name = _name(claim.metadata.name)
        node = nodes.get(name or "")
        if name is None or node is None:
            continue
        group, _ = _claim_group(claim, {})
        _, figures = _current_figures(name, group, kubelet=kubelet, agent=agent, platform=platform)
        if figures is None or not _size_not_enforced(figures, _claim_capacity(claim)):
            continue
        writable = figures.used + figures.available
        if writable == 0:
            continue
        ratio = figures.used / writable
        if node in fullest and fullest[node].used_ratio >= ratio:
            continue
        fullest[node] = NodeDiskRead(
            node=node,
            claim=name,
            size_bytes=figures.size,
            used_bytes=figures.used,
            available_bytes=figures.available,
            used_ratio=ratio,
            level=_usage_level(ratio),
        )
    return sorted(fullest.values(), key=lambda disk: disk.node)
