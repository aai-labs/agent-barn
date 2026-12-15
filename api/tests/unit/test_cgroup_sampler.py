from types import SimpleNamespace as NS
from typing import cast

from kubernetes import client as k8s_client

from api.scripts import cgroup_sampler as sampler

OUTPUT = """usage_usec 223846945
user_usec 156827182
system_usec 67019763
nr_periods 35457
nr_throttled 172
throttled_usec 4500000
344481792
anon 200000000
inactive_file 100000000
356999168
"""


def pod(name, *, phase="Running", owner=None, labels=None, containers=("main",), running=("main",)):
    return NS(
        metadata=NS(
            name=name, labels=labels or {}, owner_references=[NS(kind=owner[0], name=owner[1])] if owner else None
        ),
        status=NS(
            phase=phase,
            container_statuses=[NS(name=c, state=NS(running=c in running)) for c in containers],
        ),
        spec=NS(containers=[NS(name=c) for c in containers]),
    )


def test_parse_reads_counters_working_set_and_peak():
    sample = sampler.parse(OUTPUT)

    assert sample.ok
    assert sample.stat["usage_usec"] == 223846945
    assert sample.stat["inactive_file"] == 100000000
    assert (sample.memory_current, sample.memory_peak) == (344481792, 356999168)


def test_parse_without_memory_peak_or_without_cpu_stat():
    no_peak = sampler.parse("usage_usec 10\n2048\ninactive_file 0\n")
    assert no_peak.ok and no_peak.memory_peak is None

    assert not sampler.parse("").ok
    assert not sampler.parse("cat: can't open '/sys/fs/cgroup/cpu.stat'\n").ok


def test_targets_keep_running_platform_containers_only():
    pods = [
        pod("api-7c9-abcde", owner=("ReplicaSet", "api-7c9"), containers=("api", "sidecar"), running=("api",)),
        pod(
            "postgres-app-0",
            owner=("StatefulSet", "postgres-app"),
            containers=("postgres", "volume-stats"),
            running=("postgres", "volume-stats"),
        ),
        pod("agent-01a-xyz", owner=("ReplicaSet", "agent-01a"), labels={"app": "agent-01a"}),
        pod("rp-cap-01a-q", owner=("Job", "rp-cap-01a")),
        pod("cost-sync-123-xyz", owner=("Job", "cost-sync-123")),
        pod("pending-0", phase="Pending"),
    ]

    found = sampler.targets(pods)

    assert found == [
        sampler.Target("api", "api-7c9-abcde", "api"),
        sampler.Target("postgres-app", "postgres-app-0", "postgres"),
        sampler.Target("postgres-app", "postgres-app-0", "volume-stats"),
    ]


def test_collect_exports_seconds_working_set_and_failed_reads():
    s = sampler.Sampler("ns", core=cast(k8s_client.CoreV1Api, None), stream_core=cast(k8s_client.CoreV1Api, None))
    ok, broken = sampler.Target("api", "api-1", "api"), sampler.Target("garage", "garage-0", "garage")
    s.latest = {ok: sampler.parse(OUTPUT), broken: sampler.Sample(ok=False)}

    families = {f.name: {tuple(m.labels.values()): m.value for m in f.samples} for f in s.collect()}

    assert families["platform_container_sample_ok"] == {("api", "api-1", "api"): 1, ("garage", "garage-0", "garage"): 0}
    usage = families["platform_container_cpu_usage_seconds"]
    assert usage[("api", "api-1", "api")] == 223.846945
    assert ("garage", "garage-0", "garage") not in usage
    assert families["platform_container_cpu_throttled_seconds"][("api", "api-1", "api")] == 4.5
    assert families["platform_container_memory_working_set_bytes"][("api", "api-1", "api")] == 344481792 - 100000000
    assert families["platform_container_memory_peak_bytes"][("api", "api-1", "api")] == 356999168
