"""How full each volume is, from the kubelet or, failing that, from the Agent's own health server (AF-506).

Each test states what the cluster and Prometheus said and checks what the Storage section shows.
"""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from hamcrest import assert_that, equal_to, has_properties, none
from kubernetes.client import (
    V1ObjectMeta,
    V1PersistentVolumeClaim,
    V1PersistentVolumeClaimSpec,
    V1PersistentVolumeClaimStatus,
    V1PersistentVolumeClaimVolumeSource,
    V1Pod,
    V1PodSpec,
    V1PodStatus,
    V1Volume,
    V1VolumeResourceRequirements,
)

from api.domains.agents.models import AgentStatus, PlatformAgentIdentity
from api.domains.environment_health import cluster, volume_usage
from api.domains.environment_health.models import (
    EnvironmentSource,
    HealthLevel,
    NotMeasuredReason,
    ScheduledBackupsRead,
    SourceState,
    VolumeAllocationRead,
    VolumeGroup,
    VolumeUsageLevel,
    VolumeUsageRead,
    VolumeUsageSource,
    WorkloadsRead,
)
from api.domains.environment_health.service import overall_level
from api.infrastructure.prometheus.client import PrometheusSample

_NAMESPACE = "agent-farm"
_ACME = UUID("00000000-0000-7000-8000-0000000000aa")
_GiB = 1024**3
# Before any figure the tests report, so a figure is never older than its volume unless a test says so.
_CLAIMS_CREATED = datetime(2026, 11, 1, tzinfo=UTC)


def _agent(name: str, status: AgentStatus = AgentStatus.RUNNING) -> PlatformAgentIdentity:
    return PlatformAgentIdentity(uuid4(), name, status, _ACME, "Acme")


def _identities(*agents: PlatformAgentIdentity) -> dict[UUID, PlatformAgentIdentity]:
    return cluster.identities_by_id(agents)


def _agent_labels(agent_id: UUID) -> dict[str, str]:
    return {"app": f"agent-{agent_id}", "org-id": str(uuid4()), "agentbarn.io/component": "agent"}


def _claim(name: str, size: str = "1Gi", labels: dict[str, str] | None = None) -> V1PersistentVolumeClaim:
    return V1PersistentVolumeClaim(
        metadata=V1ObjectMeta(name=name, labels=labels, creation_timestamp=_CLAIMS_CREATED),
        spec=V1PersistentVolumeClaimSpec(resources=V1VolumeResourceRequirements(requests={"storage": size})),
        status=V1PersistentVolumeClaimStatus(phase="Bound", capacity={"storage": size}),
    )


_NODE_ADDRESSES = {"node-a": "10.0.0.1", "node-b": "10.0.0.2", "node-c": "10.0.0.3"}


def _pod(
    name: str, claim: str, *, labels: dict[str, str] | None = None, node: str = "node-a", phase: str = "Running"
) -> V1Pod:
    return V1Pod(
        metadata=V1ObjectMeta(name=name, labels=labels),
        spec=V1PodSpec(
            containers=[],
            node_name=node,
            volumes=[
                V1Volume(name="data", persistent_volume_claim=V1PersistentVolumeClaimVolumeSource(claim_name=claim))
            ],
        ),
        status=V1PodStatus(phase=phase, host_ip=_NODE_ADDRESSES[node]),
    )


def _agent_setup(agent: PlatformAgentIdentity) -> tuple[V1PersistentVolumeClaim, V1Pod]:
    labels = _agent_labels(agent.id)
    name = f"agent-{agent.id}"
    return _claim(name, labels=labels), _pod(f"{name}-0", name, labels=labels)


def _kubelet_volume(claim: str, *, size: int, used: int, available: int, namespace: str = _NAMESPACE) -> dict:
    return {
        "name": "data",
        "capacityBytes": size,
        "usedBytes": used,
        "availableBytes": available,
        "pvcRef": {"name": claim, "namespace": namespace},
    }


def _summary(*volumes: dict, namespace: str = _NAMESPACE) -> dict[str, Any]:
    return {"pods": [{"podRef": {"name": "p", "namespace": namespace}, "volume": list(volumes)}]}


def _gauges(agent: PlatformAgentIdentity, *, size: int, used: int, available: int, label: str = "app") -> list:
    app = f"agent-{agent.id}"
    return [
        PrometheusSample({"__name__": "agent_volume_size_bytes", label: app}, float(size)),
        PrometheusSample({"__name__": "agent_volume_used_bytes", label: app}, float(used)),
        PrometheusSample({"__name__": "agent_volume_available_bytes", label: app}, float(available)),
    ]


def _last_gauges(
    agent: PlatformAgentIdentity,
    *,
    size: int,
    used: int,
    available: int,
    measured_at: datetime,
    instance: str = "10.42.0.9:8081",
    label: str = "app",
) -> list:
    """What the last-figures query answers for one of the Agent's series: its last figures, and when they were taken."""
    target = {label: f"agent-{agent.id}", "instance": instance, "job": "agent"}
    return [
        PrometheusSample({**target, "__name__": "agent_volume_size_bytes"}, float(size)),
        PrometheusSample({**target, "__name__": "agent_volume_used_bytes"}, float(used)),
        PrometheusSample({**target, "__name__": "agent_volume_available_bytes"}, float(available)),
        PrometheusSample({**target, "figure": "measured_at"}, measured_at.timestamp()),
    ]


def _usage(
    claims, identities, pods, *, summaries=(), samples=(), last_samples=(), platform_samples=()
) -> list[VolumeUsageRead]:
    return volume_usage.volume_usage(
        claims,
        identities,
        pods,
        kubelet=volume_usage.kubelet_volume_stats(summaries, _NAMESPACE),
        agent=volume_usage.agent_volume_stats(samples, pods),
        last=volume_usage.last_agent_volume_stats(last_samples, claims),
        platform=volume_usage.platform_volume_stats(platform_samples),
    )


def _sidecar(claim: str, *, size: int, used: int, available: int) -> list[PrometheusSample]:
    """What a volume-stats sidecar beside a platform service reports for its claim (AF-544)."""
    target = {"claim": claim, "job": "volume-stats", "pod": "p", "node": "node-a"}
    return [
        PrometheusSample({**target, "__name__": "platform_volume_size_bytes"}, float(size)),
        PrometheusSample({**target, "__name__": "platform_volume_used_bytes"}, float(used)),
        PrometheusSample({**target, "__name__": "platform_volume_available_bytes"}, float(available)),
    ]


def _garage(claim: str, *, total: int, available: int) -> list[PrometheusSample]:
    """What Garage reports of the disk under one of its volumes, its claim joined from `volume` and `pod`."""
    target = {"claim": claim, "job": "garage", "pod": "garage-0", "volume": claim.removesuffix("-garage-0")}
    return [
        PrometheusSample({**target, "__name__": "garage_local_disk_total"}, float(total)),
        PrometheusSample({**target, "__name__": "garage_local_disk_avail"}, float(available)),
    ]


# --- which nodes to ask ------------------------------------------------------


def test_only_the_nodes_running_this_namespaces_pods_are_asked_at_their_address():
    no_address = _pod("no-address", "c5", node="node-c")
    no_address.status.host_ip = None
    pods = [
        _pod("a", "c1", node="node-a"),
        _pod("b", "c2", node="node-b"),
        _pod("c", "c3", node="node-a"),
        _pod("done", "c4", node="node-c", phase="Succeeded"),
        no_address,
        V1Pod(
            metadata=V1ObjectMeta(name="pending"), spec=V1PodSpec(containers=[]), status=V1PodStatus(phase="Pending")
        ),
    ]

    assert_that(volume_usage.kubelet_addresses(pods), equal_to({"node-a": "10.0.0.1", "node-b": "10.0.0.2"}))


# --- what each source reports --------------------------------------------------


def test_the_kubelet_reading_is_shown_for_agent_and_platform_volumes():
    ada = _agent("Ada")
    claim, pod = _agent_setup(ada)
    postgres = _claim("data-postgres-app-0", "10Gi")
    summary = _summary(
        _kubelet_volume(claim.metadata.name, size=_GiB, used=_GiB // 4, available=3 * _GiB // 4),
        _kubelet_volume("data-postgres-app-0", size=10 * _GiB, used=_GiB, available=9 * _GiB),
    )

    rows = _usage(
        [claim, postgres],
        _identities(ada),
        [pod, _pod("postgres-app-0", "data-postgres-app-0")],
        summaries=[summary],
    )

    by_name = {row.name: row for row in rows}
    assert_that(
        by_name[claim.metadata.name],
        has_properties(
            group=VolumeGroup.ACTIVE_AGENTS,
            size_bytes=_GiB,
            used_bytes=_GiB // 4,
            available_bytes=3 * _GiB // 4,
            used_ratio=0.25,
            level=VolumeUsageLevel.OK,
            source=VolumeUsageSource.KUBELET,
            not_measured=none(),
        ),
    )
    assert_that(by_name[claim.metadata.name].agent, has_properties(agent_name="Ada"))
    assert_that(
        by_name["data-postgres-app-0"],
        has_properties(group=VolumeGroup.INFRASTRUCTURE, used_ratio=0.1, source=VolumeUsageSource.KUBELET),
    )


def test_the_agents_own_reading_is_used_when_the_kubelet_has_none():
    ada = _agent("Ada")
    claim, pod = _agent_setup(ada)

    [row] = _usage(
        [claim], _identities(ada), [pod], samples=_gauges(ada, size=_GiB, used=_GiB // 2, available=_GiB // 2)
    )

    assert_that(row, has_properties(used_bytes=_GiB // 2, used_ratio=0.5, source=VolumeUsageSource.AGENT))


def test_the_kubelet_reading_wins_over_the_agents_own():
    ada = _agent("Ada")
    claim, pod = _agent_setup(ada)
    summary = _summary(_kubelet_volume(claim.metadata.name, size=_GiB, used=_GiB // 4, available=3 * _GiB // 4))

    [row] = _usage(
        [claim],
        _identities(ada),
        [pod],
        summaries=[summary],
        samples=_gauges(ada, size=_GiB, used=0, available=_GiB),
    )

    assert_that(row, has_properties(used_bytes=_GiB // 4, source=VolumeUsageSource.KUBELET))


def test_an_agents_reading_only_ever_lands_on_its_own_volume():
    ada, bo = _agent("Ada"), _agent("Bo")
    ada_claim, ada_pod = _agent_setup(ada)
    bo_claim, bo_pod = _agent_setup(bo)
    # Ada's health server tries to speak for Bo; Prometheus keeps the target's own `app`
    # and moves the pod's to `exported_app`.
    forged = [
        PrometheusSample({**sample.labels, "app": f"agent-{ada.id}"}, sample.value)
        for sample in _gauges(bo, size=_GiB, used=_GiB, available=0, label="exported_app")
    ]

    rows = _usage([ada_claim, bo_claim], _identities(ada, bo), [ada_pod, bo_pod], samples=forged)

    by_name = {row.name: row for row in rows}
    assert_that(by_name[ada_claim.metadata.name].used_bytes, equal_to(_GiB))
    assert_that(
        by_name[bo_claim.metadata.name],
        has_properties(level=VolumeUsageLevel.NOT_MEASURED, not_measured=NotMeasuredReason.NO_READING),
    )


def _mounting(name: str, labels: dict[str, str], volumes: dict[str, str]) -> V1Pod:
    """A running pod mounting each claim under the volume name it is keyed by."""
    pod = _pod(name, "unused", labels=labels)
    pod.spec.volumes = [
        V1Volume(name=volume, persistent_volume_claim=V1PersistentVolumeClaimVolumeSource(claim_name=claim))
        for volume, claim in volumes.items()
    ]
    return pod


def test_an_agents_reading_lands_only_on_the_claim_it_mounts_as_its_data_volume():
    ada = _agent("Ada")
    claim, _ = _agent_setup(ada)
    other = _claim("data-uploads-0")
    pod = _mounting(
        f"agent-{ada.id}-0", _agent_labels(ada.id), {"data": claim.metadata.name, "extra": "data-uploads-0"}
    )

    rows = _usage(
        [claim, other], _identities(ada), [pod], samples=_gauges(ada, size=_GiB, used=_GiB // 2, available=_GiB // 2)
    )

    by_name = {row.name: row for row in rows}
    assert_that(by_name[claim.metadata.name].used_bytes, equal_to(_GiB // 2))
    assert_that(by_name["data-uploads-0"].not_measured, equal_to(NotMeasuredReason.NO_READING))


def test_during_a_rollout_the_figures_come_whole_from_the_running_pods_own_series():
    # The old and new pods both report for a moment; mixing them would pair one's size with the other's use.
    ada = _agent("Ada")
    claim, pod = _agent_setup(ada)
    pod.status.pod_ip = "10.42.0.7"
    old = [
        PrometheusSample({**sample.labels, "instance": "10.42.0.6:8081"}, sample.value)
        for sample in _gauges(ada, size=2 * _GiB, used=_GiB, available=_GiB)
    ]
    new = [
        PrometheusSample({**sample.labels, "instance": "10.42.0.7:8081"}, sample.value)
        for sample in _gauges(ada, size=_GiB, used=_GiB // 4, available=3 * _GiB // 4)
    ]

    for samples in ([*old, *new], [*new, *old]):
        [row] = _usage([claim], _identities(ada), [pod], samples=samples)
        assert_that(row, has_properties(size_bytes=_GiB, used_bytes=_GiB // 4, available_bytes=3 * _GiB // 4))


def test_with_two_series_and_neither_from_the_running_pod_nothing_is_shown():
    ada = _agent("Ada")
    claim, pod = _agent_setup(ada)
    pod.status.pod_ip = "10.42.0.9"
    samples = [
        PrometheusSample({**sample.labels, "instance": instance}, sample.value)
        for instance in ("10.42.0.6:8081", "10.42.0.7:8081")
        for sample in _gauges(ada, size=_GiB, used=_GiB // 4, available=3 * _GiB // 4)
    ]

    [row] = _usage([claim], _identities(ada), [pod], samples=samples)

    assert_that(row.not_measured, equal_to(NotMeasuredReason.NO_READING))


def test_an_agents_reading_never_lands_through_a_pod_that_is_not_the_agents():
    # A pod labelled as a restore point but carrying the Agent's `app` mounts the Agent's claim.
    ada = _agent("Ada")
    claim, _ = _agent_setup(ada)
    labels = {**_agent_labels(ada.id), "agentbarn.io/component": "restore-point"}
    job = _mounting("rp-cap-0", labels, {"data": claim.metadata.name})

    [row] = _usage(
        [claim], _identities(ada), [job], samples=_gauges(ada, size=_GiB, used=_GiB // 2, available=_GiB // 2)
    )

    assert_that(row.not_measured, equal_to(NotMeasuredReason.NO_READING))


def test_kubelet_volumes_of_another_namespace_or_without_a_claim_are_ignored():
    ada = _agent("Ada")
    claim, pod = _agent_setup(ada)
    other = _summary(
        _kubelet_volume(claim.metadata.name, size=_GiB, used=_GiB, available=0, namespace="other"), namespace="other"
    )
    no_claim = _summary({"name": "tmp", "capacityBytes": _GiB, "usedBytes": 1, "availableBytes": _GiB})

    [row] = _usage([claim], _identities(ada), [pod], summaries=[other, no_claim])

    assert_that(row.not_measured, equal_to(NotMeasuredReason.NO_READING))


@pytest.mark.parametrize(
    "volume",
    [
        {"capacityBytes": _GiB, "availableBytes": _GiB},
        {"capacityBytes": "1Gi", "usedBytes": 1, "availableBytes": 1},
        {"capacityBytes": _GiB, "usedBytes": -1, "availableBytes": _GiB},
        {"capacityBytes": True, "usedBytes": 1, "availableBytes": 1},
    ],
    ids=["missing", "string", "negative", "boolean"],
)
def test_a_malformed_kubelet_figure_is_not_shown(volume):
    ada = _agent("Ada")
    claim, pod = _agent_setup(ada)
    summary = _summary({**volume, "pvcRef": {"name": claim.metadata.name, "namespace": _NAMESPACE}})

    [row] = _usage([claim], _identities(ada), [pod], summaries=[summary])

    assert_that(row.not_measured, equal_to(NotMeasuredReason.NO_READING))


def test_a_malformed_summary_is_skipped():
    assert_that(
        volume_usage.kubelet_volume_stats([{"pods": "x"}, {"pods": [None, {"volume": 3}]}, []], _NAMESPACE),
        equal_to({}),
    )


# --- not measured --------------------------------------------------------------


def test_storage_that_does_not_enforce_the_claims_size_is_not_measured():
    # local-path and quota-less NFS report the whole host disk, not the claim.
    ada, bo = _agent("Ada"), _agent("Bo")
    ada_claim, ada_pod = _agent_setup(ada)
    bo_claim, bo_pod = _agent_setup(bo)
    summary = _summary(_kubelet_volume(ada_claim.metadata.name, size=500 * _GiB, used=_GiB, available=499 * _GiB))

    rows = _usage(
        [ada_claim, bo_claim],
        _identities(ada, bo),
        [ada_pod, bo_pod],
        summaries=[summary],
        samples=_gauges(bo, size=500 * _GiB, used=_GiB, available=499 * _GiB),
    )

    for row in rows:
        assert_that(
            row,
            has_properties(
                level=VolumeUsageLevel.NOT_MEASURED,
                not_measured=NotMeasuredReason.SIZE_NOT_ENFORCED,
                used_bytes=none(),
                used_ratio=none(),
            ),
        )


def test_a_file_system_a_little_smaller_or_larger_than_its_claim_is_measured():
    # File system overhead makes it smaller; providers round the device up.
    ada, bo = _agent("Ada"), _agent("Bo")
    ada_claim, ada_pod = _agent_setup(ada)
    bo_claim, bo_pod = _agent_setup(bo)
    summary = _summary(
        _kubelet_volume(ada_claim.metadata.name, size=int(0.95 * _GiB), used=0, available=int(0.95 * _GiB)),
        _kubelet_volume(bo_claim.metadata.name, size=int(1.2 * _GiB), used=0, available=int(1.2 * _GiB)),
    )

    rows = _usage([ada_claim, bo_claim], _identities(ada, bo), [ada_pod, bo_pod], summaries=[summary])

    assert_that([row.level for row in rows], equal_to([VolumeUsageLevel.OK, VolumeUsageLevel.OK]))


def test_a_volume_no_running_pod_mounts_is_not_measured():
    cy = _agent("Cy", AgentStatus.STOPPED)
    claim, _ = _agent_setup(cy)

    [row] = _usage([claim], _identities(cy), [])

    assert_that(row, has_properties(level=VolumeUsageLevel.NOT_MEASURED, not_measured=NotMeasuredReason.NOT_MOUNTED))
    assert_that(row.group, equal_to(VolumeGroup.STOPPED_AGENTS))


def test_a_mounted_volume_with_no_reading_is_not_measured():
    claim = _claim("data-postgres-app-0", "10Gi")

    [row] = _usage([claim], {}, [_pod("postgres-app-0", "data-postgres-app-0")])

    assert_that(row, has_properties(level=VolumeUsageLevel.NOT_MEASURED, not_measured=NotMeasuredReason.NO_READING))


def test_a_reading_of_zero_bytes_is_no_reading_not_a_full_volume():
    # A volume just mounted, or a driver that reports nothing, gives the kubelet zeros.
    claim = _claim("data-postgres-app-0", "10Gi")
    pod = _pod("postgres-app-0", "data-postgres-app-0")

    [row] = _usage(
        [claim], {}, [pod], summaries=[_summary(_kubelet_volume("data-postgres-app-0", size=0, used=0, available=0))]
    )

    assert_that(
        row,
        has_properties(level=VolumeUsageLevel.NOT_MEASURED, not_measured=NotMeasuredReason.NO_READING, used_ratio=None),
    )


# --- the last figure from before an Agent stopped -----------------------------------

_THREE_DAYS_AGO = datetime(2026, 12, 6, 9, 30, tzinfo=UTC)


def test_a_stopped_agent_shows_the_last_figure_it_reported_and_when():
    cy = _agent("Cy", AgentStatus.STOPPED)
    claim, _ = _agent_setup(cy)

    [row] = _usage(
        [claim],
        _identities(cy),
        [],
        last_samples=_last_gauges(cy, size=1000, used=800, available=200, measured_at=_THREE_DAYS_AGO),
    )

    assert_that(
        row,
        has_properties(
            group=VolumeGroup.STOPPED_AGENTS,
            used_bytes=800,
            available_bytes=200,
            size_bytes=1000,
            used_ratio=0.8,
            level=VolumeUsageLevel.WARNING,
            source=VolumeUsageSource.AGENT,
            last_measured_at=_THREE_DAYS_AGO,
            not_measured=none(),
        ),
    )


def test_a_last_figure_from_before_the_volume_was_recreated_is_not_shown():
    # A storage move deletes the claim and makes a new one under the same name and labels;
    # the old volume's figures say nothing about the new one.
    cy = _agent("Cy", AgentStatus.STOPPED)
    claim, _ = _agent_setup(cy)
    claim.metadata.creation_timestamp = _THREE_DAYS_AGO + timedelta(hours=1)

    [row] = _usage(
        [claim],
        _identities(cy),
        [],
        last_samples=_last_gauges(cy, size=1000, used=900, available=100, measured_at=_THREE_DAYS_AGO),
    )

    assert_that(row, has_properties(level=VolumeUsageLevel.NOT_MEASURED, not_measured=NotMeasuredReason.NOT_MOUNTED))


def test_a_last_figure_from_a_volume_with_no_creation_time_is_not_shown():
    cy = _agent("Cy", AgentStatus.STOPPED)
    claim, _ = _agent_setup(cy)
    claim.metadata.creation_timestamp = None

    [row] = _usage(
        [claim],
        _identities(cy),
        [],
        last_samples=_last_gauges(cy, size=1000, used=900, available=100, measured_at=_THREE_DAYS_AGO),
    )

    assert_that(row.level, equal_to(VolumeUsageLevel.NOT_MEASURED))


def test_an_orphaned_agent_volume_shows_its_last_figure():
    gone = _agent("Gone")
    claim, _ = _agent_setup(gone)

    [row] = _usage(
        [claim],
        {},
        [],
        last_samples=_last_gauges(gone, size=1000, used=100, available=900, measured_at=_THREE_DAYS_AGO),
    )

    assert_that(row, has_properties(group=VolumeGroup.ORPHANED, used_bytes=100, last_measured_at=_THREE_DAYS_AGO))


def test_the_latest_of_an_agents_series_is_the_one_shown():
    # Each restart gives the Agent a new pod address, so Prometheus keeps one series per run.
    cy = _agent("Cy", AgentStatus.STOPPED)
    claim, _ = _agent_setup(cy)
    earlier = _last_gauges(
        cy, size=1000, used=100, available=900, measured_at=_THREE_DAYS_AGO - timedelta(days=2), instance="a:8081"
    )
    later = _last_gauges(cy, size=1000, used=600, available=400, measured_at=_THREE_DAYS_AGO, instance="b:8081")

    [row] = _usage([claim], _identities(cy), [], last_samples=[*later, *earlier])

    assert_that(row, has_properties(used_bytes=600, last_measured_at=_THREE_DAYS_AGO))


def test_a_last_figure_without_its_time_or_with_a_bad_figure_is_not_shown():
    cy, dee = _agent("Cy", AgentStatus.STOPPED), _agent("Dee", AgentStatus.STOPPED)
    cy_claim, _ = _agent_setup(cy)
    dee_claim, _ = _agent_setup(dee)
    no_time = _last_gauges(cy, size=1000, used=100, available=900, measured_at=_THREE_DAYS_AGO)[:3]
    negative = _last_gauges(dee, size=1000, used=-1, available=900, measured_at=_THREE_DAYS_AGO)

    rows = _usage([cy_claim, dee_claim], _identities(cy, dee), [], last_samples=[*no_time, *negative])

    assert_that(
        [(row.level, row.not_measured) for row in rows],
        equal_to([(VolumeUsageLevel.NOT_MEASURED, NotMeasuredReason.NOT_MOUNTED)] * 2),
    )


def test_a_last_figure_only_lands_on_the_volume_of_the_agent_whose_service_it_came_from():
    # A label the Agent exports itself is kept as `exported_app`; only the Service's `app` counts.
    cy, dee = _agent("Cy", AgentStatus.STOPPED), _agent("Dee", AgentStatus.STOPPED)
    cy_claim, _ = _agent_setup(cy)
    dee_claim, _ = _agent_setup(dee)
    spoofed = _last_gauges(dee, size=1000, used=990, available=10, measured_at=_THREE_DAYS_AGO, label="exported_app")

    rows = _usage([cy_claim, dee_claim], _identities(cy, dee), [], last_samples=spoofed)

    assert_that([row.level for row in rows], equal_to([VolumeUsageLevel.NOT_MEASURED] * 2))


def test_a_restore_point_never_takes_its_agents_last_figure():
    cy = _agent("Cy", AgentStatus.STOPPED)
    labels = {**_agent_labels(cy.id), "agentbarn.io/component": "restore-point"}
    claim = _claim("restore-point-1", labels=labels)

    [row] = _usage(
        [claim],
        _identities(cy),
        [],
        last_samples=_last_gauges(cy, size=1000, used=800, available=200, measured_at=_THREE_DAYS_AGO),
    )

    assert_that(row, has_properties(group=VolumeGroup.RESTORE_POINTS, level=VolumeUsageLevel.NOT_MEASURED))


def test_a_running_agent_shows_what_it_reports_now_and_never_its_last_figure():
    ada, bo = _agent("Ada"), _agent("Bo")
    ada_claim, ada_pod = _agent_setup(ada)
    bo_claim, bo_pod = _agent_setup(bo)
    last = [
        *_last_gauges(ada, size=1000, used=900, available=100, measured_at=_THREE_DAYS_AGO),
        *_last_gauges(bo, size=1000, used=900, available=100, measured_at=_THREE_DAYS_AGO),
    ]

    rows = _usage(
        [ada_claim, bo_claim],
        _identities(ada, bo),
        [ada_pod, bo_pod],
        samples=_gauges(ada, size=1000, used=100, available=900),
        last_samples=last,
    )

    by_name = {row.agent.agent_name: row for row in rows if row.agent}
    assert_that(by_name["Ada"], has_properties(used_bytes=100, last_measured_at=none()))
    # Running with nothing to say now: an old figure would hide that it stopped reporting.
    assert_that(by_name["Bo"], has_properties(not_measured=NotMeasuredReason.NO_READING, last_measured_at=none()))


def test_a_stopped_agents_volume_a_job_has_mounted_shows_no_last_figure():
    # A backup or restore Job mounts a stopped Agent's claim and may be changing it.
    cy = _agent("Cy", AgentStatus.STOPPED)
    claim, _ = _agent_setup(cy)
    job = _mounting("rp-restore-0", {}, {"target": claim.metadata.name})

    [row] = _usage(
        [claim],
        _identities(cy),
        [job],
        last_samples=_last_gauges(cy, size=1000, used=800, available=200, measured_at=_THREE_DAYS_AGO),
    )

    assert_that(row, has_properties(not_measured=NotMeasuredReason.NO_READING, last_measured_at=none()))


def test_a_last_figure_from_storage_that_does_not_enforce_sizes_is_not_measured():
    cy = _agent("Cy", AgentStatus.STOPPED)
    claim, _ = _agent_setup(cy)

    [row] = _usage(
        [claim],
        _identities(cy),
        [],
        last_samples=_last_gauges(cy, size=500 * _GiB, used=_GiB, available=499 * _GiB, measured_at=_THREE_DAYS_AGO),
    )

    assert_that(row, has_properties(not_measured=NotMeasuredReason.SIZE_NOT_ENFORCED, last_measured_at=none()))


# --- levels and order ------------------------------------------------------------


@pytest.mark.parametrize(
    ("used", "level"),
    [
        (74, VolumeUsageLevel.OK),
        (75, VolumeUsageLevel.WARNING),
        (89, VolumeUsageLevel.WARNING),
        (90, VolumeUsageLevel.CRITICAL),
        (100, VolumeUsageLevel.CRITICAL),
    ],
)
def test_a_volume_close_to_full_stands_out(used, level):
    ada = _agent("Ada")
    claim, pod = _agent_setup(ada)
    # Root's reserved blocks are neither used nor available to the Agent; they do not count.
    summary = _summary(_kubelet_volume(claim.metadata.name, size=110, used=used, available=100 - used))

    [row] = _usage(
        [_claim(claim.metadata.name, "110", claim.metadata.labels)], _identities(ada), [pod], summaries=[summary]
    )

    assert_that(row.level, equal_to(level))


def test_the_fullest_volumes_come_first_and_unmeasured_last():
    agents = [_agent(name) for name in ("ok", "critical", "unmeasured", "warning")]
    setups = [_agent_setup(agent) for agent in agents]
    used = {"ok": 10, "critical": 95, "warning": 80}
    summary = _summary(
        *(
            _kubelet_volume(claim.metadata.name, size=100, used=used[agent.name], available=100 - used[agent.name])
            for agent, (claim, _) in zip(agents, setups, strict=True)
            if agent.name in used
        )
    )

    rows = _usage(
        [_claim(claim.metadata.name, "100", claim.metadata.labels) for claim, _ in setups],
        _identities(*agents),
        [pod for _, pod in setups],
        summaries=[summary],
    )

    names = [row.agent.agent_name if row.agent else None for row in rows]
    assert_that(names, equal_to(["critical", "warning", "ok", "unmeasured"]))


# --- the page's level -------------------------------------------------------------


def _row(group: VolumeGroup, level: VolumeUsageLevel, last_measured_at: datetime | None = None) -> VolumeUsageRead:
    return VolumeUsageRead(name="v", group=group, level=level, last_measured_at=last_measured_at)


def _level_with(*rows: VolumeUsageRead) -> HealthLevel:
    return overall_level(
        sources={EnvironmentSource.PODS: SourceState.AVAILABLE},
        services=[],
        capacity=[],
        workloads=WorkloadsRead(),
        unhealthy_runtimes=[],
        failed_agents=[],
        alerts=[],
        volumes=VolumeAllocationRead(usage=list(rows)),
        events=[],
        deployed=None,
        cron_jobs=[],
        backups=ScheduledBackupsRead(),
        garage=None,
    )


def test_a_full_platform_volume_makes_the_page_critical():
    assert_that(
        _level_with(_row(VolumeGroup.INFRASTRUCTURE, VolumeUsageLevel.CRITICAL)), equal_to(HealthLevel.CRITICAL)
    )


@pytest.mark.parametrize("level", [VolumeUsageLevel.WARNING, VolumeUsageLevel.CRITICAL])
def test_a_filling_agent_volume_is_a_warning(level):
    # One Agent's full volume stops that Agent, not the platform.
    assert_that(_level_with(_row(VolumeGroup.ACTIVE_AGENTS, level)), equal_to(HealthLevel.WARNING))


def test_a_filling_platform_volume_is_a_warning():
    assert_that(_level_with(_row(VolumeGroup.INFRASTRUCTURE, VolumeUsageLevel.WARNING)), equal_to(HealthLevel.WARNING))


@pytest.mark.parametrize("level", [VolumeUsageLevel.OK, VolumeUsageLevel.NOT_MEASURED])
def test_volumes_with_room_or_no_reading_leave_the_page_ok(level):
    assert_that(_level_with(_row(VolumeGroup.INFRASTRUCTURE, level)), equal_to(HealthLevel.OK))


@pytest.mark.parametrize("group", [VolumeGroup.STOPPED_AGENTS, VolumeGroup.ORPHANED])
def test_a_full_volume_last_measured_before_its_agent_stopped_leaves_the_page_ok(group):
    # Nothing writes to it while the Agent is stopped, so nothing is filling up now.
    row = _row(group, VolumeUsageLevel.CRITICAL, last_measured_at=_THREE_DAYS_AGO)

    assert_that(_level_with(row), equal_to(HealthLevel.OK))


# --- platform volumes measured beside them (AF-544) ----------------------------


def test_a_platform_volume_is_measured_by_its_sidecar_where_the_kubelet_is_not_read():
    postgres = _claim("data-postgres-app-0", "10Gi")

    (row,) = _usage(
        [postgres],
        {},
        [_pod("postgres-app-0", "data-postgres-app-0")],
        platform_samples=_sidecar("data-postgres-app-0", size=10 * _GiB, used=8 * _GiB, available=2 * _GiB),
    )

    assert_that(
        row,
        has_properties(
            group=VolumeGroup.INFRASTRUCTURE,
            used_bytes=8 * _GiB,
            available_bytes=2 * _GiB,
            used_ratio=0.8,
            level=VolumeUsageLevel.WARNING,
            source=VolumeUsageSource.PLATFORM,
        ),
    )


def test_garage_speaks_for_its_own_volumes():
    data = _claim("data-garage-0", "100Gi")

    (row,) = _usage(
        [data],
        {},
        [_pod("garage-0", "data-garage-0")],
        platform_samples=_garage("data-garage-0", total=100 * _GiB, available=5 * _GiB),
    )

    assert_that(
        row,
        has_properties(size_bytes=100 * _GiB, used_bytes=95 * _GiB, used_ratio=0.95, level=VolumeUsageLevel.CRITICAL),
    )


def test_the_kubelet_reading_wins_over_the_platform_sidecars():
    postgres = _claim("data-postgres-app-0", "10Gi")

    (row,) = _usage(
        [postgres],
        {},
        [_pod("postgres-app-0", "data-postgres-app-0")],
        summaries=[_summary(_kubelet_volume("data-postgres-app-0", size=10 * _GiB, used=_GiB, available=9 * _GiB))],
        platform_samples=_sidecar("data-postgres-app-0", size=10 * _GiB, used=9 * _GiB, available=_GiB),
    )

    assert_that(row, has_properties(used_ratio=0.1, source=VolumeUsageSource.KUBELET))


def test_a_platform_figure_never_lands_on_an_agents_volume():
    ada = _agent("Ada")
    claim, pod = _agent_setup(ada)

    (row,) = _usage(
        [claim],
        _identities(ada),
        [pod],
        platform_samples=_sidecar(claim.metadata.name, size=_GiB, used=_GiB, available=0),
    )

    assert_that(row, has_properties(level=VolumeUsageLevel.NOT_MEASURED, not_measured=NotMeasuredReason.NO_READING))


def test_a_platform_figure_far_larger_than_its_claim_is_not_the_claims():
    postgres = _claim("data-postgres-app-0", "10Gi")

    (row,) = _usage(
        [postgres],
        {},
        [_pod("postgres-app-0", "data-postgres-app-0")],
        platform_samples=_sidecar("data-postgres-app-0", size=500 * _GiB, used=450 * _GiB, available=50 * _GiB),
    )

    assert_that(row, has_properties(not_measured=NotMeasuredReason.SIZE_NOT_ENFORCED, used_ratio=none()))


def _node_disks(claims, pods, *, summaries=(), samples=(), platform_samples=()):
    return volume_usage.node_disks(
        claims,
        pods,
        kubelet=volume_usage.kubelet_volume_stats(summaries, _NAMESPACE),
        agent=volume_usage.agent_volume_stats(samples, pods),
        platform=volume_usage.platform_volume_stats(platform_samples),
    )


def test_storage_that_does_not_enforce_sizes_reports_each_nodes_disk_once_at_its_fullest():
    ada = _agent("Ada")
    agent_claim, agent_pod = _agent_setup(ada)
    claims = [agent_claim, _claim("data-postgres-app-0", "10Gi"), _claim("data-garage-0", "10Gi")]
    pods = [
        agent_pod,
        _pod("postgres-app-0", "data-postgres-app-0"),
        _pod("garage-0", "data-garage-0", node="node-b"),
    ]

    disks = _node_disks(
        claims,
        pods,
        samples=_gauges(ada, size=500 * _GiB, used=400 * _GiB, available=100 * _GiB),
        platform_samples=[
            *_sidecar("data-postgres-app-0", size=500 * _GiB, used=460 * _GiB, available=40 * _GiB),
            *_garage("data-garage-0", total=200 * _GiB, available=150 * _GiB),
        ],
    )

    by_node = {disk.node: disk for disk in disks}
    assert_that(
        by_node["node-a"],
        has_properties(
            used_bytes=460 * _GiB, used_ratio=0.92, level=VolumeUsageLevel.CRITICAL, claim="data-postgres-app-0"
        ),
    )
    assert_that(by_node["node-b"], has_properties(used_ratio=0.25, level=VolumeUsageLevel.OK))


def test_a_volume_held_to_its_size_says_nothing_of_its_nodes_disk():
    disks = _node_disks(
        [_claim("data-postgres-app-0", "10Gi")],
        [_pod("postgres-app-0", "data-postgres-app-0")],
        platform_samples=_sidecar("data-postgres-app-0", size=10 * _GiB, used=9 * _GiB, available=_GiB),
    )

    assert_that(disks, equal_to([]))
