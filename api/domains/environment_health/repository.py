from dataclasses import dataclass
from datetime import datetime

from injector import inject, singleton
from kubernetes.client import (
    CoreV1Event,
    V1CronJob,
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
from api.infrastructure.kubernetes.client import KubernetesClient
from api.infrastructure.prometheus.client import PrometheusClient, PrometheusSample

# The monitoring chart's own alert rules, as Prometheus exposes those that are firing.
_FIRING_ALERTS = 'ALERTS{alertstate="firing"}'
# Each Agent's healthz gauges: whether its runtime works now, and whether it ever did.
_RUNTIME_HEALTH = '{job="agent", __name__=~"agent_healthz_ok|agent_healthz_ever_connected"}'
# Each Agent's own figures for its data volume, for when the kubelet cannot be read.
_AGENT_VOLUMES = (
    '{job="agent", __name__=~"agent_volume_size_bytes|agent_volume_used_bytes|agent_volume_available_bytes"}'
)
# What is measured beside each platform volume: the monitoring chart's volume-stats sidecars
# and Garage's own disk figures, each labelled with its claim by the scrape (AF-544).
_PLATFORM_VOLUMES = (
    '{job="volume-stats", __name__=~"platform_volume_size_bytes|platform_volume_used_bytes|'
    'platform_volume_available_bytes"}'
    ' or {job="garage", __name__=~"garage_local_disk_total|garage_local_disk_avail"}'
)
# How far back a stopped Agent's last figures are looked for: the monitoring chart's retention.
LAST_FIGURES_WINDOW = "15d"
# The subquery's step, no longer than the 5-minute lookback so no sample falls between two steps.
LAST_FIGURES_STEP = "5m"
_USED = 'agent_volume_used_bytes{job="agent"}'


def last_agent_volumes_query(window: str = LAST_FIGURES_WINDOW, step: str = LAST_FIGURES_STEP) -> str:
    """Each Agent's last figures within the window, and when they were taken, for a stopped Agent's volume.

    `timestamp()` of `last_over_time` would give the query's time, not the sample's, so the
    time is the current sample's where there is one and otherwise the latest the subquery saw.
    Subquery steps fall on whole multiples of the step, so that time can be up to one step
    early. The time series gets a `figure` label of its own: `or` matches on every label but
    the name, and would drop it as a duplicate of the used-bytes series.
    """
    return (
        f"last_over_time({_AGENT_VOLUMES}[{window}])"
        f" or label_replace(timestamp({_USED}) or max_over_time(timestamp({_USED})[{window}:{step}]),"
        ' "figure", "measured_at", "", "")'
    )


_KSM = 'job="kube-state-metrics"'


def restart_history_query(window_days: int) -> str:
    """Each pod's restarts over the window, and whether a container in it was OOM-killed in it.

    Two halves tagged by `signal` so `or` keeps both for the same pod. Both are by `uid` as
    well as name, so a StatefulSet pod replaced under the same name does not inherit the old
    pod's restarts.

    The termination-reason gauge stays at 1 for as long as a container's last end was an OOM
    kill, however long ago, so on its own it is not "this week". It counts only for a
    container that also restarted within the window.
    """
    window = f"{window_days}d"
    restarted = f"increase(kube_pod_container_status_restarts_total{{{_KSM}}}[{window}]) > 0"
    restarts = f"sum by (pod, uid) ({restarted})"
    oom = (
        f"max by (pod, uid) (({restarted}) * on (namespace, pod, uid, container) group_left "
        "max by (namespace, pod, uid, container) (max_over_time("
        f'kube_pod_container_status_last_terminated_reason{{{_KSM}, reason="OOMKilled"}}[{window}])))'
    )
    return (
        f'label_replace({restarts}, "signal", "restarts", "", "")'
        f' or label_replace({oom} > 0, "signal", "oom_killed", "", "")'
    )


@inject
@singleton
@dataclass
class EnvironmentHealthRepository:
    """Read-only access to the Agent namespace and its Prometheus, for the environment health page.

    Every read is of the one namespace the API manages (`K8S_NAMESPACE`), where the platform's
    own services and the Agents both run. Nothing here creates, changes or deletes anything.
    Each method raises what its client raised, so the service can tell a refusal from an outage.
    """

    k8s: KubernetesClient
    prometheus: PrometheusClient
    config: Config

    @property
    def namespace(self) -> str:
        return self.config.k8s_namespace

    @property
    def prometheus_configured(self) -> bool:
        return self.prometheus.is_configured

    @property
    def kubelet_stats_enabled(self) -> bool:
        return self.config.kubelet_stats_enabled

    def pods(self) -> list[V1Pod]:
        return self.k8s.list_pods(self.namespace)

    def deployments(self) -> list[V1Deployment]:
        return self.k8s.list_deployments(self.namespace)

    def stateful_sets(self) -> list[V1StatefulSet]:
        return self.k8s.list_stateful_sets(self.namespace)

    def replica_sets(self) -> list[V1ReplicaSet]:
        return self.k8s.list_replica_sets(self.namespace)

    def volume_claims(self) -> list[V1PersistentVolumeClaim]:
        return self.k8s.list_pvcs(self.namespace)

    def services(self) -> list[V1Service]:
        return self.k8s.list_services(self.namespace)

    def cron_jobs(self) -> list[V1CronJob]:
        return self.k8s.list_cron_jobs(self.namespace)

    def jobs(self) -> list[V1Job]:
        return self.k8s.list_namespace_jobs(self.namespace)

    def resource_quotas(self) -> list[V1ResourceQuota]:
        return self.k8s.list_resource_quotas(self.namespace)

    def warning_events(self) -> list[CoreV1Event]:
        return self.k8s.list_warning_events(self.namespace)

    def kubelet_summary(self, address: str) -> object:
        """The summary of the kubelet at a node's address. Nothing in it is narrowed to the namespace yet."""
        return self.k8s.kubelet_stats_summary(address)

    def agent_volumes(self, *, at: datetime) -> list[PrometheusSample]:
        return self.prometheus.query(_AGENT_VOLUMES, at)

    def platform_volumes(self, *, at: datetime) -> list[PrometheusSample]:
        return self.prometheus.query(_PLATFORM_VOLUMES, at)

    def last_agent_volumes(self, *, at: datetime) -> list[PrometheusSample]:
        return self.prometheus.query(last_agent_volumes_query(), at)

    def firing_alerts(self, *, at: datetime) -> list[PrometheusSample]:
        return self.prometheus.query(_FIRING_ALERTS, at)

    def runtime_health(self, *, at: datetime) -> list[PrometheusSample]:
        return self.prometheus.query(_RUNTIME_HEALTH, at)

    def restart_history(self, *, at: datetime, window_days: int) -> list[PrometheusSample]:
        return self.prometheus.query(restart_history_query(window_days), at)
