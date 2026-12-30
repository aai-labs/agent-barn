import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import cast
from unittest.mock import MagicMock, patch

import yaml
from hamcrest import assert_that, calling, equal_to, none, not_none, raises
from kubernetes.client import (
    AppsV1Api,
    CoreV1Api,
    V1Deployment,
    V1ObjectMeta,
    V1Service,
)
from kubernetes.client.exceptions import ApiException
from urllib3 import HTTPConnectionPool
from urllib3.exceptions import ReadTimeoutError

from api.core.config import Config
from api.infrastructure.kubernetes import client as k8s_client_module
from api.infrastructure.kubernetes.client import KubernetesClient
from api.tests.core.givenpy import then, when


def _running_pod(name="agent-pod-abc"):
    return SimpleNamespace(
        metadata=SimpleNamespace(name=name, deletion_timestamp=None),
        status=SimpleNamespace(phase="Running"),
    )


class _FakeAppsApi:
    def __init__(self, resource=None, raises_on: dict | None = None):
        self._resource = resource
        self._raises_on = raises_on or {}

    def _maybe_raise(self, key):
        if key in self._raises_on:
            raise self._raises_on[key]

    def create_namespaced_deployment(self, _, body):
        self._maybe_raise("create")
        return body

    def read_namespaced_deployment(self, *_):
        self._maybe_raise("read")
        return self._resource

    def delete_namespaced_deployment(self, *_):
        self._maybe_raise("delete")

    def list_namespaced_deployment(self, *_, label_selector=""):
        return SimpleNamespace(items=[self._resource] if self._resource else [])


class _FakeCoreApi:
    def __init__(self, resource=None, pods=None, log_text=None, raises_on=None, log_status=200):
        self._resource = resource
        self._pods = pods or []
        self._log_text = log_text
        self._log_status = log_status
        self._raises_on = raises_on or {}

    def _maybe_raise(self, key):
        if key in self._raises_on:
            raise self._raises_on[key]

    def list_namespaced_service(self, *_, label_selector="", _request_timeout=None):
        return SimpleNamespace(items=[self._resource] if self._resource else [])

    def create_namespaced_service(self, _, body):
        self._maybe_raise("create")
        return body

    def read_namespaced_service(self, *_):
        self._maybe_raise("read")
        return self._resource

    def patch_namespaced_service(self, name, namespace, body):
        self._maybe_raise("patch")
        self.patched_service = (name, namespace, body)
        return self._resource

    def list_namespaced_pod(self, namespace, label_selector="", **kwargs):
        return SimpleNamespace(items=self._pods)

    def read_namespaced_pod_log(self, pod_name, namespace, **kwargs):
        if "read_log" in self._raises_on:
            raise self._raises_on["read_log"]
        if kwargs.get("follow") and not kwargs.get("_preload_content", True):
            return _FakeStreamResponse(self._log_text or "")
        if not kwargs.get("_preload_content", True):
            return _FakeLogResponse(self._log_text or "", status=self._log_status)
        # Preloaded content is the repr of the response bytes, not the text —
        # the real client's behaviour, and the reason callers must not preload.
        return str((self._log_text or "").encode())


class _FakeLogResponse:
    """An un-preloaded log response: raw bytes plus a status, as urllib3 returns."""

    def __init__(self, text: str, status: int = 200):
        self.data = text.encode()
        self.status = status

    def close(self):
        pass


class _FakeStreamResponse:
    def __init__(self, text: str):
        self._lines = [line.encode() for line in text.splitlines(keepends=True)]

    def __iter__(self):
        return iter(self._lines)

    def close(self):
        pass

    def release_conn(self):
        pass


def _make_client(apps_api=None, core_api=None) -> KubernetesClient:
    config = SimpleNamespace(k8s_kubeconfig_path=None, k8s_namespace="agent-farm")
    with (
        patch("kubernetes.config.load_incluster_config"),
        patch("kubernetes.config.load_kube_config"),
        patch("kubernetes.client.AppsV1Api"),
        patch("kubernetes.client.CoreV1Api"),
    ):
        c = KubernetesClient(cast(Config, config))
    c._apps_v1 = cast(AppsV1Api, apps_api or _FakeAppsApi())
    c._core_v1 = cast(CoreV1Api, core_api or _FakeCoreApi())
    return c


def test_create_deployment_returns_created_resource():
    manifest = V1Deployment(metadata=V1ObjectMeta(name="dep"))
    k8s = _make_client(apps_api=_FakeAppsApi())
    result = k8s.create_deployment("agent-farm", manifest)
    assert_that(result.metadata.name, equal_to("dep"))


def test_create_deployment_returns_existing_on_conflict():
    existing = V1Deployment(metadata=V1ObjectMeta(name="dep"))
    api = _FakeAppsApi(resource=existing, raises_on={"create": ApiException(status=409)})
    k8s = _make_client(apps_api=api)
    result = k8s.create_deployment("agent-farm", V1Deployment(metadata=V1ObjectMeta(name="dep")))
    assert_that(result, equal_to(existing))


def test_create_deployment_propagates_non_conflict_errors():
    api = _FakeAppsApi(raises_on={"create": ApiException(status=500)})
    k8s = _make_client(apps_api=api)
    assert_that(
        calling(k8s.create_deployment).with_args("agent-farm", V1Deployment(metadata=V1ObjectMeta(name="dep"))),
        raises(ApiException),
    )


def test_delete_deployment_succeeds():
    k8s = _make_client(apps_api=_FakeAppsApi())
    k8s.delete_deployment("dep", "agent-farm")


def test_delete_deployment_ignores_not_found():
    api = _FakeAppsApi(raises_on={"delete": ApiException(status=404)})
    k8s = _make_client(apps_api=api)
    k8s.delete_deployment("dep", "agent-farm")


def test_get_deployment_returns_resource_when_found():
    dep = V1Deployment(metadata=V1ObjectMeta(name="dep"))
    k8s = _make_client(apps_api=_FakeAppsApi(resource=dep))
    assert_that(k8s.get_deployment("dep", "agent-farm"), not_none())


def test_get_deployment_returns_none_when_not_found():
    api = _FakeAppsApi(raises_on={"read": ApiException(status=404)})
    k8s = _make_client(apps_api=api)
    assert_that(k8s.get_deployment("dep", "agent-farm"), none())


def test_list_services_returns_items():
    svc = V1Service(metadata=V1ObjectMeta(name="svc"))
    k8s = _make_client(core_api=_FakeCoreApi(resource=svc))
    items = k8s.list_services("agent-farm", label_selector="agent-id=123")
    assert_that(len(items), equal_to(1))
    assert_that(items[0].metadata.name, equal_to("svc"))


def test_incluster_apiserver_none_off_cluster(monkeypatch):
    monkeypatch.delenv("KUBERNETES_SERVICE_HOST", raising=False)
    assert_that(KubernetesClient._incluster_apiserver(), none())


def test_incluster_apiserver_requires_token_file(monkeypatch, tmp_path):
    monkeypatch.setenv("KUBERNETES_SERVICE_HOST", "10.0.0.1")
    monkeypatch.setattr(k8s_client_module, "_SERVICE_ACCOUNT_TOKEN_PATH", str(tmp_path / "missing"))
    assert_that(KubernetesClient._incluster_apiserver(), none())


def test_incluster_apiserver_builds_url(monkeypatch, tmp_path):
    token = tmp_path / "token"
    token.write_text("x")
    monkeypatch.setenv("KUBERNETES_SERVICE_HOST", "10.0.0.1")
    monkeypatch.setenv("KUBERNETES_SERVICE_PORT_HTTPS", "443")
    monkeypatch.setattr(k8s_client_module, "_SERVICE_ACCOUNT_TOKEN_PATH", str(token))
    assert_that(KubernetesClient._incluster_apiserver(), equal_to("https://10.0.0.1:443"))


def test_resolve_kubeconfig_unchanged_off_cluster(monkeypatch, tmp_path):
    monkeypatch.delenv("KUBERNETES_SERVICE_HOST", raising=False)
    kubeconfig = tmp_path / "kubeconfig"
    kubeconfig.write_text(yaml.safe_dump({"clusters": [{"cluster": {"server": "https://127.0.0.1:6443"}}]}))
    assert_that(KubernetesClient._resolve_kubeconfig(str(kubeconfig)), equal_to(str(kubeconfig)))


def test_resolve_kubeconfig_rewrites_server_in_cluster(monkeypatch, tmp_path):
    token = tmp_path / "token"
    token.write_text("x")
    monkeypatch.setenv("KUBERNETES_SERVICE_HOST", "10.0.0.1")
    monkeypatch.setenv("KUBERNETES_SERVICE_PORT", "443")
    monkeypatch.setattr(k8s_client_module, "_SERVICE_ACCOUNT_TOKEN_PATH", str(token))
    kubeconfig = tmp_path / "kubeconfig"
    kubeconfig.write_text(
        yaml.safe_dump({"clusters": [{"name": "k3s", "cluster": {"server": "https://127.0.0.1:6443"}}]})
    )

    out = KubernetesClient._resolve_kubeconfig(str(kubeconfig))

    assert out != str(kubeconfig)
    with open(out) as f:
        patched = yaml.safe_load(f)
    assert_that(patched["clusters"][0]["cluster"]["server"], equal_to("https://10.0.0.1:443"))


# --- read_pod_logs ---


def test_read_pod_logs_returns_text_when_pod_exists():
    pod = _running_pod()
    core = _FakeCoreApi(pods=[pod], log_text="line1\nline2\n")
    k8s = _make_client(core_api=core)

    with when("I read pod logs for an existing deployment"):
        result = k8s.read_pod_logs("agent-abc", "agent-farm")

        with then("the log text is returned"):
            assert_that(result, equal_to("line1\nline2\n"))


def test_read_pod_logs_returns_none_when_no_pod():
    core = _FakeCoreApi(pods=[])
    k8s = _make_client(core_api=core)

    with when("I read pod logs for a deployment with no running pod"):
        result = k8s.read_pod_logs("agent-abc", "agent-farm")

        with then("None is returned"):
            assert_that(result, none())


def test_read_pod_logs_returns_none_on_404():
    pod = _running_pod()
    core = _FakeCoreApi(pods=[pod], raises_on={"read_log": ApiException(status=404)})
    k8s = _make_client(core_api=core)

    with when("the pod disappears between lookup and log read"):
        result = k8s.read_pod_logs("agent-abc", "agent-farm")

        with then("None is returned instead of raising"):
            assert_that(result, none())


# --- stream_pod_logs ---


def test_stream_pod_logs_yields_lines():
    pod = _running_pod()
    core = _FakeCoreApi(pods=[pod], log_text="alpha\nbeta\ngamma\n")
    k8s = _make_client(core_api=core)

    with when("I stream pod logs for a running deployment"):
        lines = list(k8s.stream_pod_logs("agent-abc", "agent-farm"))

        with then("each log line is yielded"):
            assert_that(lines, equal_to(["alpha", "beta", "gamma"]))


def test_stream_pod_logs_returns_empty_when_no_pod():
    core = _FakeCoreApi(pods=[])
    k8s = _make_client(core_api=core)

    with when("I stream pod logs for a deployment with no running pod"):
        lines = list(k8s.stream_pod_logs("agent-abc", "agent-farm"))

        with then("no lines are yielded"):
            assert_that(lines, equal_to([]))


def test_create_service_returns_created_resource():
    from kubernetes.client import V1Service

    manifest = V1Service(metadata=V1ObjectMeta(name="agent-x"))
    k8s = _make_client(core_api=_FakeCoreApi())
    result = k8s.create_service("agent-farm", manifest)
    assert_that(result.metadata.name, equal_to("agent-x"))


def test_create_service_refreshes_labels_on_conflict():
    """A restart must propagate new monitoring labels (org-name, component)
    onto the pre-existing Service instead of silently keeping stale ones."""
    from kubernetes.client import V1Service

    existing = V1Service(metadata=V1ObjectMeta(name="agent-x", labels={"app": "agent-x"}))
    core = _FakeCoreApi(resource=existing, raises_on={"create": ApiException(status=409)})
    k8s = _make_client(core_api=core)
    desired_labels = {"app": "agent-x", "org-name": "acme", "org-id": "o1"}
    manifest = V1Service(metadata=V1ObjectMeta(name="agent-x", labels=desired_labels))

    result = k8s.create_service("agent-farm", manifest)

    name, namespace, body = core.patched_service
    assert_that(name, equal_to("agent-x"))
    assert_that(namespace, equal_to("agent-farm"))
    assert_that(body, equal_to([{"op": "add", "path": "/metadata/labels", "value": desired_labels}]))
    assert_that(result, equal_to(existing))


def test_create_service_replaces_ports_on_conflict():
    """A Service created before Teams became runtime-owned must gain the
    webhook port on restart, and lose it when the Connection is disabled."""
    from kubernetes.client import V1Service, V1ServicePort, V1ServiceSpec

    existing = V1Service(metadata=V1ObjectMeta(name="agent-x", labels={"app": "agent-x"}))
    core = _FakeCoreApi(resource=existing, raises_on={"create": ApiException(status=409)})
    k8s = _make_client(core_api=core)
    manifest = V1Service(
        metadata=V1ObjectMeta(name="agent-x", labels={"app": "agent-x"}),
        spec=V1ServiceSpec(
            ports=[
                V1ServicePort(port=80, target_port=8080, name="gateway"),
                V1ServicePort(port=3978, target_port=3978, name="webhook"),
            ]
        ),
    )

    k8s.create_service("agent-farm", manifest)

    _, _, body = core.patched_service
    assert_that(
        body[1],
        equal_to(
            {
                "op": "replace",
                "path": "/spec/ports",
                "value": [
                    {"name": "gateway", "port": 80, "targetPort": 8080},
                    {"name": "webhook", "port": 3978, "targetPort": 3978},
                ],
            }
        ),
    )


def test_create_service_propagates_non_conflict_errors():
    from kubernetes.client import V1Service

    core = _FakeCoreApi(raises_on={"create": ApiException(status=500)})
    k8s = _make_client(core_api=core)
    assert_that(
        calling(k8s.create_service).with_args("agent-farm", V1Service(metadata=V1ObjectMeta(name="agent-x"))),
        raises(ApiException),
    )


def _diagnostic_pod(created, *, deleting=False, phase="Running"):
    termination = SimpleNamespace(reason="Error", exit_code=1, finished_at=created + timedelta(minutes=2))
    container = SimpleNamespace(
        name="agent",
        restart_count=21,
        ready=False,
        state=SimpleNamespace(waiting=SimpleNamespace(reason="CrashLoopBackOff"), terminated=None),
        last_state=SimpleNamespace(terminated=termination),
    )
    return SimpleNamespace(
        metadata=SimpleNamespace(
            name="crashing-pod", creation_timestamp=created, deletion_timestamp=created if deleting else None
        ),
        status=SimpleNamespace(phase=phase, container_statuses=[container]),
    )


def test_runtime_diagnostics_reads_failed_pod_and_previous_container_evidence():
    created = datetime(2026, 9, 17, 12, tzinfo=UTC)

    class LogsApi(_FakeCoreApi):
        def read_namespaced_pod_log(self, pod_name, namespace, **kwargs):
            return _FakeLogResponse(
                "2026-09-17T12:02:00Z Legacy workspace setup state requires migration"
                if kwargs["previous"]
                else "Starting"
            )

    core = LogsApi(pods=[_diagnostic_pod(created, phase="Failed")])
    with when("a failed pod retains its last container logs"):
        result = _make_client(core_api=core).get_runtime_diagnostics("agent-id", "agent-farm")
    with then("the cause and termination are available even though the pod is not Running"):
        assert_that(result["restart_count"], equal_to(21))
        assert_that(result["exit_code"], equal_to(1))
        assert_that(result["finished_at"], equal_to(created + timedelta(minutes=2)))
        assert_that(
            result["previous_logs"], equal_to(["2026-09-17T12:02:00Z Legacy workspace setup state requires migration"])
        )
        assert_that(result["current_logs"], equal_to(["Starting"]))


def test_runtime_diagnostics_can_skip_the_logs_and_keep_the_rest():
    created = datetime(2026, 9, 17, 12, tzinfo=UTC)
    log_reads = []

    class LogsApi(_FakeCoreApi):
        def read_namespaced_pod_log(self, pod_name, namespace, **kwargs):
            log_reads.append(kwargs)
            return _FakeLogResponse("a line that must not be read")

    core = LogsApi(pods=[_diagnostic_pod(created, phase="Failed")])
    with when("the caller is outside the log boundary and asks for no logs"):
        result = _make_client(core_api=core).get_runtime_diagnostics("agent-id", "agent-farm", include_logs=False)
    with then("no log is read at all, and restarts and the reason the last one ended are still there"):
        assert_that(log_reads, equal_to([]))
        assert_that(result["restart_count"], equal_to(21))
        assert_that(result["termination_reason"], equal_to("Error"))
        assert_that("current_logs" in result or "previous_logs" in result, equal_to(False))
        assert_that(result.get("current_logs_available", False), equal_to(False))


def test_runtime_diagnostics_decodes_log_text_into_separate_lines():
    """The evidence is only readable if it survives as lines.

    A preloaded response hands back the repr of the response bytes, so the whole
    log arrives as one `b"...\n..."` string and the cause is buried in escapes.
    """
    core = _FakeCoreApi(
        pods=[_diagnostic_pod(datetime.now(UTC))],
        log_text="openclaw 0.7.0 starting\nERROR Legacy workspace setup state requires migration\n",
    )
    result = _make_client(core_api=core).get_runtime_diagnostics("agent-id", "agent-farm")
    assert_that(
        result["current_logs"],
        equal_to(["openclaw 0.7.0 starting", "ERROR Legacy workspace setup state requires migration"]),
    )


def test_runtime_diagnostics_ignores_deleting_pods_and_uses_newest_pod():
    created = datetime(2026, 9, 17, tzinfo=UTC)
    core = _FakeCoreApi(
        pods=[
            _diagnostic_pod(created),
            _diagnostic_pod(created + timedelta(hours=2), deleting=True),
            _diagnostic_pod(created + timedelta(hours=1)),
        ]
    )
    result = _make_client(core_api=core).get_runtime_diagnostics("agent-id", "agent-farm")
    assert_that(result["pod_created_at"], equal_to(created + timedelta(hours=1)))


def test_runtime_diagnostics_preserves_status_when_logs_are_unavailable():
    core = _FakeCoreApi(pods=[_diagnostic_pod(datetime.now(UTC))], raises_on={"read_log": ApiException(status=400)})
    result = _make_client(core_api=core).get_runtime_diagnostics("agent-id", "agent-farm")
    assert_that(result["waiting_reason"], equal_to("CrashLoopBackOff"))
    assert_that(result.get("previous_logs_available", False), equal_to(False))


def test_runtime_diagnostics_does_not_expose_arbitrary_cluster_reason():
    pod = _diagnostic_pod(datetime.now(UTC))
    pod.status.container_statuses[0].state.waiting.reason = "secret-cluster-detail"
    result = _make_client(core_api=_FakeCoreApi(pods=[pod])).get_runtime_diagnostics("agent-id", "agent-farm")
    assert_that(result["waiting_reason"], equal_to("Unknown"))


def test_runtime_diagnostics_missing_pod_is_not_healthy():
    result = _make_client().get_runtime_diagnostics("agent-id", "agent-farm")
    assert_that(result["available"], equal_to(False))


class _ScriptedLogApi(_FakeCoreApi):
    """Follow reads that replay one scripted response per call, recording the kwargs."""

    def __init__(self, responses):
        super().__init__(pods=[_running_pod()])
        self._responses = list(responses)
        self.log_calls: list[dict] = []

    def read_namespaced_pod_log(self, pod_name, namespace, **kwargs):
        self.log_calls.append(kwargs)
        return self._responses.pop(0)


class _StallingStreamResponse(_FakeStreamResponse):
    """Sends its lines, then goes quiet past the read timeout, as a silent pod does."""

    def __iter__(self):
        yield from self._lines
        raise ReadTimeoutError(cast(HTTPConnectionPool, None), "/log", "Read timed out.")


def test_stream_pod_logs_hands_back_control_when_idle_and_resumes_without_gaps():
    core = _ScriptedLogApi(
        [
            _StallingStreamResponse("2026-11-22T12:00:00.1Z one\n2026-11-22T12:00:00.12Z two\n"),
            # Resuming reads back a margin: the older and the already-seen lines come again.
            _FakeStreamResponse(
                "2026-11-22T12:00:00.1Z one\n2026-11-22T12:00:00.12Z two\n2026-11-22T12:00:00.2Z three\n"
            ),
        ]
    )
    k8s = _make_client(core_api=core)

    with when("I follow a pod that goes quiet between lines"):
        lines = list(k8s.stream_pod_logs("agent-abc", "agent-farm", tail_lines=5))

        with then("the idle interval comes through as None, and no line is lost or repeated"):
            assert_that(
                lines,
                equal_to(
                    [
                        "2026-11-22T12:00:00.1Z one",
                        "2026-11-22T12:00:00.12Z two",
                        None,
                        "2026-11-22T12:00:00.2Z three",
                    ]
                ),
            )
        with then("the first read honours tail_lines and the resume reads back from the last line seen"):
            first, resume = core.log_calls
            assert_that(first["tail_lines"], equal_to(5))
            assert_that("since_seconds" in first, equal_to(False))
            assert_that("tail_lines" in resume, equal_to(False))
            assert_that(resume["since_seconds"] >= 6, equal_to(True))
        with then("every follow read waits at most the idle interval for the next bytes"):
            for call in core.log_calls:
                assert_that(call["_request_timeout"], equal_to((5, k8s_client_module.LOG_STREAM_IDLE_SECONDS)))


def test_cluster_calls_get_a_default_timeout():
    with patch("kubernetes.client.ApiClient.call_api") as call_api:
        api_client = k8s_client_module._DefaultTimeoutApiClient()

        with when("a call sets no timeout of its own"):
            api_client.call_api("/api/v1/pods", "GET")

            with then("it gets the default (connect, read) timeout"):
                assert_that(call_api.call_args.kwargs["_request_timeout"], equal_to((5, 15)))

        with when("a call sets its own timeout"):
            api_client.call_api("/api/v1/pods", "GET", _request_timeout=10)

            with then("that timeout is kept"):
                assert_that(call_api.call_args.kwargs["_request_timeout"], equal_to(10))


def test_configured_client_uses_the_default_timeout_api_client():
    config = SimpleNamespace(k8s_kubeconfig_path=None, k8s_namespace="agent-farm")
    with patch("kubernetes.config.load_incluster_config"):
        k8s = KubernetesClient(cast(Config, config))

        with when("the client configures itself on first use"):
            core, apps, batch = k8s._core_v1, k8s._apps_v1, k8s._batch_v1

            with then("every API group shares the timeout-defaulting ApiClient"):
                for api in (core, apps, batch):
                    assert_that(isinstance(api.api_client, k8s_client_module._DefaultTimeoutApiClient), equal_to(True))


def _labelled_pod(app: str, *, created: datetime, ready: bool, deleting: bool = False):
    return SimpleNamespace(
        metadata=SimpleNamespace(
            labels={"app": app},
            creation_timestamp=created,
            deletion_timestamp=created if deleting else None,
        ),
        status=SimpleNamespace(
            phase="Running",
            conditions=[SimpleNamespace(type="Ready", status="True" if ready else "False")],
            container_statuses=[],
        ),
    )


class _SelectorCoreApi(_FakeCoreApi):
    """Answers set-based ``app in (...)`` selectors and records each one."""

    def __init__(self, pods):
        super().__init__(pods=pods)
        self.selectors: list[str] = []

    def list_namespaced_pod(self, namespace, label_selector="", **kwargs):
        self.selectors.append(label_selector)
        names = label_selector.removeprefix("app in (").removesuffix(")").split(",")
        return SimpleNamespace(items=[p for p in self._pods if p.metadata.labels["app"] in names])


def test_pods_readiness_reads_many_deployments_in_chunks():
    t0 = datetime(2026, 11, 22, tzinfo=UTC)
    names = [f"agent-{i:03d}" for i in range(60)]
    pods = [_labelled_pod(name, created=t0, ready=True) for name in names[:59]]
    # agent-000 is being replaced: the newer, not-yet-ready pod is the one that counts,
    # and a pod on its way out is ignored.
    pods += [
        _labelled_pod("agent-000", created=t0 + timedelta(minutes=1), ready=False),
        _labelled_pod("agent-000", created=t0 + timedelta(minutes=2), ready=True, deleting=True),
    ]
    core = _SelectorCoreApi(pods)
    k8s = _make_client(core_api=core)

    with when("I ask for the readiness of 60 Deployments, one without a pod"):
        readiness = k8s.get_pods_readiness(names, "agent-farm")

        with then("the cluster is read once per 50 names"):
            assert_that(len(core.selectors), equal_to(2))
            assert_that(all(s.startswith("app in (") for s in core.selectors), equal_to(True))
        with then("every name gets an answer from its newest live pod"):
            assert_that(len(readiness), equal_to(60))
            assert_that(readiness["agent-001"], equal_to(("ready", None)))
            assert_that(readiness["agent-000"], equal_to(("initializing", None)))
            assert_that(readiness["agent-059"], equal_to((None, None)))


def test_first_calls_from_several_threads_configure_the_client_once_and_all_see_every_api():
    config = SimpleNamespace(k8s_kubeconfig_path=None, k8s_namespace="agent-farm")
    loads = []

    def slow_load():
        loads.append(1)
        time.sleep(0.2)

    with (
        patch("kubernetes.config.load_incluster_config", side_effect=slow_load),
        patch("kubernetes.client.AppsV1Api"),
        patch("kubernetes.client.BatchV1Api"),
        patch("kubernetes.client.CoreV1Api"),
        patch("kubernetes.client.ApiClient"),
    ):
        k8s = KubernetesClient(cast(Config, config))
        with ThreadPoolExecutor(max_workers=8) as pool:
            apis = list(pool.map(lambda _: (k8s._apps_v1, k8s._batch_v1, k8s._core_v1), range(8)))

    assert_that(len(loads), equal_to(1))
    assert_that(all(api is not None for triple in apis for api in triple), equal_to(True))


def test_resize_pvc_patches_only_the_requested_storage():
    core = MagicMock()
    k8s = _make_client(core_api=core)

    k8s.resize_pvc("agent-x", "agent-farm", "20Gi")

    core.patch_namespaced_persistent_volume_claim.assert_called_once_with(
        "agent-x", "agent-farm", {"spec": {"resources": {"requests": {"storage": "20Gi"}}}}, _request_timeout=10
    )


def test_resize_pvc_propagates_a_refusal():
    core = MagicMock()
    core.patch_namespaced_persistent_volume_claim.side_effect = ApiException(status=403)
    k8s = _make_client(core_api=core)

    assert_that(calling(k8s.resize_pvc).with_args("agent-x", "agent-farm", "20Gi"), raises(ApiException))


def test_metadata_reads_by_name_time_out_and_answer_none_when_missing():
    core = MagicMock()
    core.read_namespaced_config_map.return_value = SimpleNamespace(metadata=V1ObjectMeta(name="agent-x"))
    core.read_namespaced_secret.side_effect = ApiException(status=404)
    k8s = _make_client(core_api=core)

    with when("a ConfigMap that exists and a Secret that does not are read by name"):
        config_map = k8s.get_config_map_metadata("agent-x", "agent-farm")
        secret = k8s.get_secret_metadata("agent-x", "agent-farm")

    with then("the ConfigMap's metadata comes back, the Secret is None, and both reads had a timeout"):
        assert_that(config_map.name if config_map else None, equal_to("agent-x"))
        assert_that(secret, none())
        for read in (core.read_namespaced_config_map, core.read_namespaced_secret):
            assert_that(read.call_args.kwargs["_request_timeout"], equal_to(10))


def test_metadata_reads_by_name_raise_any_other_error():
    core = MagicMock()
    core.read_namespaced_secret.side_effect = ApiException(status=403)
    k8s = _make_client(core_api=core)
    assert_that(calling(k8s.get_secret_metadata).with_args("agent-x", "agent-farm"), raises(ApiException))


def test_a_delete_by_uid_sends_the_uid_as_a_precondition_and_answers_whether_it_deleted():
    apps, core = MagicMock(), MagicMock()
    core.delete_namespaced_persistent_volume_claim.side_effect = ApiException(status=404)
    k8s = _make_client(apps_api=apps, core_api=core)

    with when("a Deployment that exists and a claim already gone are deleted by uid"):
        deployment = k8s.delete_if_uid("deployment", "agent-x", "agent-farm", "uid-1")
        claim = k8s.delete_if_uid("persistentvolumeclaim", "agent-x", "agent-farm", "uid-2")

    with then("each delete carried its uid and a timeout, and only the Deployment counts as deleted"):
        assert_that(deployment, equal_to(True))
        assert_that(claim, equal_to(False))
        for delete, uid in (
            (apps.delete_namespaced_deployment, "uid-1"),
            (core.delete_namespaced_persistent_volume_claim, "uid-2"),
        ):
            assert_that(delete.call_args.args, equal_to(("agent-x", "agent-farm")))
            assert_that(delete.call_args.kwargs["body"].preconditions.uid, equal_to(uid))
            assert_that(delete.call_args.kwargs["_request_timeout"], equal_to(10))


def test_a_delete_by_uid_raises_when_the_object_was_made_again():
    core = MagicMock()
    core.delete_namespaced_secret.side_effect = ApiException(status=409)
    k8s = _make_client(core_api=core)
    assert_that(
        calling(k8s.delete_if_uid).with_args("secret", "agent-x", "agent-farm", "old-uid"), raises(ApiException)
    )
