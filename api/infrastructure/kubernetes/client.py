from __future__ import annotations

import copy
import http.client
import json
import math
import os
import re
import tempfile
import threading
import time
from collections.abc import Collection, Generator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import ClassVar

import yaml
from injector import inject, singleton
from kubernetes import client
from kubernetes import config as k8s_config
from kubernetes.client.exceptions import ApiException
from kubernetes.stream import portforward as k8s_portforward
from kubernetes.stream import stream as k8s_stream
from urllib3.exceptions import ReadTimeoutError

from api.core.config import Config

_SERVICE_ACCOUNT_TOKEN_PATH = "/var/run/secrets/kubernetes.io/serviceaccount/token"

# (connect, read) seconds for every cluster call that does not set its own. The read
# timeout bounds each wait for the next bytes, not the whole response. Without it a
# call waits forever on a stalled API server and holds its request thread meanwhile.
_DEFAULT_REQUEST_TIMEOUT = (5, 15)

# How long a followed log may stay silent before stream_pod_logs hands control back.
LOG_STREAM_IDLE_SECONDS = 15
# Extra seconds read back when a followed log resumes, to cover clock skew between the
# API pod and the node that stamps the lines; the overlap is dropped by timestamp.
_LOG_RESUME_MARGIN_SECONDS = 5
_LOG_TIMESTAMP = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,9}))?Z ")

# The kubelet's own HTTPS port, the same on every common distribution. Reading a node's
# configured port instead would take a cluster-wide `get nodes`.
KUBELET_PORT = 10250


CRASH_LOOP = "CrashLoopBackOff"
OUT_OF_MEMORY = "OOMKilled"
OUT_OF_MEMORY_LOOP = "OOMKilledCrashLoop"
CRASH_LOOPS = frozenset({CRASH_LOOP, OUT_OF_MEMORY_LOOP})
_STARTING_REASONS = frozenset({None, "ContainerCreating", "PodInitializing"})


@dataclass(frozen=True)
class PodHealth:
    ready: bool = False
    waiting_reason: str | None = None
    exited_at: datetime | None = None
    exit_reason: str | None = None
    exit_code: int | None = None


def kubelet_url(address: str, port: int = KUBELET_PORT) -> str:
    """The base URL of the kubelet at a node's address, IPv6 included."""
    host = f"[{address}]" if ":" in address else address
    return f"https://{host}:{port}"


def _log_line_stamp(line: str) -> tuple[str, str] | None:
    """A sortable key for the RFC 3339 timestamp the kubelet puts on a log line.

    The fraction is trimmed of trailing zeros, so it is padded before comparing.
    """
    match = _LOG_TIMESTAMP.match(line)
    if match is None:
        return None
    return match.group(1), (match.group(2) or "").ljust(9, "0")


class _DefaultTimeoutApiClient(client.ApiClient):
    """An ApiClient whose calls time out unless the call sets ``_request_timeout``."""

    def call_api(self, *args, _request_timeout=None, **kwargs):
        return super().call_api(*args, _request_timeout=_request_timeout or _DEFAULT_REQUEST_TIMEOUT, **kwargs)


class BoundedLines:
    """Splits streamed text into lines, holding at most ``max_chars`` of an unfinished one.

    A line that grows past the limit is dropped whole, including the part still to come.
    """

    def __init__(self, max_chars: int) -> None:
        self.max_chars = max_chars
        self.pending = ""
        self._overlong = False  # dropping the rest of a line that passed max_chars

    def feed(self, text: str) -> list[str]:
        *complete, self.pending = (self.pending + text).split("\n")
        lines = []
        for line in complete:
            if not self._overlong and len(line) <= self.max_chars:
                lines.append(line)
            self._overlong = False
        if len(self.pending) > self.max_chars:
            self.pending, self._overlong = "", True
        return lines

    def rest(self) -> list[str]:
        """The unfinished line once the stream has ended, unless it is empty or dropped."""
        rest, self.pending = self.pending, ""
        return [rest] if rest and not self._overlong else []


@inject
@dataclass
@singleton
class KubernetesClient:
    """Cluster access is configured lazily, on first actual API call, not at
    construction time. The DI container builds this as a singleton on app startup
    regardless of whether the current request needs it, so eagerly loading a
    kubeconfig here would crash the whole API (including routes that have nothing
    to do with agent lifecycle) whenever no cluster is reachable — e.g. plain
    `docker compose up` without minikube/a real cluster."""

    config: Config
    _apps_v1_client: client.AppsV1Api | None = field(init=False, default=None)
    _core_v1_client: client.CoreV1Api | None = field(init=False, default=None)
    _batch_v1_client: client.BatchV1Api | None = field(init=False, default=None)
    _stream_core_v1_client: client.CoreV1Api | None = field(init=False, default=None)
    _kubeconfig_path: str | None = field(init=False, default=None)
    _configure_lock: threading.Lock = field(init=False, default_factory=threading.Lock, repr=False)

    def _ensure_configured(self) -> None:
        # The environment health page reads from several threads at once, so the first calls
        # can race. The core client is set last, so once it is set every client is.
        if self._core_v1_client is not None:
            return
        with self._configure_lock:
            if self._core_v1_client is None:
                self._configure()

    def _configure(self) -> None:
        if self.config.k8s_kubeconfig_path:
            self._kubeconfig_path = self._resolve_kubeconfig(self.config.k8s_kubeconfig_path)
            k8s_config.load_kube_config(config_file=self._kubeconfig_path)
        else:
            try:
                k8s_config.load_incluster_config()
            except k8s_config.ConfigException:
                try:
                    k8s_config.load_kube_config()
                except k8s_config.ConfigException as e:
                    raise k8s_config.ConfigException(
                        "No Kubernetes cluster is configured (no in-cluster config, no "
                        "~/.kube/config, and K8S_KUBECONFIG_PATH is unset). Agent lifecycle "
                        "features need a real cluster; set K8S_KUBECONFIG_PATH to point at one."
                    ) from e
        api_client = _DefaultTimeoutApiClient()
        self._apps_v1_client = client.AppsV1Api(api_client=api_client)
        self._batch_v1_client = client.BatchV1Api(api_client=api_client)
        if self.config.k8s_kubeconfig_path:
            stream_api_client = k8s_config.new_client_from_config(config_file=self._kubeconfig_path)
        else:
            stream_api_client = client.ApiClient()
        self._stream_core_v1_client = client.CoreV1Api(api_client=stream_api_client)
        # Set last: _ensure_configured treats a core client as "fully configured".
        self._core_v1_client = client.CoreV1Api(api_client=api_client)

    @property
    def _apps_v1(self) -> client.AppsV1Api:
        self._ensure_configured()
        assert self._apps_v1_client is not None
        return self._apps_v1_client

    @_apps_v1.setter
    def _apps_v1(self, value: client.AppsV1Api) -> None:
        self._apps_v1_client = value

    @property
    def _core_v1(self) -> client.CoreV1Api:
        self._ensure_configured()
        assert self._core_v1_client is not None
        return self._core_v1_client

    @_core_v1.setter
    def _core_v1(self, value: client.CoreV1Api) -> None:
        self._core_v1_client = value

    @property
    def _batch_v1(self) -> client.BatchV1Api:
        self._ensure_configured()
        assert self._batch_v1_client is not None
        return self._batch_v1_client

    @_batch_v1.setter
    def _batch_v1(self, value: client.BatchV1Api) -> None:
        self._batch_v1_client = value

    @property
    def _stream_core_v1(self) -> client.CoreV1Api:
        self._ensure_configured()
        assert self._stream_core_v1_client is not None
        return self._stream_core_v1_client

    @_stream_core_v1.setter
    def _stream_core_v1(self, value: client.CoreV1Api) -> None:
        self._stream_core_v1_client = value

    @staticmethod
    def _incluster_apiserver() -> str | None:
        """The in-cluster API server URL when running inside a pod, else None.

        Detection mirrors the official client's load_incluster_config: the kubelet
        injects KUBERNETES_SERVICE_HOST into every pod and mounts the service
        account token at a well-known path. Both must be present, so a stray
        KUBERNETES_SERVICE_HOST exported in a local shell does not trigger a
        rewrite.
        """
        host = os.environ.get("KUBERNETES_SERVICE_HOST")
        if not host or not os.path.exists(_SERVICE_ACCOUNT_TOKEN_PATH):
            return None
        port = os.environ.get("KUBERNETES_SERVICE_PORT_HTTPS") or os.environ.get("KUBERNETES_SERVICE_PORT", "443")
        if ":" in host:  # IPv6 literal
            host = f"[{host}]"
        return f"https://{host}:{port}"

    @staticmethod
    def _resolve_kubeconfig(path: str) -> str:
        """Returns a kubeconfig path whose server host points at the in-cluster API
        when running inside a pod. The mounted kubeconfig may carry an external or
        loopback host (e.g. k3s's 127.0.0.1) that is unreachable from a pod; the
        cluster CA still validates the in-cluster host, so only the server changes.
        Off-cluster the original path is returned unchanged.
        """
        apiserver = KubernetesClient._incluster_apiserver()
        if not apiserver:
            return path
        with open(path) as f:
            kubeconfig = yaml.safe_load(f)
        changed = False
        for entry in kubeconfig.get("clusters", []):
            cluster = entry.get("cluster", {})
            if cluster.get("server") != apiserver:
                cluster["server"] = apiserver
                changed = True
        if not changed:
            return path
        patched = os.path.join(tempfile.gettempdir(), "agentbarn-kubeconfig-incluster.yaml")
        with open(patched, "w") as f:
            yaml.safe_dump(kubeconfig, f)
        return patched

    def _create_or_get(self, create_fn, read_fn, namespace: str, manifest):
        try:
            return create_fn(namespace, manifest)
        except ApiException as e:
            if e.status == 409:
                return read_fn(manifest.metadata.name, namespace)
            raise

    def _delete_ignoring_not_found(self, delete_fn, name: str, namespace: str) -> None:
        try:
            delete_fn(name, namespace)
        except ApiException as e:
            if e.status != 404:
                raise

    def _get_or_none(self, read_fn, name: str, namespace: str):
        try:
            return read_fn(name, namespace)
        except ApiException as e:
            if e.status == 404:
                return None
            raise

    def create_deployment(self, namespace: str, manifest: client.V1Deployment) -> client.V1Deployment:
        return self._create_or_get(
            self._apps_v1.create_namespaced_deployment,
            self._apps_v1.read_namespaced_deployment,
            namespace,
            manifest,
        )

    def delete_deployment(self, name: str, namespace: str) -> None:
        self._delete_ignoring_not_found(self._apps_v1.delete_namespaced_deployment, name, namespace)

    def wait_for_termination(self, name: str, namespace: str, timeout: float = 60) -> None:
        deadline = time.monotonic() + timeout
        while self.has_pods_for_deployment(name, namespace):
            if time.monotonic() >= deadline:
                raise RuntimeError("Previous Agent runtime is still terminating")
            time.sleep(0.5)

    def get_deployment(self, name: str, namespace: str) -> client.V1Deployment | None:
        return self._get_or_none(self._apps_v1.read_namespaced_deployment, name, namespace)

    def list_deployments(self, namespace: str, label_selector: str = "") -> list[client.V1Deployment]:
        return self._apps_v1.list_namespaced_deployment(
            namespace, label_selector=label_selector, _request_timeout=10
        ).items

    def create_service(self, namespace: str, manifest: client.V1Service) -> client.V1Service:
        # Not _create_or_get: agent stop keeps the Service (stable ClusterIP),
        # so a restart must refresh its labels and ports here, or new monitoring
        # labels (org-name, agent-name, agentbarn.io/component) and the runtime
        # Teams webhook port would never propagate. JSON Patch replaces the port
        # list outright so a disabled Connection's port is dropped too.
        try:
            return self._core_v1.create_namespaced_service(namespace, manifest)
        except ApiException as e:
            if e.status != 409:
                raise
            patch = [{"op": "add", "path": "/metadata/labels", "value": manifest.metadata.labels or {}}]
            if manifest.spec is not None and manifest.spec.ports:
                ports = client.ApiClient().sanitize_for_serialization(manifest.spec.ports)
                patch.append({"op": "replace", "path": "/spec/ports", "value": ports})
            self._core_v1.patch_namespaced_service(manifest.metadata.name, namespace, patch)
            return self._core_v1.read_namespaced_service(manifest.metadata.name, namespace)

    def delete_service(self, name: str, namespace: str) -> None:
        self._delete_ignoring_not_found(self._core_v1.delete_namespaced_service, name, namespace)

    def get_service(self, name: str, namespace: str) -> client.V1Service | None:
        return self._get_or_none(self._core_v1.read_namespaced_service, name, namespace)

    def list_services(self, namespace: str, label_selector: str = "") -> list[client.V1Service]:
        return self._core_v1.list_namespaced_service(
            namespace, label_selector=label_selector, _request_timeout=10
        ).items

    def create_pvc(self, namespace: str, manifest: client.V1PersistentVolumeClaim) -> client.V1PersistentVolumeClaim:
        return self._create_or_get(
            self._core_v1.create_namespaced_persistent_volume_claim,
            self._core_v1.read_namespaced_persistent_volume_claim,
            namespace,
            manifest,
        )

    def resize_pvc(self, name: str, namespace: str, storage: str) -> None:
        """Ask for more storage on an existing claim. Kubernetes refuses a smaller request,
        and any request on storage that cannot grow (local-path), with an ApiException."""
        self._core_v1.patch_namespaced_persistent_volume_claim(
            name, namespace, {"spec": {"resources": {"requests": {"storage": storage}}}}, _request_timeout=10
        )

    def delete_pvc(self, name: str, namespace: str) -> None:
        self._delete_ignoring_not_found(self._core_v1.delete_namespaced_persistent_volume_claim, name, namespace)

    def get_pvc(self, name: str, namespace: str) -> client.V1PersistentVolumeClaim | None:
        return self._get_or_none(self._core_v1.read_namespaced_persistent_volume_claim, name, namespace)

    def list_pvcs(self, namespace: str, label_selector: str = "") -> list[client.V1PersistentVolumeClaim]:
        return self._core_v1.list_namespaced_persistent_volume_claim(
            namespace, label_selector=label_selector, _request_timeout=10
        ).items

    def create_secret(self, namespace: str, manifest: client.V1Secret) -> client.V1Secret:
        return self._create_or_get(
            self._core_v1.create_namespaced_secret,
            self._core_v1.read_namespaced_secret,
            namespace,
            manifest,
        )

    def delete_secret(self, name: str, namespace: str) -> None:
        self._delete_ignoring_not_found(self._core_v1.delete_namespaced_secret, name, namespace)

    def get_secret(self, name: str, namespace: str) -> client.V1Secret | None:
        return self._get_or_none(self._core_v1.read_namespaced_secret, name, namespace)

    def list_secrets(self, namespace: str, label_selector: str = "") -> list[client.V1Secret]:
        return self._core_v1.list_namespaced_secret(namespace, label_selector=label_selector).items

    def create_config_map(self, namespace: str, manifest: client.V1ConfigMap) -> client.V1ConfigMap:
        return self._create_or_get(
            self._core_v1.create_namespaced_config_map,
            self._core_v1.read_namespaced_config_map,
            namespace,
            manifest,
        )

    def delete_config_map(self, name: str, namespace: str) -> None:
        self._delete_ignoring_not_found(self._core_v1.delete_namespaced_config_map, name, namespace)

    def get_config_map(self, name: str, namespace: str) -> client.V1ConfigMap | None:
        return self._get_or_none(self._core_v1.read_namespaced_config_map, name, namespace)

    def get_config_map_metadata(self, name: str, namespace: str) -> client.V1ObjectMeta | None:
        """A ConfigMap's metadata alone, or None when it does not exist; for background reads that
        must not hang."""
        found = self._get_or_none(
            lambda n, ns: self._core_v1.read_namespaced_config_map(n, ns, _request_timeout=10), name, namespace
        )
        return found.metadata if found is not None else None

    def get_secret_metadata(self, name: str, namespace: str) -> client.V1ObjectMeta | None:
        """A Secret's metadata alone, or None when it does not exist. Its data is read with it, as
        the API offers no narrower read, and dropped here."""
        found = self._get_or_none(
            lambda n, ns: self._core_v1.read_namespaced_secret(n, ns, _request_timeout=10), name, namespace
        )
        return found.metadata if found is not None else None

    def delete_if_uid(self, resource: str, name: str, namespace: str, uid: str) -> bool:
        """Delete one object only while it is still the one with `uid`: one made again under the
        same name since is refused with a 409, which is raised. `resource` is `deployment`,
        `service`, `persistentvolumeclaim`, `secret` or `configmap`. Returns False when it is
        already gone."""
        delete = {
            "deployment": self._apps_v1.delete_namespaced_deployment,
            "service": self._core_v1.delete_namespaced_service,
            "persistentvolumeclaim": self._core_v1.delete_namespaced_persistent_volume_claim,
            "secret": self._core_v1.delete_namespaced_secret,
            "configmap": self._core_v1.delete_namespaced_config_map,
        }[resource]
        try:
            delete(
                name,
                namespace,
                body=client.V1DeleteOptions(preconditions=client.V1Preconditions(uid=uid)),
                _request_timeout=10,
            )
        except ApiException as e:
            if e.status == 404:
                return False
            raise
        return True

    def create_job(self, namespace: str, manifest: client.V1Job) -> client.V1Job:
        return self._batch_v1.create_namespaced_job(namespace, manifest)

    def delete_job(self, name: str, namespace: str) -> None:
        try:
            self._batch_v1.delete_namespaced_job(name, namespace, propagation_policy="Background")
        except ApiException as e:
            if e.status != 404:
                raise

    def get_job(self, name: str, namespace: str) -> client.V1Job | None:
        return self._get_or_none(self._batch_v1.read_namespaced_job, name, namespace)

    def list_jobs(self, namespace: str, label_selector: str = "") -> list[client.V1Job]:
        return self._batch_v1.list_namespaced_job(namespace, label_selector=label_selector).items

    def list_config_maps(self, namespace: str, label_selector: str = "") -> list[client.V1ConfigMap]:
        return self._core_v1.list_namespaced_config_map(namespace, label_selector=label_selector).items

    # Namespace-wide reads for the environment health page. Each is bounded by a request
    # timeout, since one slow answer should not hold the page, and each raises ApiException
    # as the cluster answered it: the caller tells a refusal (403) from an outage.

    def list_pods(self, namespace: str) -> list[client.V1Pod]:
        return self._core_v1.list_namespaced_pod(namespace, _request_timeout=10).items

    def list_stateful_sets(self, namespace: str) -> list[client.V1StatefulSet]:
        return self._apps_v1.list_namespaced_stateful_set(namespace, _request_timeout=10).items

    def list_replica_sets(self, namespace: str) -> list[client.V1ReplicaSet]:
        return self._apps_v1.list_namespaced_replica_set(namespace, _request_timeout=10).items

    def list_resource_quotas(self, namespace: str) -> list[client.V1ResourceQuota]:
        return self._core_v1.list_namespaced_resource_quota(namespace, _request_timeout=10).items

    def list_cron_jobs(self, namespace: str) -> list[client.V1CronJob]:
        return self._batch_v1.list_namespaced_cron_job(namespace, _request_timeout=10).items

    def list_namespace_jobs(self, namespace: str) -> list[client.V1Job]:
        return self._batch_v1.list_namespaced_job(namespace, _request_timeout=10).items

    def list_warning_events(self, namespace: str) -> list[client.CoreV1Event]:
        return self._core_v1.list_namespaced_event(namespace, field_selector="type=Warning", _request_timeout=10).items

    def kubelet_stats_summary(self, address: str, *, port: int = KUBELET_PORT) -> object:
        """One node's kubelet stats/summary, as parsed JSON, read from the kubelet directly.

        The kubelet authorizes `/stats/*` as `get` on `nodes/stats`, which an install grants
        only by opting in (`k8s/kubelet-stats-reader.yaml`). Not through the API server's node
        proxy: that takes `nodes/proxy`, which also reaches the kubelet's exec and port-forward.

        It goes with this client's own credentials, so the kubelet's certificate must chain to
        the cluster CA: a node that cannot prove it is the node is never sent them. The API
        server's TLS name, if the kubeconfig sets one, is not the kubelet's. A client
        certificate (`cert_file`/`key_file`) and any proxy the kubeconfig sets go along too, as
        they would to the API server. No retries: a node that does not answer is reported on
        the next load, and holds a read thread meanwhile.
        """
        cluster_configuration = self._core_v1.api_client.configuration
        # Refreshes the token on the client's own configuration, as any API call would. The
        # loaders keep it under `BearerToken`; `authorization` is the key older clients used.
        token = cluster_configuration.get_api_key_with_prefix("BearerToken", alias="authorization")
        configuration = copy.deepcopy(cluster_configuration)
        # The config loaders' refresh hook re-applies everything they loaded before each call,
        # the API server's host included, which would send this request there instead.
        configuration.refresh_api_key_hook = None
        configuration.api_key = {"BearerToken": token} if token else {}
        configuration.api_key_prefix = {}
        configuration.host = kubelet_url(address, port)
        configuration.tls_server_name = None
        configuration.verify_ssl = True
        configuration.retries = 0
        with client.ApiClient(configuration) as api_client:
            response = api_client.call_api(
                "/stats/summary",
                "GET",
                header_params={"Accept": "application/json"},
                auth_settings=["BearerToken"],
                _return_http_data_only=True,
                _preload_content=False,
                _request_timeout=10,
            )
            return json.loads(response.data)

    def _newest_pod(self, label_selector: str, namespace: str) -> client.V1Pod | None:
        pods = self._core_v1.list_namespaced_pod(namespace, label_selector=label_selector)
        return self._newest_of(pods.items)

    @staticmethod
    def _newest_of(pods: list[client.V1Pod]) -> client.V1Pod | None:
        candidates = [p for p in pods if p.metadata.deletion_timestamp is None]
        if not candidates:
            return None
        return max(candidates, key=lambda p: p.metadata.creation_timestamp or datetime.min.replace(tzinfo=UTC))

    def _newest_job_pod(self, job_name: str, namespace: str) -> client.V1Pod | None:
        return self._newest_pod(f"job-name={job_name}", namespace)

    def get_pod_name_for_job(self, job_name: str, namespace: str) -> str | None:
        pod = self._newest_job_pod(job_name, namespace)
        return pod.metadata.name if pod is not None else None

    def get_job_exit_code(self, job_name: str, namespace: str) -> int | None:
        pod = self._newest_job_pod(job_name, namespace)
        if pod is None:
            return None
        for container_status in pod.status.container_statuses or []:
            terminated = container_status.state.terminated if container_status.state else None
            if terminated is not None and terminated.exit_code is not None:
                return terminated.exit_code
        return None

    def read_job_logs(
        self,
        job_name: str,
        namespace: str,
        tail_lines: int = 50,
        container: str = "archive",
    ) -> str | None:
        pod_name = self.get_pod_name_for_job(job_name, namespace)
        if pod_name is None:
            return None
        try:
            response = self._core_v1.read_namespaced_pod_log(
                pod_name,
                namespace,
                container=container,
                tail_lines=tail_lines,
                _preload_content=False,
            )
        except ApiException as e:
            if e.status in (400, 403, 404):
                return None
            raise
        return response.data.decode("utf-8", errors="replace")

    def has_pods_for_deployment(self, deployment_name: str, namespace: str) -> bool:
        """Whether any pod still exists, including one that is terminating.

        Deliberately not ``get_pod_name_for_deployment``, which skips pods carrying a
        deletion timestamp: a pod on its way out still holds the volume, and that is
        exactly the state a caller needs to see.
        """
        pods = self._core_v1.list_namespaced_pod(namespace, label_selector=f"app={deployment_name}")
        return bool(pods.items)

    def get_pod_name_for_deployment(self, deployment_name: str, namespace: str) -> str | None:
        pods = self._core_v1.list_namespaced_pod(namespace, label_selector=f"app={deployment_name}")
        for pod in pods.items:
            if pod.status.phase == "Running" and pod.metadata.deletion_timestamp is None:
                return pod.metadata.name
        return None

    _TERMINAL_WAITING_REASONS: ClassVar[set[str]] = {
        "CrashLoopBackOff",
        "ImagePullBackOff",
        "ErrImagePull",
        "CreateContainerConfigError",
        "CreateContainerError",
    }

    def get_pod_readiness(self, deployment_name: str, namespace: str) -> tuple[str | None, str | None]:
        """Returns (status, reason). status is one of: 'ready', 'initializing', 'crashed', None."""
        return self._readiness_of(self._newest_pod(f"app={deployment_name}", namespace))

    # Names per label selector, so a long list stays well inside the API server's URL limit.
    _READINESS_BATCH = 50

    def get_pods_readiness(
        self, deployment_names: Collection[str], namespace: str
    ) -> dict[str, tuple[str | None, str | None]]:
        """``get_pod_readiness`` for many Deployments, with one cluster read per 50 names
        rather than one per Deployment. Every name asked about gets an entry."""
        return {name: self._readiness_of(pod) for name, pod in self._newest_pods(deployment_names, namespace).items()}

    def get_pods_health(self, deployment_names: Collection[str], namespace: str) -> dict[str, PodHealth]:
        return {name: self._health_of(pod) for name, pod in self._newest_pods(deployment_names, namespace).items()}

    def _newest_pods(self, deployment_names: Collection[str], namespace: str) -> dict[str, client.V1Pod | None]:
        names = sorted(set(deployment_names))
        pods_by_app: dict[str, list[client.V1Pod]] = {name: [] for name in names}
        for start in range(0, len(names), self._READINESS_BATCH):
            chunk = names[start : start + self._READINESS_BATCH]
            pods = self._core_v1.list_namespaced_pod(namespace, label_selector=f"app in ({','.join(chunk)})")
            for pod in pods.items:
                app = (pod.metadata.labels or {}).get("app")
                if app in pods_by_app:
                    pods_by_app[app].append(pod)
        return {name: self._newest_of(pods) for name, pods in pods_by_app.items()}

    @staticmethod
    def _health_of(pod: client.V1Pod | None) -> PodHealth:
        if pod is None or (pod.status.phase == "Failed" and pod.status.reason):
            return PodHealth()
        containers = pod.status.container_statuses or []
        waiting = [
            status.state.waiting.reason
            for status in [*(pod.status.init_container_statuses or []), *containers]
            if status.state and status.state.waiting and status.state.waiting.reason not in _STARTING_REASONS
        ]
        exits = [
            state.terminated
            for status in containers
            for state in (status.state, status.last_state)
            if state and state.terminated and state.terminated.finished_at
        ]
        last_exit = max(exits, key=lambda ended: ended.finished_at, default=None)
        return PodHealth(
            ready=any(c.type == "Ready" and c.status == "True" for c in pod.status.conditions or []),
            waiting_reason=next(iter(waiting), None),
            exited_at=last_exit.finished_at if last_exit else None,
            exit_reason=last_exit.reason if last_exit else None,
            exit_code=last_exit.exit_code if last_exit else None,
        )

    def _readiness_of(self, pod: client.V1Pod | None) -> tuple[str | None, str | None]:
        if pod is None:
            return None, None
        if pod.status.phase == "Failed":
            reason = None
            for cs in pod.status.container_statuses or []:
                if cs.state and cs.state.terminated:
                    reason = cs.state.terminated.reason or (
                        f"exit code {cs.state.terminated.exit_code}"
                        if cs.state.terminated.exit_code is not None
                        else None
                    )
                    break
            return "crashed", reason
        if pod.status.phase in ("Pending", "Running"):
            conditions = pod.status.conditions or []
            if any(c.type == "Ready" and c.status == "True" for c in conditions):
                return "ready", None
            for cs in pod.status.container_statuses or []:
                if cs.state and cs.state.waiting and cs.state.waiting.reason in self._TERMINAL_WAITING_REASONS:
                    ended = cs.last_state.terminated if cs.last_state else None
                    if cs.state.waiting.reason == CRASH_LOOP and ended and ended.reason == OUT_OF_MEMORY:
                        return "crashed", OUT_OF_MEMORY_LOOP
                    return "crashed", cs.state.waiting.reason
            return "initializing", None
        return None, None

    def runtime_has_exited(self, deployment_name: str, namespace: str) -> bool:
        """Runtime exit evidence, excluding retryable image/configuration failures."""
        pod = self._newest_pod(f"app={deployment_name}", namespace)
        if pod is None:
            return False
        containers = pod.status.container_statuses or []
        if pod.status.phase == "Failed" and any(cs.state and cs.state.terminated for cs in containers):
            return True
        return any(cs.state and cs.state.waiting and cs.state.waiting.reason == "CrashLoopBackOff" for cs in containers)

    def get_pod_image(self, deployment_name: str, namespace: str) -> str | None:
        """The runtime image the Agent's newest pod is actually running, if any.

        An Agent's "previous runtime" during a managed update is what its pod
        proves it ran — not what the platform pin or the pin column says —
        because both can move underneath a long-running pod.
        """
        pod = self._newest_pod(f"app={deployment_name}", namespace)
        if pod is None:
            return None
        for container in pod.spec.containers or []:
            if container.name == "agent":
                return container.image
        return None

    def get_pod_restart_count(self, deployment_name: str, namespace: str) -> int:
        """How many times the newest pod's agent container has restarted; 0 if unknown."""
        pod = self._newest_pod(f"app={deployment_name}", namespace)
        if pod is None:
            return 0
        for container_status in pod.status.container_statuses or []:
            if container_status.name == "agent":
                return container_status.restart_count or 0
        return 0

    def get_runtime_diagnostics(
        self, deployment_name: str, namespace: str, *, include_logs: bool = True
    ) -> dict[str, object]:
        """Bounded evidence from the newest non-deleting pod, including failed pods.

        Container messages and cluster exception bodies are deliberately excluded.
        Log text follows the existing activity-authorized Agent log boundary.
        `include_logs=False` skips the log reads entirely, for callers outside that
        boundary (the Platform view), which want only restarts and why the last one ended.
        """
        result: dict[str, object] = {"observed_at": datetime.now(UTC), "available": False}
        pods = self._core_v1.list_namespaced_pod(
            namespace,
            label_selector=f"app={deployment_name}",
            _request_timeout=10,
        )
        candidates = [p for p in pods.items if p.metadata.deletion_timestamp is None]
        if not candidates:
            return result
        pod = max(candidates, key=lambda p: p.metadata.creation_timestamp)
        result.update(available=True, pod_created_at=pod.metadata.creation_timestamp)
        container = next((c for c in pod.status.container_statuses or [] if c.name == "agent"), None)
        if container is None:
            return result
        result.update(restart_count=container.restart_count, ready=container.ready)
        waiting = container.state.waiting if container.state else None
        if waiting:
            result["waiting_reason"] = (
                waiting.reason
                if waiting.reason in self._TERMINAL_WAITING_REASONS | {"ContainerCreating", "PodInitializing"}
                else "Unknown"
            )
        terminated = container.state.terminated if container.state else None
        if terminated is None and container.last_state:
            terminated = container.last_state.terminated
        if terminated:
            result.update(
                termination_reason=terminated.reason
                if terminated.reason in {"OOMKilled", "Error", "Completed", "ContainerCannotRun"}
                else "Unknown",
                exit_code=terminated.exit_code,
                finished_at=terminated.finished_at,
            )
        for previous, key in ((False, "current"), (True, "previous")):
            if not include_logs:
                break
            if previous and not container.restart_count:
                continue
            try:
                # `_preload_content=False` and an explicit decode, as stream_pod_logs
                # does: preloaded content comes back as the *repr* of the response
                # bytes, so every line would arrive inside one `b"...\\n..."` string
                # and splitlines() would find a single line.
                response = self._core_v1.read_namespaced_pod_log(
                    pod.metadata.name,
                    namespace,
                    container="agent",
                    previous=previous,
                    tail_lines=100,
                    limit_bytes=32000,
                    timestamps=True,
                    _preload_content=False,
                    _request_timeout=10,
                )
                try:
                    # Nothing raises when the content is not preloaded, so the
                    # status has to be read rather than caught.
                    if response.status in (400, 403, 404):
                        continue
                    if response.status >= 400:
                        raise ApiException(http_resp=response)
                    logs = response.data.decode("utf-8", errors="replace")
                finally:
                    response.close()
                result[f"{key}_logs"] = logs.splitlines()
                result[f"{key}_logs_available"] = True
            except ApiException as error:
                if error.status not in (400, 403, 404):
                    raise
                # A container may disappear or not have started yet. Missing
                # evidence is distinct from a successful read of an empty log.
        return result

    def read_pod_logs(
        self,
        deployment_name: str,
        namespace: str,
        tail_lines: int = 100,
        container: str = "agent",
    ) -> str | None:
        pod_name = self.get_pod_name_for_deployment(deployment_name, namespace)
        if pod_name is None:
            return None
        try:
            # Not preloaded, then decoded: preloading hands back the repr of the
            # response bytes (`b"line\\nline"`), which reads as a single escaped
            # line everywhere it is split. See stream_pod_logs for the same idiom.
            response = self._core_v1.read_namespaced_pod_log(
                pod_name,
                namespace,
                container=container,
                tail_lines=tail_lines,
                timestamps=True,
                _preload_content=False,
            )
            try:
                if response.status == 404:
                    return None
                if response.status >= 400:
                    raise ApiException(http_resp=response)
                return response.data.decode("utf-8", errors="replace")
            finally:
                response.close()
        except ApiException as e:
            if e.status == 404:
                return None
            raise

    def stream_pod_logs(
        self,
        deployment_name: str,
        namespace: str,
        tail_lines: int = 0,
        container: str = "agent",
    ) -> Generator[str | None]:
        """Follows the pod's log, yielding each line as it arrives.

        After ``LOG_STREAM_IDLE_SECONDS`` without a line it yields ``None`` rather than
        keep waiting, so the caller, and the thread it reads on, regains control even
        from a silent pod: a stream whose client has gone can then be dropped. Reading
        on resumes from the last line seen, without repeating or skipping any.
        """
        pod_name = self.get_pod_name_for_deployment(deployment_name, namespace)
        if pod_name is None:
            return
        last_stamp: tuple[str, str] | None = None
        while True:
            if last_stamp is None:
                window = {"tail_lines": tail_lines}
            else:
                last_at = datetime.strptime(last_stamp[0], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=UTC)
                behind = (datetime.now(UTC) - last_at).total_seconds()
                window = {"since_seconds": max(1, math.ceil(behind)) + _LOG_RESUME_MARGIN_SECONDS}
            resp = self._core_v1.read_namespaced_pod_log(
                pod_name,
                namespace,
                container=container,
                follow=True,
                timestamps=True,
                _preload_content=False,
                _request_timeout=(_DEFAULT_REQUEST_TIMEOUT[0], LOG_STREAM_IDLE_SECONDS),
                **window,
            )
            try:
                for raw_line in resp:
                    line = raw_line.decode("utf-8", errors="replace").rstrip("\n")
                    stamp = _log_line_stamp(line)
                    if stamp is not None:
                        if last_stamp is not None and stamp <= last_stamp:
                            continue
                        last_stamp = stamp
                    yield line
                return
            except ReadTimeoutError:
                pass
            finally:
                resp.close()
                resp.release_conn()
            yield None

    def exec_command(self, pod_name: str, namespace: str, command: list[str]) -> str:
        ws = k8s_stream(
            self._stream_core_v1.connect_get_namespaced_pod_exec,
            pod_name,
            namespace,
            command=command,
            stdout=True,
            stderr=True,
            stdin=False,
            tty=False,
            _preload_content=False,
            _request_timeout=30,
        )
        ws.run_forever(timeout=30)
        if ws.is_open():
            ws.close()
            raise RuntimeError("exec timed out")
        stdout = ws.read_channel(1)  # STDOUT_CHANNEL
        stderr = ws.read_channel(2)  # STDERR_CHANNEL
        try:
            rc = ws.returncode
        except Exception:
            rc = -1
        ws.close()
        if rc != 0:
            raise RuntimeError(stderr.strip() or f"exec failed with code {rc}")
        return stdout

    def stream_exec_lines(
        self,
        pod_name: str,
        namespace: str,
        command: list[str],
        *,
        container: str = "agent",
        idle_seconds: float = 5,
        max_seconds: float | None = None,
        max_line_chars: int = 1_000_000,
    ) -> Generator[str | None]:
        """Runs ``command`` in the pod and yields each stdout line as it is written.

        Yields ``None`` after ``idle_seconds`` without output, so the caller regains
        control from a quiet command and can drop a stream whose client has gone.
        Closing the generator closes the exec session, as does passing
        ``max_seconds``; closing does not reliably stop the command, so it must bound
        its own lifetime too. A line longer than ``max_line_chars`` is dropped, since
        pod output is the Agent's to write.
        """
        deadline = None if max_seconds is None else time.monotonic() + max_seconds
        ws = k8s_stream(
            self._stream_core_v1.connect_get_namespaced_pod_exec,
            pod_name,
            namespace,
            command=command,
            container=container,
            stdout=True,
            stderr=False,
            stdin=False,
            tty=False,
            _preload_content=False,
        )
        lines = BoundedLines(max_line_chars)
        try:
            while ws.is_open() and (deadline is None or time.monotonic() < deadline):
                ws.update(timeout=idle_seconds)
                if not ws.peek_stdout():
                    yield None
                    continue
                yield from lines.feed(ws.read_stdout())
            if ws.is_open():
                return
            yield from lines.feed(ws.read_stdout() if ws.peek_stdout() else "")
            yield from lines.rest()
        finally:
            ws.close()

    def fetch_agent_healthz(self, service_name: str, namespace: str) -> dict:
        host = f"{service_name}.{namespace}"
        try:
            conn = http.client.HTTPConnection(host, 8081, timeout=5)
            conn.request("GET", "/healthz")
            response = conn.getresponse()
            return json.loads(response.read())
        except Exception:
            return self._fetch_agent_healthz_via_port_forward(service_name, namespace)

    def _fetch_agent_healthz_via_port_forward(self, service_name: str, namespace: str) -> dict:
        pod_name = self.get_pod_name_for_deployment(service_name, namespace)
        if not pod_name:
            raise RuntimeError(f"No running pod found for {service_name}")

        pf = k8s_portforward(
            self._stream_core_v1.connect_get_namespaced_pod_portforward,
            pod_name,
            namespace,
            ports=str(8081),
        )
        try:
            sock = pf.socket(8081)
            conn = http.client.HTTPConnection("localhost", 8081, timeout=5)
            conn.sock = sock
            conn.request("GET", "/healthz")
            response = conn.getresponse()
            return json.loads(response.read())
        except Exception as exc:
            raise RuntimeError(f"healthz unreachable for {service_name}: {exc}") from exc
        finally:
            pf.close()

    def proxy_to_agent(
        self,
        service_name: str,
        namespace: str,
        port: int,
        path: str,
        method: str,
        body: bytes,
        headers: dict[str, str],
    ) -> tuple[int, bytes, dict[str, str]]:
        host = f"{service_name}.{namespace}"
        try:
            conn = http.client.HTTPConnection(host, port, timeout=30)
            conn.request(method, path, body=body, headers=headers)
            resp = conn.getresponse()
            return resp.status, resp.read(), dict(resp.getheaders())
        except OSError:
            return self._proxy_to_agent_via_port_forward(service_name, namespace, port, path, method, body, headers)

    def _proxy_to_agent_via_port_forward(
        self,
        service_name: str,
        namespace: str,
        port: int,
        path: str,
        method: str,
        body: bytes,
        headers: dict[str, str],
    ) -> tuple[int, bytes, dict[str, str]]:
        pod_name = self.get_pod_name_for_deployment(service_name, namespace)
        if not pod_name:
            raise RuntimeError(f"No running pod found for {service_name}")

        pf = k8s_portforward(
            self._stream_core_v1.connect_get_namespaced_pod_portforward,
            pod_name,
            namespace,
            ports=str(port),
        )
        try:
            sock = pf.socket(port)
            conn = http.client.HTTPConnection("localhost", port, timeout=30)
            conn.sock = sock
            conn.request(method, path, body=body, headers=headers)
            resp = conn.getresponse()
            return resp.status, resp.read(), dict(resp.getheaders())
        finally:
            pf.close()
