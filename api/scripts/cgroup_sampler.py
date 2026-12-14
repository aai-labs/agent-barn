"""Sample the platform's containers' CPU and memory from their cgroups, for Prometheus.

The shared cluster grants this namespace no cAdvisor, kubelet stats or metrics API, so
the platform's own pods (API services, databases, LiteLLM, Hindsight, Firecrawl, the
monitoring stack) have no usage history to size their requests and limits by. Agents
report their own (the `agent_*` series of their health servers) and Jobs are too short to
matter, so both are left out.

Every interval this lists the namespace's running platform pods and, through the API's
own account, runs `cat` on each container's cgroup v2 files: `cpu.stat`, `memory.current`,
`memory.stat` and `memory.peak`. The figures of the latest pass are served on /metrics.
The CPU and throttling figures are the kernel's counters since the container started,
so `rate()` over them gives usage per interval and a restart reads as a counter reset.
A container without `cat` (a distroless image) reports `platform_container_sample_ok 0`.

Temporary: it exists to size the platform's pods, and is switched on per environment
(`cgroupSampler.enabled`).
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from kubernetes import client as k8s_client
from kubernetes import config as k8s_config
from kubernetes.stream import stream as k8s_stream
from prometheus_client import start_http_server
from prometheus_client.core import REGISTRY, CounterMetricFamily, GaugeMetricFamily

from api.infrastructure.kubernetes.client import KubernetesClient

logger = logging.getLogger(__name__)

FILES = ["cpu.stat", "memory.current", "memory.stat", "memory.peak"]
LABELS = ["workload", "pod", "container"]


@dataclass(frozen=True)
class Target:
    workload: str
    pod: str
    container: str


@dataclass
class Sample:
    ok: bool
    stat: dict[str, int] = field(default_factory=dict)
    memory_current: int | None = None
    memory_peak: int | None = None


def workload_name(pod: k8s_client.V1Pod) -> str:
    """The Deployment or StatefulSet a pod belongs to, so series survive pod replacement."""
    owners = pod.metadata.owner_references or []
    owner = owners[0] if owners else None
    if owner is None:
        return pod.metadata.name
    if owner.kind == "ReplicaSet":
        return owner.name.rsplit("-", 1)[0]
    return owner.name


def is_platform_pod(pod: k8s_client.V1Pod) -> bool:
    if (pod.status.phase or "") != "Running":
        return False
    labels = pod.metadata.labels or {}
    if labels.get("app", "").startswith("agent-") or labels.get("agentbarn.io/component") in {"agent", "restore-point"}:
        return False
    return not any(o.kind == "Job" for o in pod.metadata.owner_references or [])


def targets(pods: Iterable[k8s_client.V1Pod]) -> list[Target]:
    found = []
    for pod in pods:
        if not is_platform_pod(pod):
            continue
        running = {s.name for s in pod.status.container_statuses or [] if s.state and s.state.running}
        workload = workload_name(pod)
        found += [Target(workload, pod.metadata.name, c.name) for c in pod.spec.containers if c.name in running]
    return found


def parse(output: str) -> Sample:
    """Read `cat cpu.stat memory.current memory.stat memory.peak` output.

    `cpu.stat` and `memory.stat` are `key value` lines with distinct keys; `memory.current`
    and `memory.peak` are bare numbers, in that order. `memory.peak` is missing on kernels
    before 5.19, and `cat` still prints the files it could read.
    """
    stat: dict[str, int] = {}
    numbers: list[int] = []
    for line in output.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].isdigit():
            stat[parts[0]] = int(parts[1])
        elif len(parts) == 1 and parts[0].isdigit():
            numbers.append(int(parts[0]))
    if "usage_usec" not in stat or not numbers:
        return Sample(ok=False)
    return Sample(
        ok=True,
        stat=stat,
        memory_current=numbers[0],
        memory_peak=numbers[1] if len(numbers) > 1 else None,
    )


class Sampler:
    def __init__(self, namespace: str, core: k8s_client.CoreV1Api, stream_core: k8s_client.CoreV1Api) -> None:
        self.namespace = namespace
        self.core = core
        # kubernetes.stream patches the client it is given, so exec gets its own.
        self.stream_core = stream_core
        self.latest: dict[Target, Sample] = {}

    def read(self, target: Target) -> Sample:
        try:
            ws = k8s_stream(
                self.stream_core.connect_get_namespaced_pod_exec,
                target.pod,
                self.namespace,
                container=target.container,
                command=["cat", *(f"/sys/fs/cgroup/{f}" for f in FILES)],
                stdout=True,
                stderr=True,
                stdin=False,
                tty=False,
                _preload_content=False,
                _request_timeout=20,
            )
            ws.run_forever(timeout=20)
            output = ws.read_channel(1)
            ws.close()
        except Exception as exc:
            logger.debug("cgroup read failed for %s/%s: %s", target.pod, target.container, exc)
            return Sample(ok=False)
        return parse(output)

    def sample_once(self, pool: ThreadPoolExecutor) -> None:
        pods = self.core.list_namespaced_pod(self.namespace, _request_timeout=30).items
        found = targets(pods)
        self.latest = dict(zip(found, pool.map(self.read, found), strict=True))

    def collect(self) -> Iterator[GaugeMetricFamily | CounterMetricFamily]:
        latest = self.latest
        ok = GaugeMetricFamily(
            "platform_container_sample_ok", "1 if the container's cgroup files were read.", labels=LABELS
        )
        counters = {
            "usage_usec": CounterMetricFamily("platform_container_cpu_usage_seconds", "CPU time used.", labels=LABELS),
            "nr_periods": CounterMetricFamily(
                "platform_container_cpu_periods", "CFS scheduling periods.", labels=LABELS
            ),
            "nr_throttled": CounterMetricFamily(
                "platform_container_cpu_throttled_periods", "Periods spent throttled at the CPU limit.", labels=LABELS
            ),
            "throttled_usec": CounterMetricFamily(
                "platform_container_cpu_throttled_seconds", "Time spent throttled at the CPU limit.", labels=LABELS
            ),
        }
        working_set = GaugeMetricFamily(
            "platform_container_memory_working_set_bytes",
            "memory.current minus inactive_file, as kubectl top shows it.",
            labels=LABELS,
        )
        peak = GaugeMetricFamily(
            "platform_container_memory_peak_bytes", "memory.peak since the container started.", labels=LABELS
        )
        for target, sample in latest.items():
            labels = [target.workload, target.pod, target.container]
            ok.add_metric(labels, 1 if sample.ok else 0)
            if not sample.ok:
                continue
            for key, family in counters.items():
                if key in sample.stat:
                    divisor = 1e6 if key.endswith("_usec") else 1
                    family.add_metric(labels, sample.stat[key] / divisor)
            if sample.memory_current is not None:
                working_set.add_metric(labels, sample.memory_current - sample.stat.get("inactive_file", 0))
            if sample.memory_peak is not None:
                peak.add_metric(labels, sample.memory_peak)
        yield ok
        yield from counters.values()
        yield working_set
        yield peak


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    namespace = os.environ["K8S_NAMESPACE"]
    interval = float(os.environ.get("CGROUP_SAMPLER_INTERVAL_SECONDS", "60"))
    port = int(os.environ.get("CGROUP_SAMPLER_PORT", "9102"))
    # The mounted kubeconfig names a loopback server; in a pod, point it at the in-cluster
    # API as the API does.
    kubeconfig = KubernetesClient._resolve_kubeconfig(os.environ["K8S_KUBECONFIG_PATH"])
    k8s_config.load_kube_config(config_file=kubeconfig)
    sampler = Sampler(namespace, k8s_client.CoreV1Api(), k8s_client.CoreV1Api(k8s_client.ApiClient()))
    REGISTRY.register(sampler)
    start_http_server(port)
    with ThreadPoolExecutor(max_workers=4) as pool:
        while True:
            started = time.monotonic()
            try:
                sampler.sample_once(pool)
                logger.info("sampled %d containers", len(sampler.latest))
            except Exception:
                logger.exception("cgroup sampling pass failed")
            time.sleep(max(0.0, interval - (time.monotonic() - started)))


if __name__ == "__main__":
    main()
