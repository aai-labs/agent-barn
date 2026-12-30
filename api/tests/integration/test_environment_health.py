"""Integration tests for the environment health page (AF-266).

A Platform Administrator reads the namespace's health without an Active Organization, so the
scenarios seed more than one Organization. The cluster and Prometheus are mocks that answer
what each scenario says; the rules for reading their objects are covered field by field in
`tests/unit/test_environment_health_cluster.py`.
"""

import json
import threading
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4, uuid7

import pytest
from fastapi import status
from hamcrest import (
    assert_that,
    contains_exactly,
    contains_inanyorder,
    equal_to,
    has_entries,
    has_item,
    has_items,
    none,
    not_none,
)
from injector import Module
from kubernetes.client import (
    CoreV1Event,
    V1ContainerState,
    V1ContainerStateWaiting,
    V1ContainerStatus,
    V1CronJob,
    V1CronJobSpec,
    V1CronJobStatus,
    V1Deployment,
    V1DeploymentCondition,
    V1DeploymentSpec,
    V1DeploymentStatus,
    V1Job,
    V1JobCondition,
    V1JobStatus,
    V1JobTemplateSpec,
    V1LabelSelector,
    V1ObjectMeta,
    V1ObjectReference,
    V1OwnerReference,
    V1PersistentVolumeClaim,
    V1PersistentVolumeClaimSpec,
    V1PersistentVolumeClaimStatus,
    V1PersistentVolumeClaimVolumeSource,
    V1Pod,
    V1PodCondition,
    V1PodSpec,
    V1PodStatus,
    V1PodTemplateSpec,
    V1ResourceQuota,
    V1ResourceQuotaStatus,
    V1Service,
    V1Volume,
    V1VolumeResourceRequirements,
)
from kubernetes.client.exceptions import ApiException
from kubernetes.config import ConfigException
from sqlmodel import Session

from api.domains.agents.leftover_repository import AgentLeftoverReportRepository
from api.domains.agents.models import (
    Agent,
    AgentRestorePoint,
    AgentStatus,
    RestorePointArchiveFormat,
    RestorePointOrigin,
    RestorePointStatus,
    RestorePointStorage,
)
from api.domains.agents.repository import AgentRepository
from api.domains.conversations.models import MessageDirection
from api.domains.environment_health import cluster, history
from api.domains.environment_health.models import VolumeUsageLevel, VolumeUsageSource
from api.domains.environment_health.service import EnvironmentHealthService
from api.domains.restore_points.repository import RestorePointRepository
from api.infrastructure.kubernetes.client import KubernetesClient
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.infrastructure.prometheus.client import PrometheusClient, PrometheusError, PrometheusSample
from api.infrastructure.s3.provisioner import GarageDiskSpace, GarageProvisioner
from api.tests.core.givenpy import given, then, when
from api.tests.core.modules import create_test_client, prepare_api_server, prepare_injector, set_env_variable
from api.tests.steps.agent import TEST_ENCRYPTION_KEY, MockK8sModule, MockLiteLLMModule, there_is_an_agent
from api.tests.steps.conversation import there_is_a_recorded_message
from api.tests.steps.cost import cost_records_are_clean, there_are_cost_records
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.organization import there_is_an_organization_with_user_and_access_token
from api.tests.steps.resource_usage import MockPrometheusModule, prometheus_is_not_configured
from api.tests.steps.template import there_is_a_template
from api.tests.steps.user import there_is_a_user, there_is_an_access_token_for_user

_URL = "/api/v1/platform/environment-health"
_GiB = 1024**3


class _FakeGarage(GarageProvisioner):
    """Garage's admin API, answering only for its free space."""

    def __init__(self, disk: GarageDiskSpace | Exception) -> None:
        self.disk = disk
        self.reads = 0

    def disk_space(self) -> GarageDiskSpace:
        self.reads += 1
        if isinstance(self.disk, Exception):
            raise self.disk
        return self.disk


class _GarageModule(Module):
    def __init__(self, garage: GarageProvisioner) -> None:
        self.garage = garage

    def configure(self, binder) -> None:
        binder.bind(GarageProvisioner, to=self.garage)


def _base_given(
    garage: _FakeGarage | GarageDiskSpace | Exception | None = None,
    storage: str = "pvc",
    kubelet_stats: bool = True,
    **env: str,
) -> list:
    """The scenario's API. With `garage`, Garage is configured and its admin API answers with it."""
    modules: list[Module] = [MockK8sModule(), MockLiteLLMModule(), MockPrometheusModule()]
    variables = {
        "AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY,
        "LITELLM_BASE_URL": "http://litellm:4000",
        "LITELLM_SECRET_NAME": "litellm",
        "AGENT_DEFAULT_MODEL": "litellm/openrouter/gpt-5-mini",
        "SKIP_SLACK_TOKEN_VALIDATION": "true",
        "KUBELET_STATS_ENABLED": str(kubelet_stats).lower(),
        "RESTORE_POINT_STORAGE": storage,
    }
    if garage is not None:
        modules.append(_GarageModule(garage if isinstance(garage, _FakeGarage) else _FakeGarage(garage)))
        variables |= {
            "ARTIFACT_PROVISIONER_URL": "http://garage:3903",
            "ARTIFACT_S3_ENDPOINT_URL": "http://garage:3900",
            "RESTORE_POINT_GARAGE_MIN_FREE_BYTES": str(20 * _GiB),
        }
    return [
        set_env_variable(variables | env),
        prepare_injector(modules=modules),
        prepare_api_server(),
        create_test_client(),
        database_repo_is_ready(),
        database_is_clean(),
    ]


_BASE_GIVEN = _base_given()


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _platform_admin(email: str):
    """A Platform Administrator with no Membership, whose token lands last in context."""
    admin_id = uuid7()

    def step(context):
        original_organization = getattr(context, "organization", None)
        context.organization = None
        there_is_a_user(id=admin_id, email=email, is_platform_admin=True)(context)
        context.organization = original_organization
        there_is_an_access_token_for_user(user_id=admin_id)(context)

    return [step]


def _two_organizations(first_email: str, second_email: str):
    """Acme with a running "Ada" and Globex with a stopped "Cy", as context.ada / context.cy."""

    def step(context):
        there_is_an_organization_with_user_and_access_token(email=first_email)(context)
        there_is_a_template()(context)
        there_is_an_agent(name="Ada", status=AgentStatus.RUNNING)(context)
        context.acme, context.ada = context.organization, context.agent
        context.organization = None
        there_is_an_organization_with_user_and_access_token(email=second_email)(context)
        there_is_a_template()(context)
        there_is_an_agent(name="Cy", status=AgentStatus.STOPPED)(context)
        context.globex, context.cy = context.organization, context.agent
        context.organization = context.acme

    return step


def _cluster(context) -> Any:
    """The scenario's mock cluster, which the type checker cannot see through."""
    return context.injector.get(KubernetesClient)


def _prometheus(context) -> Any:
    return context.injector.get(PrometheusClient)


def _quiet_cluster(context) -> None:
    """A namespace that answers every read with nothing."""
    k8s = _cluster(context)
    for method in (
        "list_pods",
        "list_deployments",
        "list_stateful_sets",
        "list_replica_sets",
        "list_pvcs",
        "list_services",
        "list_cron_jobs",
        "list_namespace_jobs",
        "list_resource_quotas",
        "list_warning_events",
    ):
        getattr(k8s, method).return_value = []
        getattr(k8s, method).side_effect = None
    k8s.kubelet_stats_summary.return_value = {"pods": []}
    k8s.kubelet_stats_summary.side_effect = None


def _agent_labels(agent_id, org_label=None) -> dict[str, str]:
    return {"app": f"agent-{agent_id}", "org-id": org_label or str(uuid4()), "agentbarn.io/component": "agent"}


def _claim(name: str, size: str, labels: dict[str, str] | None = None) -> V1PersistentVolumeClaim:
    return V1PersistentVolumeClaim(
        metadata=V1ObjectMeta(name=name, labels=labels),
        spec=V1PersistentVolumeClaimSpec(resources=V1VolumeResourceRequirements(requests={"storage": size})),
        status=V1PersistentVolumeClaimStatus(phase="Bound"),
    )


def _pod(name: str, labels: dict[str, str] | None = None, *, ready: bool = True, waiting: str | None = None) -> V1Pod:
    return V1Pod(
        metadata=V1ObjectMeta(name=name, labels=labels, creation_timestamp=datetime.now(UTC) - timedelta(hours=1)),
        status=V1PodStatus(
            phase="Running",
            conditions=[V1PodCondition(type="Ready", status="True" if ready else "False")],
            container_statuses=[
                V1ContainerStatus(
                    name="agent",
                    image="x",
                    image_id="",
                    ready=ready,
                    restart_count=4 if waiting else 0,
                    state=V1ContainerState(waiting=V1ContainerStateWaiting(reason=waiting)) if waiting else None,
                )
            ],
        ),
    )


def _deployment(name: str, ready: int) -> V1Deployment:
    return V1Deployment(
        metadata=V1ObjectMeta(name=name),
        spec=V1DeploymentSpec(replicas=1, selector=V1LabelSelector(), template=V1PodTemplateSpec()),
        status=V1DeploymentStatus(ready_replicas=ready),
    )


def _forbidden() -> ApiException:
    return ApiException(status=403, reason="Forbidden")


def response_text(body) -> str:
    return json.dumps(body)


_SECTIONS = ("status", "agents", "workloads", "storage")


def _get(context, section: str = ""):
    """The overview, or one of the page's other parts."""
    return context.client.get(f"{_URL}/{section}".rstrip("/"), headers=_auth(context.access_token))


def _every_part(context) -> dict:
    """What an administrator who opens every part of the page is shown, the overview's level included."""
    sections = [_get(context, section).json() for section in _SECTIONS]
    overview = _get(context).json()
    # A source one part could not read stays unread, whichever part read it too.
    sources: dict[str, dict] = {}
    for row in (row for part in (*sections, overview) for row in part["sources"]):
        if sources.get(row["source"], {}).get("state", "available") == "available":
            sources[row["source"]] = row
    totals = {name: count for part in sections for name, count in part.get("totals", {}).items()}
    merged = {name: value for part in (*sections, overview) for name, value in part.items()}
    return {**merged, "sources": list(sources.values()), "totals": totals}


def _sources(body) -> dict[str, str]:
    return {row["source"]: row["state"] for row in body["sources"]}


# --- authorization -------------------------------------------------------


def test_environment_health_requires_authentication():
    with given(_BASE_GIVEN) as context:
        for url in (_URL, *(f"{_URL}/{section}" for section in _SECTIONS)):
            assert_that(context.client.get(url).status_code, equal_to(status.HTTP_401_UNAUTHORIZED), url)


def test_an_organization_owner_is_refused_and_the_cluster_is_never_asked():
    with given(
        [*_BASE_GIVEN, there_is_an_organization_with_user_and_access_token(email="env-owner@example.com")]
    ) as context:
        _quiet_cluster(context)

        for section in ("", *_SECTIONS):
            assert_that(_get(context, section).status_code, equal_to(status.HTTP_403_FORBIDDEN), section)
        _cluster(context).list_pods.assert_not_called()
        _prometheus(context).query.assert_not_called()


# --- the whole page ------------------------------------------------------


def test_the_page_names_agents_from_the_database_across_organizations():
    with given(
        [
            *_base_given(GarageDiskSpace(available=400 * _GiB, total=500 * _GiB)),
            _two_organizations("env-a@example.com", "env-b@example.com"),
            *_platform_admin("env-admin@example.com"),
        ]
    ) as context:
        _quiet_cluster(context)
        ada, cy, gone = context.ada.id, context.cy.id, uuid4()
        k8s = _cluster(context)
        k8s.list_pods.return_value = [
            _pod("agentbarn-api-1"),
            _pod(
                f"agent-{ada}-1-a",
                _agent_labels(ada, org_label=str(context.globex.id)),
                ready=False,
                waiting="CrashLoopBackOff",
            ),
        ]
        k8s.list_deployments.return_value = [_deployment("agentbarn-api", 1), _deployment("litellm", 0)]
        k8s.list_pvcs.return_value = [
            _claim(f"agent-{ada}", "1Gi", _agent_labels(ada)),
            _claim(f"agent-{cy}", "1Gi", _agent_labels(cy)),
            _claim(f"agent-{gone}", "1Gi", _agent_labels(gone)),
            _claim("data-postgres-app-0", "10Gi"),
        ]

        def answer(promql: str, at):
            if "ALERTS" in promql:
                return [PrometheusSample({"alertname": "LiteLLMDown", "severity": "critical"}, 1.0)]
            return [PrometheusSample({"__name__": "agent_healthz_ok", "app": f"agent-{ada}"}, 0.0)]

        _prometheus(context).query.side_effect = answer

        with when("the platform admin asks"):
            response = _get(context)

        with then("every part is there, and the agent is filed under its own organization"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            body = _every_part(context)
            assert_that(body["level"], equal_to("critical"))
            assert_that(body["namespace"], equal_to("agent-farm"))
            assert_that(set(_sources(body).values()), equal_to({"available"}))
            assert_that([s["name"] for s in body["services"]], contains_exactly("litellm", "agentbarn-api"))
            assert_that([a["name"] for a in body["alerts"]], contains_exactly("LiteLLMDown"))

            [issue] = body["workloads"]["issues"]
            assert_that(issue["agent"], has_entries(agent_name="Ada", organization_id=str(context.acme.id)))
            [unhealthy] = body["unhealthy_runtimes"]
            assert_that(unhealthy["agent"]["agent_name"], equal_to("Ada"))
            assert_that(unhealthy["pod_ready"], equal_to(False))

            groups = {g["group"]: g["claims"] for g in body["volumes"]["groups"]}
            assert_that(
                groups,
                has_entries(active_agents=1, stopped_agents=1, orphaned=1, infrastructure=1, restore_points=0),
            )
            assert_that(body["volumes"]["total_requested_bytes"], equal_to(13 * _GiB))
            # A Bound orphan is listed with the leftover objects, not with the claims that need a look.
            assert_that(body["volumes"]["attention"], equal_to([]))


def test_a_failed_agent_shows_its_quota_detail():
    with given(
        [
            *_BASE_GIVEN,
            _two_organizations("env-c@example.com", "env-d@example.com"),
            *_platform_admin("env-admin-failed@example.com"),
        ]
    ) as context:
        _quiet_cluster(context)
        repository = context.injector.get(AgentRepository)
        agent = repository.get_by_id(context.cy.id)
        assert agent is not None
        agent.status = AgentStatus.ERROR
        agent.last_error_code = "QUOTA_EXHAUSTED"
        agent.last_error_detail = "requests.storage: requested 1Gi, used 30Gi, limit 30Gi"
        agent.last_error = "raw text from the cluster with a token=abc"
        repository.delegate.save(agent)

        body = _every_part(context)

        [failed] = body["failed_agents"]
        assert_that(failed["agent"], has_entries(agent_name="Cy", organization_name=context.globex.name))
        assert_that(failed["code"], equal_to("QUOTA_EXHAUSTED"))
        assert_that(failed["detail"], equal_to("requests.storage: requested 1Gi, used 30Gi, limit 30Gi"))
        assert "token=abc" not in str(body)


def test_a_warning_event_is_explained_and_its_message_is_not_carried():
    with given(
        [
            *_BASE_GIVEN,
            _two_organizations("env-e@example.com", "env-f@example.com"),
            *_platform_admin("env-admin-events@example.com"),
        ]
    ) as context:
        _quiet_cluster(context)
        _cluster(context).list_warning_events.return_value = [
            CoreV1Event(
                metadata=V1ObjectMeta(name="x.1"),
                involved_object=V1ObjectReference(kind="Pod", name=f"agent-{context.ada.id}-1-a"),
                reason="FailedMount",
                message='MountVolume.SetUp failed for volume "creds" : secret "discord-bot-token" not found',
                type="Warning",
                count=3,
                last_timestamp=datetime.now(UTC) - timedelta(minutes=2),
            )
        ]

        body = _every_part(context)

        assert_that(body["level"], equal_to("warning"))
        [event] = body["events"]
        assert_that(event["reason"], equal_to("FailedMount"))
        assert_that(event["agent"]["agent_name"], equal_to("Ada"))
        assert_that(event["count"], equal_to(3))
        assert "discord-bot-token" not in str(body)


# --- one part at a time --------------------------------------------------


_CLUSTER_READS = {
    "list_pods",
    "list_deployments",
    "list_stateful_sets",
    "list_replica_sets",
    "list_pvcs",
    "list_services",
    "list_cron_jobs",
    "list_namespace_jobs",
    "list_resource_quotas",
    "list_warning_events",
}


@pytest.mark.parametrize(
    ("section", "expected", "slow_queries"),
    [
        ("", _CLUSTER_READS - {"list_cron_jobs", "list_namespace_jobs", "list_warning_events"}, {"peaks"}),
        ("status", _CLUSTER_READS, {"peaks", "restarts"}),
        ("agents", {"list_pods", "list_pvcs"}, set()),
        (
            "workloads",
            _CLUSTER_READS - {"list_pvcs", "list_services", "list_resource_quotas"},
            {"restarts"},
        ),
        # Deployments and Services only find the objects deleted Agents left behind.
        ("storage", {"list_pods", "list_pvcs", "list_deployments", "list_services"}, {"last_volumes"}),
    ],
)
def test_each_part_reads_only_what_it_shows(section, expected, slow_queries):
    with given([*_BASE_GIVEN, *_platform_admin(f"env-admin-part-{section or 'overview'}@example.com")]) as context:
        _quiet_cluster(context)
        k8s = _cluster(context)
        for method in _CLUSTER_READS:
            getattr(k8s, method).reset_mock()
        asked: list[str] = []
        _prometheus(context).query.side_effect = lambda promql, at: asked.append(promql) or []

        response = _get(context, section)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        assert_that({method for method in _CLUSTER_READS if getattr(k8s, method).called}, equal_to(expected))
        marks = {
            "peaks": "max_over_time((",
            "restarts": "kube_pod_container_status_restarts_total",
            "last_volumes": "last_over_time",
        }
        assert_that({name for name, mark in marks.items() if any(mark in q for q in asked)}, equal_to(slow_queries))


def test_the_overview_says_which_parts_need_a_look():
    with given([*_BASE_GIVEN, *_platform_admin("env-admin-attention@example.com")]) as context:
        _quiet_cluster(context)
        assert_that(_get(context, "status").json(), has_entries(level="ok", attention=[]))

        claim = _claim("lost-volume", "1Gi")
        claim.status.phase = "Lost"
        _cluster(context).list_pvcs.return_value = [claim]
        _cluster(context).list_pods.return_value = [_pod("worker-1", ready=False, waiting="CrashLoopBackOff")]

        assert_that(_get(context, "status").json(), has_entries(level="warning", attention=["workloads", "storage"]))


# --- capacity ------------------------------------------------------------


def test_without_the_quota_the_entered_ceilings_are_compared_with_the_claims_and_pods():
    with given([*_BASE_GIVEN, *_platform_admin("env-admin-entered@example.com")]) as context:
        _quiet_cluster(context)
        k8s = _cluster(context)
        k8s.list_resource_quotas.side_effect = _forbidden()
        k8s.list_pvcs.return_value = [_claim(f"agent-{uuid4()}", "1Gi") for _ in range(28)]
        k8s.list_pods.return_value = [_pod(f"p-{n}") for n in range(5)]
        context.client.put(
            "/api/v1/platform/resource-limits",
            json={"requests_storage_bytes": 30 * _GiB, "pods": 50},
            headers=_auth(context.access_token),
        )

        body = _every_part(context)

        assert_that(_sources(body)["resource_quotas"], equal_to("forbidden"))
        lines = {line["resource"]: line for line in body["capacity"]}
        assert_that(
            lines["requests.storage"],
            has_entries(source="entered", used=28 * _GiB, hard=30 * _GiB, level="critical"),
        )
        assert_that(lines["pods"], has_entries(used=5, hard=50, level="ok"))
        assert_that(lines["limits.memory"], has_entries(level="unknown"))
        assert_that(body["ceilings"], has_entries(requests_storage_bytes=30 * _GiB, pods=50))
        assert_that(body["level"], equal_to("critical"))


def test_volume_claims_and_services_are_counted_against_their_entered_ceilings():
    with given([*_BASE_GIVEN, *_platform_admin("env-admin-counts@example.com")]) as context:
        _quiet_cluster(context)
        k8s = _cluster(context)
        k8s.list_resource_quotas.side_effect = _forbidden()
        k8s.list_pvcs.return_value = [_claim(f"agent-{uuid4()}", "1Gi") for _ in range(60)]
        k8s.list_services.return_value = [V1Service(metadata=V1ObjectMeta(name=f"svc-{n}")) for n in range(8)]
        context.client.put(
            "/api/v1/platform/resource-limits",
            json={"persistentvolumeclaims": 60, "services": 40},
            headers=_auth(context.access_token),
        )

        body = _every_part(context)

        assert_that(_sources(body)["services"], equal_to("available"))
        lines = {line["resource"]: line for line in body["capacity"]}
        assert_that(
            lines["persistentvolumeclaims"],
            has_entries(source="entered", unit="count", used=60, hard=60, level="critical"),
        )
        assert_that(lines["services"], has_entries(used=8, hard=40, level="ok"))
        assert_that(body["ceilings"], has_entries(persistentvolumeclaims=60, services=40))


def test_a_spike_in_the_last_day_shows_beside_the_current_figure():
    with given([*_BASE_GIVEN, *_platform_admin("env-admin-peaks@example.com")]) as context:
        _quiet_cluster(context)
        k8s = _cluster(context)
        k8s.list_resource_quotas.side_effect = _forbidden()
        k8s.list_pods.return_value = [_pod(f"p-{n}") for n in range(5)]
        context.client.put(
            "/api/v1/platform/resource-limits",
            json={"limits_cpu_cores": 40, "pods": 50},
            headers=_auth(context.access_token),
        )

        def answer(promql: str, at):
            if promql.startswith("max_over_time(count("):
                return [PrometheusSample({}, 21.0)]
            if promql.startswith("max_over_time("):
                return [PrometheusSample({"kind": "limits", "resource": "cpu"}, 39.6)]
            if "kube_pod_container_resource" in promql:
                return [PrometheusSample({"kind": "limits", "resource": "cpu"}, 10.0)]
            return []

        _prometheus(context).query.side_effect = answer

        body = _every_part(context)

        lines = {line["resource"]: line for line in body["capacity"]}
        assert_that(lines["limits.cpu"], has_entries(used=10.0, peak=39.6, peak_ratio=0.99, level="warning"))
        assert_that(lines["pods"], has_entries(used=5, peak=21, level="ok"))
        assert_that(lines["requests.storage"], has_entries(peak=none()))
        assert_that(body["peak_window_hours"], equal_to(24))
        assert_that(body["level"], equal_to("warning"))


def test_peaks_that_cannot_be_read_leave_the_current_figures():
    with given([*_BASE_GIVEN, *_platform_admin("env-admin-peaks-down@example.com")]) as context:
        _quiet_cluster(context)
        _cluster(context).list_resource_quotas.side_effect = _forbidden()
        context.client.put(
            "/api/v1/platform/resource-limits", json={"limits_cpu_cores": 40}, headers=_auth(context.access_token)
        )

        def answer(promql: str, at):
            if promql.startswith("max_over_time("):
                raise PrometheusError("Prometheus request failed: ReadTimeout")
            if "kube_pod_container_resource" in promql:
                return [PrometheusSample({"kind": "limits", "resource": "cpu"}, 10.0)]
            return []

        _prometheus(context).query.side_effect = answer

        response = _get(context)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        lines = {line["resource"]: line for line in response.json()["capacity"]}
        assert_that(lines["limits.cpu"], has_entries(used=10.0, peak=none(), level="ok"))


def test_both_peaks_are_read_at_once():
    with given([*_BASE_GIVEN, *_platform_admin("env-admin-peaks-together@example.com")]) as context:
        _quiet_cluster(context)
        # Each peak query answers only once the other has started: one after the other, the
        # first waits out the barrier and both peaks are lost.
        barrier = threading.Barrier(2, timeout=5)

        def answer(promql: str, at):
            if not promql.startswith("max_over_time("):
                return []
            barrier.wait()
            if promql.startswith("max_over_time(count("):
                return [PrometheusSample({}, 21.0)]
            return [PrometheusSample({"kind": "limits", "resource": "cpu"}, 39.6)]

        _prometheus(context).query.side_effect = answer

        lines = {line["resource"]: line for line in _get(context).json()["capacity"]}

        assert_that(lines["pods"], has_entries(peak=21))
        assert_that(lines["limits.cpu"], has_entries(peak=39.6))


def _is_history(promql: str) -> bool:
    return promql.startswith("max_over_time(") or "kube_pod_container_status_restarts_total" in promql


def test_peaks_and_restart_history_are_reused_for_five_minutes_while_the_rest_stays_live(
    monkeypatch: pytest.MonkeyPatch,
):
    clock = {"now": 1000.0}
    monkeypatch.setattr(history, "monotonic", lambda: clock["now"])
    with given([*_BASE_GIVEN, *_platform_admin("env-admin-history@example.com")]) as context:
        _quiet_cluster(context)
        asked: list[str] = []
        peak = {"pods": 21.0}

        def answer(promql: str, at):
            asked.append(promql)
            return [PrometheusSample({}, peak["pods"])] if promql.startswith("max_over_time(count(") else []

        _prometheus(context).query.side_effect = answer

        def load() -> tuple[int, int, float]:
            """What the level asked Prometheus for, and the pods' peak the overview then shows."""
            asked.clear()
            _get(context, "status")
            slow = sum(_is_history(promql) for promql in asked)
            live = len(asked) - slow
            lines = {line["resource"]: line for line in _get(context).json()["capacity"]}
            return slow, live, lines["pods"]["peak"]

        with when("the page is loaded, and again inside five minutes"):
            first_slow, first_live, _ = load()
            peak["pods"] = 30.0
            clock["now"] += 299
            timed = _reads_timed(context)
            second = load()

        with then("only the live queries run again"):
            assert_that(first_slow, equal_to(3))
            assert_that(second, equal_to((0, first_live, 21.0)))

        with then("a reused answer is not timed as a read, which would hide how slow the real ones are"):
            again = _reads_timed(context)
            # Once for the level and once for the overview.
            assert_that(again["pods"] - timed["pods"], equal_to(2))
            for read in ("capacity_peaks", "restart_history"):
                assert_that(again[read] - timed[read], equal_to(0), read)

        with when("five minutes have passed"):
            clock["now"] += 2
            third = load()

        with then("the history is read again"):
            assert_that(third, equal_to((3, first_live, 30.0)))


def test_history_that_could_not_be_read_is_asked_for_again_on_the_next_load():
    with given([*_BASE_GIVEN, *_platform_admin("env-admin-history-down@example.com")]) as context:
        _quiet_cluster(context)

        def down(promql: str, at):
            if _is_history(promql):
                raise PrometheusError("Prometheus request failed: ReadTimeout")
            return []

        _prometheus(context).query.side_effect = down
        assert_that(_sources(_get(context, "status").json())["prometheus"], equal_to("unavailable"))

        _prometheus(context).query.side_effect = lambda promql, at: (
            [PrometheusSample({}, 21.0)] if promql.startswith("max_over_time(count(") else []
        )
        body = _get(context).json()

        assert_that(_sources(body)["prometheus"], equal_to("available"))
        assert_that({line["resource"]: line["peak"] for line in body["capacity"]}["pods"], equal_to(21))


def test_a_pod_oom_killed_through_the_week_is_listed_from_its_restart_history():
    with given([*_BASE_GIVEN, *_platform_admin("env-admin-restarts@example.com")]) as context:
        _quiet_cluster(context)
        _cluster(context).list_pods.return_value = [_pod("rabbitmq-0"), _pod("agentbarn-api-1")]

        def answer(promql: str, at):
            if "kube_pod_container_status_restarts_total" in promql:
                return [
                    PrometheusSample({"pod": "rabbitmq-0", "signal": "restarts"}, 15.0),
                    PrometheusSample({"pod": "rabbitmq-0", "signal": "oom_killed"}, 1.0),
                    PrometheusSample({"pod": "agentbarn-api-1", "signal": "restarts"}, 1.0),
                ]
            return []

        _prometheus(context).query.side_effect = answer

        body = _every_part(context)

        assert_that(body["restart_window_days"], equal_to(7))
        assert_that(
            body["workloads"]["issues"],
            contains_exactly(
                has_entries(pod_name="rabbitmq-0", restarts_in_window=15, oom_killed=True, repeatedly_restarting=True)
            ),
        )
        assert_that(body["level"], equal_to("warning"))


def test_without_restart_history_the_pods_are_still_judged_by_themselves():
    with given([*_BASE_GIVEN, *_platform_admin("env-admin-restarts-down@example.com")]) as context:
        _quiet_cluster(context)
        _cluster(context).list_pods.return_value = [_pod("worker-1", ready=False, waiting="CrashLoopBackOff")]

        def answer(promql: str, at):
            if "kube_pod_container_status_restarts_total" in promql:
                raise PrometheusError("Prometheus request failed: ReadTimeout")
            return []

        _prometheus(context).query.side_effect = answer

        body = _every_part(context)

        assert_that(_sources(body)["prometheus"], equal_to("unavailable"))
        assert_that(
            body["workloads"]["issues"],
            contains_exactly(has_entries(pod_name="worker-1", restarts_in_window=none(), oom_killed=False)),
        )


def _released(name: str, sha: str, rolled_out_at: datetime) -> V1Deployment:
    return V1Deployment(
        metadata=V1ObjectMeta(name=name),
        spec=V1DeploymentSpec(
            replicas=1,
            selector=V1LabelSelector(),
            template=V1PodTemplateSpec(metadata=V1ObjectMeta(annotations={"build-sha": sha})),
        ),
        status=V1DeploymentStatus(
            ready_replicas=1,
            conditions=[
                V1DeploymentCondition(
                    type="Progressing", status="True", reason="NewReplicaSetAvailable", last_update_time=rolled_out_at
                )
            ],
        ),
    )


def test_the_deployed_build_and_when_it_rolled_out_are_shown():
    with given([*_BASE_GIVEN, *_platform_admin("env-admin-deployed@example.com")]) as context:
        _quiet_cluster(context)
        six_days_ago = datetime(2026, 11, 6, 9, 30, tzinfo=UTC)
        sha = "7f306e1b4c2d9a8e5f60718293a4b5c6d7e8f901"
        _cluster(context).list_deployments.return_value = [
            _released("agentbarn-api", sha, six_days_ago),
            _released("agentbarn-ui", sha, six_days_ago),
        ]

        body = _every_part(context)

        assert_that(
            body["deployed"],
            has_entries(build_sha=sha, rolled_out_at="2026-11-06T09:30:00Z", mixed=False, behind=[]),
        )
        assert_that(body["services"], has_item(has_entries(name="agentbarn-ui", build_sha=sha, rollout="complete")))
        assert_that(body["level"], equal_to("ok"))


def test_services_left_on_an_older_build_are_a_warning():
    with given([*_BASE_GIVEN, *_platform_admin("env-admin-mixed@example.com")]) as context:
        _quiet_cluster(context)
        now = datetime.now(UTC)
        _cluster(context).list_deployments.return_value = [
            _released("agentbarn-api", "7f306e1b", now - timedelta(hours=1)),
            _released("agentbarn-gateway", "0123abcd", now - timedelta(days=20)),
        ]

        body = _every_part(context)

        assert_that(body["deployed"], has_entries(build_sha="7f306e1b", mixed=True, behind=["agentbarn-gateway"]))
        assert_that(body["level"], equal_to("warning"))


def test_a_cron_job_whose_last_run_failed_is_listed_first_and_warns():
    with given([*_BASE_GIVEN, *_platform_admin("env-admin-cron@example.com")]) as context:
        _quiet_cluster(context)
        now = datetime.now(UTC)
        k8s = _cluster(context)
        k8s.list_cron_jobs.return_value = [
            V1CronJob(
                metadata=V1ObjectMeta(name=name, creation_timestamp=now - timedelta(days=30)),
                spec=V1CronJobSpec(schedule="2-59/5 * * * *", job_template=V1JobTemplateSpec()),
                status=V1CronJobStatus(
                    last_schedule_time=now - timedelta(minutes=1),
                    last_successful_time=now - timedelta(minutes=6),
                ),
            )
            for name in ("agentbarn-event-reconciler", "agentbarn-restore-point-schedule")
        ]
        k8s.list_namespace_jobs.return_value = [
            V1Job(
                metadata=V1ObjectMeta(
                    name="agentbarn-restore-point-schedule-29001",
                    creation_timestamp=now - timedelta(minutes=1),
                    owner_references=[
                        V1OwnerReference(
                            api_version="batch/v1", kind="CronJob", name="agentbarn-restore-point-schedule", uid="1"
                        )
                    ],
                ),
                status=V1JobStatus(conditions=[V1JobCondition(type="Failed", status="True", last_transition_time=now)]),
            )
        ]

        body = _every_part(context)

        assert_that(_sources(body), has_entries(cron_jobs="available", jobs="available"))
        assert_that(
            body["cron_jobs"],
            contains_exactly(
                has_entries(name="agentbarn-restore-point-schedule", state="failing", schedule="2-59/5 * * * *"),
                has_entries(name="agentbarn-event-reconciler", state="ok"),
            ),
        )
        assert_that(body["level"], equal_to("warning"))


def test_refused_cron_jobs_say_so_and_leave_the_rest():
    with given([*_BASE_GIVEN, *_platform_admin("env-admin-cron-refused@example.com")]) as context:
        _quiet_cluster(context)
        _cluster(context).list_cron_jobs.side_effect = _forbidden()

        body = _every_part(context)

        assert_that(_sources(body)["cron_jobs"], equal_to("forbidden"))
        assert_that(body["cron_jobs"], equal_to([]))
        assert_that(body["level"], equal_to("ok"))


def _left_behind(name: str, kind, labels: dict[str, str], age: timedelta):
    """A Deployment, Service or claim created `age` ago."""
    metadata = V1ObjectMeta(name=name, labels=labels, creation_timestamp=datetime.now(UTC) - age)
    if kind is V1PersistentVolumeClaim:
        claim = _claim(name, "1Gi", labels)
        claim.metadata = metadata
        return claim
    return kind(metadata=metadata)


def test_deleted_agents_objects_are_listed_with_what_the_last_leftover_report_found():
    with given(
        [
            *_BASE_GIVEN,
            there_is_an_organization_with_user_and_access_token(email="env-leftovers-owner@example.com"),
            *_platform_admin("env-admin-leftovers@example.com"),
        ]
    ) as context:
        _quiet_cluster(context)
        there_is_an_agent(name="Live", status=AgentStatus.RUNNING)(context)
        live = context.agent
        there_is_an_agent(name="Deleted")(context)
        deleted = context.agent
        # Only its ConfigMap and Secret are left, as with a Bot: the report found them.
        there_is_an_agent(name="Deleted Earlier")(context)
        bot = context.agent
        unknown = uuid4()
        with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
            for agent in (deleted, bot):
                row = session.get(Agent, agent.id)
                assert row is not None
                row.deleted_at = datetime.now(UTC) - timedelta(hours=1)
                session.add(row)
            session.commit()

        old = timedelta(hours=2)
        k8s = _cluster(context)
        k8s.list_deployments.return_value = [
            _left_behind(f"agent-{live.id}", V1Deployment, _agent_labels(live.id), old),
            _left_behind(f"agent-{deleted.id}", V1Deployment, _agent_labels(deleted.id), old),
        ]
        k8s.list_services.return_value = [
            _left_behind(f"agent-{deleted.id}", V1Service, _agent_labels(deleted.id), old)
        ]
        k8s.list_pvcs.return_value = [
            _left_behind(f"agent-{deleted.id}", V1PersistentVolumeClaim, _agent_labels(deleted.id), old),
            _left_behind(f"agent-{unknown}", V1PersistentVolumeClaim, _agent_labels(unknown), old),
        ]
        reported_at = datetime.now(UTC) - timedelta(hours=3)
        context.injector.get(AgentLeftoverReportRepository).save(
            "agent-farm",
            reported_at,
            [
                # Judged now as well: the newer verdict stands, and the report adds its ConfigMap.
                {"agent_id": str(deleted.id), "verdict": "too_new", "kinds": ["deployment", "config_map"]},
                # Its volume has gone since: only what the page may not list is taken from the report.
                {"agent_id": str(bot.id), "verdict": "leftover", "kinds": ["volume", "config_map", "secret"]},
                {"agent_id": str(uuid4()), "verdict": "bot_of_running_parent", "kinds": ["secret"]},
            ],
        )

        with when("the platform admin opens the storage part"):
            response = _get(context, "storage")

        with then("leftovers come first, then those without proof, and a live Agent is never one"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            body = response.json()
            assert_that(datetime.fromisoformat(body["leftovers"]["reported_at"]), equal_to(reported_at))
            leftovers = sorted(
                (row for row in body["leftovers"]["agents"] if row["verdict"] == "leftover"),
                key=lambda row: row["agent_id"],
            )
            expected = sorted(
                [
                    {
                        "agent_id": str(deleted.id),
                        "verdict": "leftover",
                        "kinds": ["deployment", "service", "volume", "config_map"],
                    },
                    {"agent_id": str(bot.id), "verdict": "leftover", "kinds": ["config_map", "secret"]},
                ],
                key=lambda row: row["agent_id"],
            )
            assert_that(leftovers, equal_to(expected))
            assert_that(
                body["leftovers"]["agents"][-1],
                equal_to({"agent_id": str(unknown), "verdict": "no_proof", "kinds": ["volume"]}),
            )
            assert_that(len(body["leftovers"]["agents"]), equal_to(3))
            assert_that(body["totals"]["leftovers"], equal_to(3))


def test_before_any_leftover_report_the_page_judges_what_it_lists():
    with given([*_BASE_GIVEN, *_platform_admin("env-admin-no-report@example.com")]) as context:
        _quiet_cluster(context)
        unknown, starting = uuid4(), uuid4()
        _cluster(context).list_services.return_value = [
            _left_behind(f"agent-{unknown}", V1Service, _agent_labels(unknown), timedelta(hours=2)),
            # Too new to judge: a start may still be making it.
            _left_behind(f"agent-{starting}", V1Service, _agent_labels(starting), timedelta(minutes=5)),
        ]

        body = _get(context, "storage").json()

        assert_that(
            body["leftovers"],
            equal_to(
                {
                    "reported_at": None,
                    "agents": [{"agent_id": str(unknown), "verdict": "no_proof", "kinds": ["service"]}],
                }
            ),
        )


def _backdate(context, agent, age: timedelta) -> None:
    with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
        row = session.get(Agent, agent.id)
        assert row is not None
        row.created_at = datetime.now(UTC) - age
        session.add(row)
        session.commit()


def _soft_delete(context, agent) -> None:
    with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
        row = session.get(Agent, agent.id)
        assert row is not None
        row.deleted_at = datetime.now(UTC)
        session.add(row)
        session.commit()


def _scheduled(context, agent, status: RestorePointStatus, age: timedelta, origin=RestorePointOrigin.SCHEDULED):
    context.injector.get(RestorePointRepository).save(
        AgentRestorePoint(
            agent_id=agent.id,
            status=status,
            origin=origin,
            agent_type=agent.agent_type,
            pvc_name=f"restore-point-{uuid4()}",
            config_manifest={},
            failure_reason="Job failed: token=abc" if status == RestorePointStatus.FAILED else None,
            created_at=datetime.now(UTC) - age,
        )
    )


def test_failing_and_overdue_scheduled_backups_are_counted_and_named_by_agent():
    with given(
        [
            *_BASE_GIVEN,
            _two_organizations("env-backups-1@example.com", "env-backups-2@example.com"),
            *_platform_admin("env-admin-backups@example.com"),
        ]
    ) as context:
        _quiet_cluster(context)
        ada, cy = context.ada, context.cy
        there_is_an_agent(name="Bo", status=AgentStatus.RUNNING)(context)
        bo = context.agent
        there_is_an_agent(name="Dee", status=AgentStatus.RUNNING)(context)
        there_is_an_agent(name="Eve", status=AgentStatus.RUNNING)(context)
        eve = context.agent
        for agent in (ada, bo, cy, eve):
            _backdate(context, agent, timedelta(days=3))
        # Ada's last good backup is two days old and the two tries since failed.
        _scheduled(context, ada, RestorePointStatus.READY, timedelta(days=2))
        _scheduled(context, ada, RestorePointStatus.FAILED, timedelta(hours=7))
        _scheduled(context, ada, RestorePointStatus.FAILED, timedelta(hours=1))
        # A failure from last week, and a manual capture, are not scheduled backups failing now.
        _scheduled(context, ada, RestorePointStatus.FAILED, timedelta(days=6))
        _scheduled(context, bo, RestorePointStatus.FAILED, timedelta(hours=2), origin=RestorePointOrigin.MANUAL)
        _scheduled(context, bo, RestorePointStatus.READY, timedelta(hours=1))
        # Eve's last good backup is two days old and nothing has been tried since.
        _scheduled(context, eve, RestorePointStatus.READY, timedelta(days=2))
        # Cy is stopped, so it is not backed up on a schedule; Dee is new and has not had its turn.
        # A failure before Cy was stopped is not a running Agent's backup failing.
        _scheduled(context, cy, RestorePointStatus.FAILED, timedelta(hours=3))
        # Fay failed and then backed up; Gus failed and was then deleted.
        there_is_an_agent(name="Fay", status=AgentStatus.RUNNING)(context)
        fay = context.agent
        there_is_an_agent(name="Gus", status=AgentStatus.RUNNING)(context)
        gus = context.agent
        for agent in (fay, gus):
            _backdate(context, agent, timedelta(days=3))
        _scheduled(context, fay, RestorePointStatus.FAILED, timedelta(hours=3))
        _scheduled(context, fay, RestorePointStatus.READY, timedelta(hours=1))
        _scheduled(context, gus, RestorePointStatus.READY, timedelta(hours=5))
        _scheduled(context, gus, RestorePointStatus.FAILED, timedelta(hours=2))
        _soft_delete(context, gus)
        # Hal failed twice, backed up, then failed again: one failure since it recovered.
        there_is_an_agent(name="Hal", status=AgentStatus.RUNNING)(context)
        hal = context.agent
        _backdate(context, hal, timedelta(days=3))
        _scheduled(context, hal, RestorePointStatus.FAILED, timedelta(hours=10))
        _scheduled(context, hal, RestorePointStatus.FAILED, timedelta(hours=9))
        _scheduled(context, hal, RestorePointStatus.READY, timedelta(hours=4))
        _scheduled(context, hal, RestorePointStatus.FAILED, timedelta(hours=1))

        body = _every_part(context)

        backups = body["backups"]
        # Ada is overdue too, but is counted and named once, as failing.
        assert_that(backups, has_entries(enabled=True, interval_minutes=360, failed_total=2, overdue_total=1))
        assert_that(
            backups["failed"],
            contains_exactly(
                has_entries(agent=has_entries(agent_name="Ada", organization_name=context.acme.name), failures=2),
                has_entries(agent=has_entries(agent_name="Hal"), failures=1),
            ),
        )
        assert_that(
            backups["overdue"],
            contains_exactly(has_entries(agent=has_entries(agent_name="Eve"), last_backup_at=not_none())),
        )
        assert_that("token=abc" not in response_text(body), equal_to(True))
        assert_that(body["level"], equal_to("warning"))


def test_a_bot_is_never_overdue_for_a_backup_but_its_parent_agent_is():
    with given(
        [
            *_BASE_GIVEN,
            _two_organizations("env-bot-backups-1@example.com", "env-bot-backups-2@example.com"),
            *_platform_admin("env-admin-bot-backups@example.com"),
        ]
    ) as context:
        _quiet_cluster(context)
        ada = context.ada
        there_is_an_agent(name="Eve", status=AgentStatus.RUNNING)(context)
        eve = context.agent
        there_is_an_agent(name="Ada's Bot", status=AgentStatus.RUNNING, parent_agent_id=ada.id, bot_slot=1)(context)
        adas_bot = context.agent
        there_is_an_agent(name="Eve's Bot", status=AgentStatus.RUNNING, parent_agent_id=eve.id, bot_slot=1)(context)
        eves_bot = context.agent
        for agent in (ada, eve, adas_bot, eves_bot):
            _backdate(context, agent, timedelta(days=3))
        _scheduled(context, ada, RestorePointStatus.READY, timedelta(hours=1))
        _scheduled(context, eve, RestorePointStatus.READY, timedelta(days=2))

        backups = _every_part(context)["backups"]

        # Only the two Parent Agents are backed up on the schedule, so only they are counted.
        assert_that(backups, has_entries(running_agents=2, failed_total=0, overdue_total=1, held_up_total=0))
        assert_that(backups["overdue"], contains_exactly(has_entries(agent=has_entries(agent_name="Eve"))))


def _in_garage(
    context,
    agent,
    archive_bytes: int,
    age: timedelta,
    status=RestorePointStatus.READY,
    origin=RestorePointOrigin.SCHEDULED,
    reserved_bytes: int | None = None,
) -> None:
    restore_point_id = uuid4()
    context.injector.get(RestorePointRepository).save(
        AgentRestorePoint(
            id=restore_point_id,
            agent_id=agent.id,
            status=status,
            origin=origin,
            agent_type=agent.agent_type,
            storage_backend=RestorePointStorage.GARAGE,
            object_key=f"{restore_point_id}/archive.tar.zst",
            archive_format=RestorePointArchiveFormat.TAR_ZST,
            archive_bytes=archive_bytes,
            archive_reserved_bytes=reserved_bytes,
            config_manifest={},
            created_at=datetime.now(UTC) - age,
            captured_at=datetime.now(UTC) - age,
        )
    )


def test_garage_shows_its_free_space_and_why_backups_into_it_are_held_up():
    with given(
        [
            *_base_given(GarageDiskSpace(available=100 * _GiB, total=500 * _GiB), storage="garage"),
            _two_organizations("env-garage-1@example.com", "env-garage-2@example.com"),
            *_platform_admin("env-admin-garage@example.com"),
        ]
    ) as context:
        _quiet_cluster(context)
        ada = context.ada
        there_is_an_agent(name="Bo", status=AgentStatus.RUNNING)(context)
        bo = context.agent
        there_is_an_agent(name="Eve", status=AgentStatus.RUNNING)(context)
        eve = context.agent
        for agent in (ada, bo, eve):
            _backdate(context, agent, timedelta(days=3))
        # Ada's archives fill her 200 GiB; Bo's next one, estimated from his last, would take
        # Garage below its 20 GiB reserve; Eve's small one still fits.
        _in_garage(context, ada, 120 * _GiB, timedelta(days=2))
        _in_garage(context, ada, 80 * _GiB, timedelta(days=1))
        _in_garage(context, bo, 70 * _GiB, timedelta(days=2))
        _in_garage(context, eve, _GiB, timedelta(days=2))
        # A capture that failed holds nothing in Garage.
        _in_garage(
            context,
            eve,
            5 * _GiB,
            timedelta(hours=1),
            status=RestorePointStatus.FAILED,
            origin=RestorePointOrigin.MANUAL,
        )

        body = _every_part(context)

        assert_that(_sources(body)["garage"], equal_to("available"))
        assert_that(
            body["garage"],
            has_entries(
                restore_point_storage="garage",
                total_bytes=500 * _GiB,
                available_bytes=100 * _GiB,
                used_bytes=400 * _GiB,
                min_free_bytes=20 * _GiB,
                restore_points=4,
                restore_point_bytes=271 * _GiB,
                level="warning",
            ),
        )
        backups = body["backups"]
        assert_that(backups, has_entries(overdue_total=3, storage_refused_total=2))
        refusals = {row["agent"]["agent_name"]: row["storage_refusal"] for row in backups["overdue"]}
        assert_that(refusals, equal_to({"Ada": "agent_full", "Bo": "garage_full", "Eve": None}))
        assert_that(body["level"], equal_to("warning"))
        assert_that(body["attention"], has_items("agents", "storage"))


def test_garage_that_cannot_be_asked_warns_and_says_backups_into_it_are_held_up():
    with given(
        [
            *_base_given(OSError("Garage reported no storage node with a data partition"), storage="garage"),
            _two_organizations("env-garage-down-1@example.com", "env-garage-down-2@example.com"),
            *_platform_admin("env-admin-garage-down@example.com"),
        ]
    ) as context:
        _quiet_cluster(context)
        _backdate(context, context.ada, timedelta(days=3))

        body = _every_part(context)

        assert_that(_sources(body)["garage"], equal_to("unavailable"))
        assert_that(body["garage"], has_entries(restore_point_storage="garage", total_bytes=none(), level="unknown"))
        assert_that(
            body["backups"]["overdue"],
            contains_exactly(has_entries(agent=has_entries(agent_name="Ada"), storage_refusal="unavailable")),
        )
        assert_that(body["level"], equal_to("warning"))
        assert_that(body["attention"], has_items("agents", "storage"))


def test_a_failing_or_due_backup_that_storage_would_refuse_is_named_with_the_reason():
    with given(
        [
            *_base_given(GarageDiskSpace(available=100 * _GiB, total=500 * _GiB), storage="garage"),
            _two_organizations("env-garage-due-1@example.com", "env-garage-due-2@example.com"),
            *_platform_admin("env-admin-garage-due@example.com"),
        ]
    ) as context:
        _quiet_cluster(context)
        ada = context.ada
        agents = {}
        for name in ("Bo", "Dee", "Eve", "Fay"):
            there_is_an_agent(name=name, status=AgentStatus.RUNNING)(context)
            agents[name] = context.agent
        for agent in (ada, *agents.values()):
            _backdate(context, agent, timedelta(days=3))
        # Ada is at her 200 GiB, and a backup of her failed since.
        _in_garage(context, ada, 200 * _GiB, timedelta(hours=9))
        _in_garage(context, ada, 0, timedelta(hours=7), status=RestorePointStatus.FAILED)
        # Bo and Dee are both due their next one, but not overdue: only Bo's would not fit.
        _in_garage(context, agents["Bo"], 70 * _GiB, timedelta(hours=11))
        _in_garage(context, agents["Dee"], _GiB, timedelta(hours=11))
        # Eve's would not fit either, but she is not due one yet.
        _in_garage(context, agents["Eve"], 70 * _GiB, timedelta(hours=2))
        _in_garage(context, agents["Fay"], _GiB, timedelta(hours=2))

        body = _every_part(context)

        backups = body["backups"]
        assert_that(
            backups, has_entries(failed_total=1, overdue_total=0, held_up_total=1, storage_refused_total=2, overdue=[])
        )
        assert_that(
            backups["failed"],
            contains_exactly(has_entries(agent=has_entries(agent_name="Ada"), storage_refusal="agent_full")),
        )
        assert_that(
            backups["held_up"],
            contains_exactly(
                has_entries(
                    agent=has_entries(agent_name="Bo"), last_backup_at=not_none(), storage_refusal="garage_full"
                )
            ),
        )
        assert_that(body["attention"], has_items("agents"))


def test_a_bot_is_never_held_up_by_storage_but_its_parent_agent_is():
    with given(
        [
            # Less free than the 20 GiB reserve, so Garage would refuse any backup.
            *_base_given(GarageDiskSpace(available=10 * _GiB, total=500 * _GiB), storage="garage"),
            _two_organizations("env-bot-garage-1@example.com", "env-bot-garage-2@example.com"),
            *_platform_admin("env-admin-bot-garage@example.com"),
        ]
    ) as context:
        _quiet_cluster(context)
        ada = context.ada
        there_is_an_agent(name="Eve", status=AgentStatus.RUNNING)(context)
        eve = context.agent
        for agent in (ada, eve):
            _backdate(context, agent, timedelta(days=3))
        # Too new to be overdue, and with no backup of their own.
        there_is_an_agent(name="Ada's Bot", status=AgentStatus.RUNNING, parent_agent_id=ada.id, bot_slot=1)(context)
        there_is_an_agent(name="Eve's Bot", status=AgentStatus.RUNNING, parent_agent_id=eve.id, bot_slot=1)(context)
        # Ada has had her turn; Eve is due hers.
        _in_garage(context, ada, _GiB, timedelta(hours=1))
        _in_garage(context, eve, _GiB, timedelta(hours=11))

        backups = _every_part(context)["backups"]

        assert_that(backups, has_entries(overdue_total=0, held_up_total=1, storage_refused_total=1))
        assert_that(
            backups["held_up"],
            contains_exactly(has_entries(agent=has_entries(agent_name="Eve"), storage_refusal="garage_full")),
        )


def test_a_backup_held_up_by_storage_alone_points_to_the_agents_part():
    with given(
        [
            *_base_given(GarageDiskSpace(available=200 * _GiB, total=500 * _GiB), storage="garage"),
            _two_organizations("env-garage-held-1@example.com", "env-garage-held-2@example.com"),
            *_platform_admin("env-admin-garage-held@example.com"),
        ]
    ) as context:
        _quiet_cluster(context)
        _backdate(context, context.ada, timedelta(days=3))
        _in_garage(context, context.ada, 200 * _GiB, timedelta(hours=11))

        body = _every_part(context)

        assert_that(body["garage"], has_entries(level="ok"))
        assert_that(body["backups"], has_entries(failed_total=0, overdue_total=0, held_up_total=1))
        assert_that((body["level"], body["attention"]), equal_to(("warning", ["agents"])))


def test_space_set_aside_for_a_capture_still_running_holds_up_other_backups():
    with given(
        [
            *_base_given(GarageDiskSpace(available=100 * _GiB, total=500 * _GiB), storage="garage"),
            _two_organizations("env-garage-busy-1@example.com", "env-garage-busy-2@example.com"),
            *_platform_admin("env-admin-garage-busy@example.com"),
        ]
    ) as context:
        _quiet_cluster(context)
        there_is_an_agent(name="Bo", status=AgentStatus.RUNNING)(context)
        for agent in (context.ada, context.agent):
            _backdate(context, agent, timedelta(days=3))
        _in_garage(context, context.ada, 10 * _GiB, timedelta(days=2))

        def refusal() -> str | None:
            (row,) = [
                r for r in _get(context, "agents").json()["backups"]["overdue"] if r["agent"]["agent_name"] == "Ada"
            ]
            return row["storage_refusal"]

        assert_that(refusal(), none())

        # Bo's running capture may write 75 of the 80 GiB above the reserve, and Ada's needs 12.
        _in_garage(
            context,
            context.agent,
            0,
            timedelta(minutes=1),
            status=RestorePointStatus.CAPTURING,
            reserved_bytes=75 * _GiB,
        )

        assert_that(refusal(), equal_to("garage_full"))


@pytest.mark.parametrize("section", ["status", "agents"])
def test_garage_that_hangs_is_waited_for_once_per_load(section):
    garage = _FakeGarage(OSError("timed out"))
    with given(
        [
            *_base_given(garage, storage="garage"),
            _two_organizations(f"env-garage-hang-{section}-1@example.com", f"env-garage-hang-{section}-2@example.com"),
            *_platform_admin(f"env-admin-garage-hang-{section}@example.com"),
        ]
    ) as context:
        _quiet_cluster(context)
        _backdate(context, context.ada, timedelta(days=3))

        body = _get(context, section).json()

        assert_that(garage.reads, equal_to(1))
        assert_that(_sources(body)["garage"], equal_to("unavailable"))


@pytest.mark.parametrize(
    ("storage", "interval", "listed"), [("garage", "360", True), ("pvc", "360", False), ("garage", "0", False)]
)
def test_the_agents_part_lists_garage_as_a_source_only_when_its_backups_depend_on_it(storage, interval, listed):
    garage = _FakeGarage(GarageDiskSpace(available=400 * _GiB, total=500 * _GiB))
    with given(
        [
            *_base_given(garage, storage=storage, RESTORE_POINT_SCHEDULE_INTERVAL_MINUTES=interval),
            _two_organizations(
                f"env-garage-src-{storage}-{interval}-1@example.com",
                f"env-garage-src-{storage}-{interval}-2@example.com",
            ),
            *_platform_admin(f"env-admin-garage-src-{storage}-{interval}@example.com"),
        ]
    ) as context:
        _quiet_cluster(context)
        _backdate(context, context.ada, timedelta(days=3))

        sources = _sources(_get(context, "agents").json())

        assert_that(garage.reads, equal_to(1 if listed else 0))
        assert_that(sources.get("garage"), equal_to("available" if listed else None))


def test_garage_with_no_admin_address_reads_as_not_set_up_everywhere():
    with given(
        [
            *_base_given(ValueError("not configured"), storage="garage", ARTIFACT_PROVISIONER_URL=""),
            _two_organizations("env-garage-noadmin-1@example.com", "env-garage-noadmin-2@example.com"),
            *_platform_admin("env-admin-garage-noadmin@example.com"),
        ]
    ) as context:
        _quiet_cluster(context)
        _backdate(context, context.ada, timedelta(days=3))

        body = _every_part(context)

        assert_that(_sources(body)["garage"], equal_to("not_configured"))
        assert_that(body["backups"]["overdue"][0]["storage_refusal"], equal_to("not_configured"))


def test_while_archives_go_to_volumes_no_backup_is_held_up_by_garage():
    with given(
        [
            *_base_given(GarageDiskSpace(available=10 * _GiB, total=500 * _GiB)),
            _two_organizations("env-garage-pvc-1@example.com", "env-garage-pvc-2@example.com"),
            *_platform_admin("env-admin-garage-pvc@example.com"),
        ]
    ) as context:
        _quiet_cluster(context)
        _backdate(context, context.ada, timedelta(days=3))

        body = _every_part(context)

        assert_that(body["garage"], has_entries(restore_point_storage="pvc", level="critical"))
        assert_that(body["backups"], has_entries(overdue_total=1, storage_refused_total=0))
        assert_that(body["backups"]["overdue"][0]["storage_refusal"], none())


def test_with_scheduled_backups_switched_off_none_are_overdue():
    with given(
        [
            set_env_variable({"RESTORE_POINT_SCHEDULE_INTERVAL_MINUTES": "0"}),
            *_BASE_GIVEN,
            _two_organizations("env-backups-off-1@example.com", "env-backups-off-2@example.com"),
            *_platform_admin("env-admin-backups-off@example.com"),
        ]
    ) as context:
        _quiet_cluster(context)
        _backdate(context, context.ada, timedelta(days=3))

        body = _every_part(context)

        assert_that(body["backups"], has_entries(enabled=False, failed=[], overdue=[]))
        assert_that(body["level"], equal_to("ok"))


def test_agents_no_one_wrote_to_for_two_weeks_are_listed_with_what_they_hold():
    with given(
        [
            # Off, so the overdue backups of these month-old Agents do not decide the level.
            set_env_variable({"RESTORE_POINT_SCHEDULE_INTERVAL_MINUTES": "0"}),
            *_BASE_GIVEN,
            cost_records_are_clean(),
            _two_organizations("env-idle-1@example.com", "env-idle-2@example.com"),
            *_platform_admin("env-admin-idle@example.com"),
        ]
    ) as context:
        _quiet_cluster(context)
        ada, cy = context.ada, context.cy
        there_is_an_agent(name="Bo", status=AgentStatus.RUNNING)(context)
        bo = context.agent
        for agent in (ada, bo, cy):
            _backdate(context, agent, timedelta(days=30))
        now = datetime.now(UTC)
        # Ada was last written to three weeks ago, but the platform woke it an hour ago and it
        # posted a reply of its own then: neither is a person using it.
        context.agent = ada
        there_is_a_recorded_message(occurred_at=now - timedelta(days=21))(context)
        there_is_a_recorded_message(
            occurred_at=now - timedelta(hours=1), direction=MessageDirection.OUTBOUND, platform_key="teams"
        )(context)
        there_are_cost_records(agent_id=ada.id, occurred_at=now - timedelta(hours=1))(context)
        _scheduled(context, ada, RestorePointStatus.READY, timedelta(hours=2))
        # Bo was written to yesterday; Cy, stopped, never.
        context.agent = bo
        there_is_a_recorded_message(occurred_at=now - timedelta(days=1))(context)
        _cluster(context).list_pvcs.return_value = [_claim(f"agent-{ada.id}", "2Gi", _agent_labels(ada.id))]
        _cluster(context).list_pods.return_value = [_pod(f"agent-{ada.id}-1-a", _agent_labels(ada.id))]

        body = _every_part(context)

        assert_that(body["idle_after_days"], equal_to(14))
        assert_that(
            body["idle_agents"],
            contains_exactly(
                has_entries(agent=has_entries(agent_name="Cy"), last_user_message_at=none(), holds_pod=False),
                has_entries(
                    agent=has_entries(agent_name="Ada", organization_name=context.acme.name),
                    last_user_message_at=not_none(),
                    last_call_at=not_none(),
                    holds_pod=True,
                    volume_claims=1,
                    requested_bytes=2 * _GiB,
                    restore_points=1,
                ),
            ),
        )
        # A cleanup candidate is not a fault.
        assert_that(body["level"], equal_to("ok"))


def test_the_job_engine_dashboard_is_linked_where_the_environment_gives_it_an_address():
    with given(
        [
            set_env_variable({"JOB_ENGINE_DASHBOARD_URL": "https://jobs.example.com"}),
            *_BASE_GIVEN,
            *_platform_admin("env-admin-engine@example.com"),
        ]
    ) as context:
        _quiet_cluster(context)

        body = _every_part(context)

        assert_that(body["job_engine_dashboard_url"], equal_to("https://jobs.example.com"))


def test_without_an_address_no_job_engine_dashboard_is_linked():
    with given([*_BASE_GIVEN, *_platform_admin("env-admin-no-engine@example.com")]) as context:
        _quiet_cluster(context)

        body = _every_part(context)

        assert_that(body["job_engine_dashboard_url"], none())


def test_a_long_list_carries_the_worst_rows_and_says_how_many_there_are(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(cluster, "LIST_LIMIT", 1)
    with given(
        [
            set_env_variable({"RESTORE_POINT_SCHEDULE_INTERVAL_MINUTES": "0"}),
            *_BASE_GIVEN,
            _two_organizations("env-limit-1@example.com", "env-limit-2@example.com"),
            *_platform_admin("env-admin-limit@example.com"),
        ]
    ) as context:
        _quiet_cluster(context)
        for agent in (context.ada, context.cy):
            _backdate(context, agent, timedelta(days=30))
        _cluster(context).list_pods.return_value = [
            _pod("agentbarn-api-1-a", {"app": "agentbarn-api"}, ready=False),
            _pod("agentbarn-ui-1-a", {"app": "agentbarn-ui"}, ready=False),
        ]

        body = _every_part(context)

        assert_that(len(body["idle_agents"]), equal_to(1))
        assert_that(len(body["workloads"]["issues"]), equal_to(1))
        assert_that(body["totals"], has_entries(idle_agents=2, pod_issues=2))
        # The level is worked out from every row, not only those carried.
        assert_that(body["level"], equal_to("warning"))


def test_refused_services_leave_their_line_unknown():
    with given([*_BASE_GIVEN, *_platform_admin("env-admin-services-refused@example.com")]) as context:
        _quiet_cluster(context)
        k8s = _cluster(context)
        k8s.list_resource_quotas.side_effect = _forbidden()
        k8s.list_services.side_effect = _forbidden()

        body = _every_part(context)

        assert_that(_sources(body)["services"], equal_to("forbidden"))
        lines = {line["resource"]: line for line in body["capacity"]}
        assert_that(lines["services"], has_entries(used=none(), level="unknown"))


def test_a_readable_quota_takes_over_from_the_entered_ceilings():
    with given([*_BASE_GIVEN, *_platform_admin("env-admin-quota@example.com")]) as context:
        _quiet_cluster(context)
        _cluster(context).list_resource_quotas.return_value = [
            V1ResourceQuota(
                metadata=V1ObjectMeta(name="tenant-quota"),
                status=V1ResourceQuotaStatus(hard={"requests.storage": "30Gi"}, used={"requests.storage": "12Gi"}),
            )
        ]
        context.client.put(
            "/api/v1/platform/resource-limits",
            json={"requests_storage_bytes": 10 * _GiB},
            headers=_auth(context.access_token),
        )

        body = _every_part(context)

        assert_that(
            body["capacity"],
            contains_exactly(has_entries(resource="requests.storage", source="quota", used=12 * _GiB, level="ok")),
        )


# --- degrading -----------------------------------------------------------


def test_a_refused_optional_read_leaves_the_rest_of_the_page():
    with given([*_BASE_GIVEN, *_platform_admin("env-admin-refused@example.com")]) as context:
        _quiet_cluster(context)
        k8s = _cluster(context)
        k8s.list_warning_events.side_effect = _forbidden()
        k8s.list_stateful_sets.side_effect = ApiException(status=500, reason="boom")
        k8s.list_deployments.return_value = [_deployment("agentbarn-api", 1)]

        response = _get(context)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        body = _every_part(context)
        sources = _sources(body)
        assert_that(sources["events"], equal_to("forbidden"))
        assert_that(sources["stateful_sets"], equal_to("unavailable"))
        assert_that(sources["pods"], equal_to("available"))
        assert_that(body["services"], has_item(has_entries(name="agentbarn-api", level="ok")))
        assert_that(body["level"], equal_to("ok"))


def test_with_no_cluster_to_read_the_page_says_so_instead_of_failing():
    with given(
        [*_BASE_GIVEN, prometheus_is_not_configured(), *_platform_admin("env-admin-none@example.com")]
    ) as context:
        _quiet_cluster(context)
        k8s = _cluster(context)
        for method in (
            "list_pods",
            "list_deployments",
            "list_stateful_sets",
            "list_replica_sets",
            "list_pvcs",
            "list_services",
            "list_cron_jobs",
            "list_namespace_jobs",
            "list_resource_quotas",
            "list_warning_events",
        ):
            getattr(k8s, method).side_effect = ConfigException("No Kubernetes cluster is configured")

        response = _get(context)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        body = _every_part(context)
        assert_that(set(_sources(body).values()), equal_to({"not_configured"}))
        assert_that(body["level"], equal_to("unknown"))
        assert_that(body["capacity"][0], has_entries(resource="requests.storage", used=none()))


def test_prometheus_being_down_leaves_the_cluster_parts():
    with given([*_BASE_GIVEN, *_platform_admin("env-admin-prom@example.com")]) as context:
        _quiet_cluster(context)
        _prometheus(context).query.side_effect = PrometheusError("Prometheus request failed: ConnectError")
        _cluster(context).list_pods.return_value = [_pod("agentbarn-api-1")]

        body = _every_part(context)

        assert_that(_sources(body)["prometheus"], equal_to("unavailable"))
        assert_that(body["workloads"]["pods_total"], equal_to(1))
        assert_that(body["alerts"], equal_to([]))
        assert_that(body["level"], equal_to("warning"))


def test_a_failed_runtime_query_keeps_the_firing_alerts():
    with given([*_BASE_GIVEN, *_platform_admin("env-admin-prom-half@example.com")]) as context:
        _quiet_cluster(context)
        _cluster(context).list_pods.return_value = [_pod("agentbarn-api-1")]

        def answer(promql: str, at):
            if "ALERTS" in promql:
                return [PrometheusSample({"alertname": "APIDown", "severity": "critical"}, 1.0)]
            raise PrometheusError("Prometheus request failed: ReadTimeout")

        _prometheus(context).query.side_effect = answer

        body = _every_part(context)

        assert_that(_sources(body)["prometheus"], equal_to("unavailable"))
        assert_that([a["name"] for a in body["alerts"]], contains_exactly("APIDown"))
        assert_that(body["level"], equal_to("critical"))


def test_the_cluster_is_read_all_at_once_not_one_source_after_another():
    with given([*_BASE_GIVEN, *_platform_admin("env-admin-together@example.com")]) as context:
        _quiet_cluster(context)
        k8s = _cluster(context)
        reads = [
            "list_pods",
            "list_deployments",
            "list_stateful_sets",
            "list_replica_sets",
            "list_pvcs",
            "list_services",
            "list_cron_jobs",
            "list_namespace_jobs",
            "list_resource_quotas",
            "list_warning_events",
        ]
        # Each read answers only once every read has started: one after another, the first
        # waits out the barrier and every source reads as unavailable.
        barrier = threading.Barrier(len(reads), timeout=10)

        def together(*_args, **_kwargs):
            barrier.wait()
            return []

        for method in reads:
            getattr(k8s, method).side_effect = together

        body = _get(context, "status").json()

        sources = _sources(body)
        # Prometheus and Garage are not cluster reads.
        assert_that(
            {sources[source] for source in sources if source not in {"prometheus", "garage"}},
            equal_to({"available"}),
        )


def _reads_timed(context) -> dict[str, float]:
    """How many times each read was timed, as the API's own /metrics reports it."""
    prefix = 'agentbarn_environment_health_read_seconds_count{read="'
    return {
        line.removeprefix(prefix).split('"')[0]: float(line.rsplit(" ", 1)[1])
        for line in context.client.get("/metrics").text.splitlines()
        if line.startswith(prefix)
    }


def test_how_long_each_read_took_is_measured_even_when_it_fails():
    with given([*_BASE_GIVEN, *_platform_admin("env-admin-timed@example.com")]) as context:
        _quiet_cluster(context)
        _cluster(context).list_warning_events.side_effect = _forbidden()
        before = _reads_timed(context)

        _get(context, "status")

        after = _reads_timed(context)
        for read in ("pods", "events", "capacity_peaks", "restart_history", "identities", "backups"):
            assert_that(after.get(read, 0) - before.get(read, 0), equal_to(1), read)


def test_a_lost_volume_makes_the_overall_health_a_warning():
    with given([*_BASE_GIVEN, *_platform_admin("env-admin-lost@example.com")]) as context:
        _quiet_cluster(context)
        claim = _claim("lost-volume", "1Gi")
        claim.status.phase = "Lost"
        _cluster(context).list_pvcs.return_value = [claim]

        body = _every_part(context)

        assert_that(body["volumes"]["attention"], contains_exactly(has_entries(name="lost-volume", phase="Lost")))
        assert_that(body["level"], equal_to("warning"))


# --- volume usage (AF-506) -------------------------------------------------


# Each node's address, as a pod on it reports it: the kubelet is read there.
_NODE_ADDRESSES = {"node-a": "10.0.0.1", "node-b": "10.0.0.2"}


def _mounting_pod(name: str, claim: str, labels: dict[str, str] | None = None, node: str = "node-a") -> V1Pod:
    pod = _pod(name, labels)
    pod.spec = V1PodSpec(
        containers=[],
        node_name=node,
        volumes=[V1Volume(name="data", persistent_volume_claim=V1PersistentVolumeClaimVolumeSource(claim_name=claim))],
    )
    pod.status.host_ip = _NODE_ADDRESSES[node]
    return pod


def _kubelet_summary(claim: str, *, size: int, used: int, namespace: str = "agent-farm") -> dict:
    volume = {
        "name": "data",
        "capacityBytes": size,
        "usedBytes": used,
        "availableBytes": size - used,
        "pvcRef": {"name": claim, "namespace": namespace},
    }
    return {"pods": [{"podRef": {"name": "p", "namespace": namespace}, "volume": [volume]}]}


def _volume_gauges(agent_id, *, size: int, used: int) -> list[PrometheusSample]:
    app = f"agent-{agent_id}"
    return [
        PrometheusSample({"__name__": "agent_volume_size_bytes", "app": app}, float(size)),
        PrometheusSample({"__name__": "agent_volume_used_bytes", "app": app}, float(used)),
        PrometheusSample({"__name__": "agent_volume_available_bytes", "app": app}, float(size - used)),
    ]


def _usage_by_name(body) -> dict[str, dict]:
    return {row["name"]: row for row in body["volumes"]["usage"]}


def test_the_kubelet_measures_agent_and_platform_volumes():
    with given(
        [
            *_BASE_GIVEN,
            _two_organizations("env-vol-a@example.com", "env-vol-b@example.com"),
            *_platform_admin("env-admin-vol@example.com"),
        ]
    ) as context:
        _quiet_cluster(context)
        ada = context.ada.id
        k8s = _cluster(context)
        k8s.list_pvcs.return_value = [
            _claim(f"agent-{ada}", "1Gi", _agent_labels(ada)),
            _claim("data-postgres-app-0", "10Gi"),
        ]
        k8s.list_pods.return_value = [
            _mounting_pod(f"agent-{ada}-0", f"agent-{ada}", _agent_labels(ada), node="node-a"),
            _mounting_pod("postgres-app-0", "data-postgres-app-0", node="node-b"),
        ]
        summaries = {
            _NODE_ADDRESSES["node-a"]: _kubelet_summary(f"agent-{ada}", size=_GiB, used=_GiB // 2),
            _NODE_ADDRESSES["node-b"]: _kubelet_summary("data-postgres-app-0", size=10 * _GiB, used=_GiB),
        }
        k8s.kubelet_stats_summary.side_effect = lambda address: summaries[address]

        body = _every_part(context)

        assert_that(_sources(body)["kubelet"], equal_to("available"))
        usage = _usage_by_name(body)
        assert_that(
            usage[f"agent-{ada}"],
            has_entries(used_bytes=_GiB // 2, available_bytes=_GiB // 2, level="ok", source="kubelet"),
        )
        assert_that(usage[f"agent-{ada}"]["agent"], has_entries(agent_name="Ada"))
        assert_that(
            usage["data-postgres-app-0"], has_entries(used_bytes=_GiB, source="kubelet", group="infrastructure")
        )
        assert_that(body["totals"]["volume_usage"], equal_to(2))
        assert_that(body["level"], equal_to("ok"))


def test_the_overview_never_waits_for_a_node_or_the_weeks_history():
    with given([*_BASE_GIVEN, *_platform_admin("env-admin-overview-fast@example.com")]) as context:
        _quiet_cluster(context)
        k8s = _cluster(context)
        k8s.list_pvcs.return_value = [_claim("data-postgres-app-0", "10Gi")]
        k8s.list_pods.return_value = [_mounting_pod("postgres-app-0", "data-postgres-app-0", node="node-b")]
        k8s.kubelet_stats_summary.side_effect = AssertionError("the overview asked a node")

        def answer(promql: str, at):
            assert "kube_pod_container_status_restarts_total" not in promql, "the overview read the restart history"
            return []

        _prometheus(context).query.side_effect = answer

        response = _get(context)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        assert "kubelet" not in _sources(response.json())
        k8s.kubelet_stats_summary.assert_not_called()


# 403: the account may not read node stats. 401: the kubelet does not accept the account at all.
@pytest.mark.parametrize("status", [403, 401])
def test_without_kubelet_access_agents_report_their_own_volume_and_platform_volumes_are_not_measured(status):
    with given(
        [
            *_BASE_GIVEN,
            _two_organizations(f"env-vol-c{status}@example.com", f"env-vol-d{status}@example.com"),
            *_platform_admin(f"env-admin-vol-fallback{status}@example.com"),
        ]
    ) as context:
        _quiet_cluster(context)
        ada = context.ada.id
        k8s = _cluster(context)
        k8s.list_pvcs.return_value = [
            _claim(f"agent-{ada}", "1Gi", _agent_labels(ada)),
            _claim("data-postgres-app-0", "10Gi"),
        ]
        k8s.list_pods.return_value = [
            _mounting_pod(f"agent-{ada}-0", f"agent-{ada}", _agent_labels(ada)),
            _mounting_pod("postgres-app-0", "data-postgres-app-0"),
        ]
        k8s.kubelet_stats_summary.side_effect = ApiException(status=status, reason="Refused")

        def answer(promql: str, at):
            return _volume_gauges(ada, size=_GiB, used=int(0.8 * _GiB)) if "agent_volume" in promql else []

        _prometheus(context).query.side_effect = answer

        body = _every_part(context)

        assert_that(_sources(body)["kubelet"], equal_to("forbidden"))
        usage = _usage_by_name(body)
        assert_that(usage[f"agent-{ada}"], has_entries(level="warning", source="agent"))
        assert_that(usage["data-postgres-app-0"], has_entries(level="not_measured", not_measured="no_reading"))
        assert_that(body["volumes"]["usage"][0]["name"], equal_to(f"agent-{ada}"))
        assert_that(body["level"], equal_to("warning"))


def test_a_stopped_agent_shows_the_last_figure_it_reported_and_the_page_stays_ok():
    with given(
        [
            *_BASE_GIVEN,
            _two_organizations("env-vol-last-a@example.com", "env-vol-last-b@example.com"),
            *_platform_admin("env-admin-vol-last@example.com"),
        ]
    ) as context:
        _quiet_cluster(context)
        cy = context.cy.id
        claim = _claim(f"agent-{cy}", "1Gi", _agent_labels(cy))
        claim.metadata.creation_timestamp = datetime(2026, 11, 1, tzinfo=UTC)
        _cluster(context).list_pvcs.return_value = [claim]
        measured_at = datetime(2026, 12, 6, 9, 30, tzinfo=UTC)
        target = {"app": f"agent-{cy}", "instance": "10.42.0.9:8081", "job": "agent"}

        def answer(promql: str, at):
            if "last_over_time" not in promql:
                return []
            return [
                *(
                    PrometheusSample({**target, "__name__": sample.labels["__name__"]}, sample.value)
                    for sample in _volume_gauges(cy, size=_GiB, used=int(0.95 * _GiB))
                ),
                PrometheusSample({**target, "figure": "measured_at"}, measured_at.timestamp()),
            ]

        _prometheus(context).query.side_effect = answer

        body = _every_part(context)

        row = _usage_by_name(body)[f"agent-{cy}"]
        assert_that(
            row,
            has_entries(
                group="stopped_agents",
                level="critical",
                used_bytes=int(0.95 * _GiB),
                source="agent",
                last_measured_at="2026-12-06T09:30:00Z",
            ),
        )
        assert_that(body["level"], equal_to("ok"))


def test_a_failed_last_figure_query_leaves_monitoring_available_and_the_page_ok():
    with given(
        [
            *_BASE_GIVEN,
            _two_organizations("env-vol-lastfail-a@example.com", "env-vol-lastfail-b@example.com"),
            *_platform_admin("env-admin-vol-lastfail@example.com"),
        ]
    ) as context:
        _quiet_cluster(context)
        cy = context.cy.id
        _cluster(context).list_pvcs.return_value = [_claim(f"agent-{cy}", "1Gi", _agent_labels(cy))]

        def answer(promql: str, at):
            if "last_over_time" in promql:
                raise PrometheusError("Prometheus request failed: ReadTimeout")
            return []

        _prometheus(context).query.side_effect = answer

        body = _every_part(context)

        assert_that(_sources(body)["prometheus"], equal_to("available"))
        assert_that(_usage_by_name(body)[f"agent-{cy}"], has_entries(level="not_measured", not_measured="not_mounted"))
        assert_that(body["level"], equal_to("ok"))


def test_with_the_kubelet_read_switched_off_no_node_is_asked():
    # Without the grant the read would only be refused, on every node and every load.
    with given(
        [
            *_base_given(kubelet_stats=False),
            *_platform_admin("env-admin-vol-kubelet-off@example.com"),
        ]
    ) as context:
        _quiet_cluster(context)
        k8s = _cluster(context)
        k8s.list_pvcs.return_value = [_claim("data-postgres-app-0", "10Gi")]
        k8s.list_pods.return_value = [_mounting_pod("postgres-app-0", "data-postgres-app-0")]

        body = _every_part(context)

        k8s.kubelet_stats_summary.assert_not_called()
        assert_that(_sources(body)["kubelet"], equal_to("not_configured"))
        assert_that(_usage_by_name(body)["data-postgres-app-0"], has_entries(level="not_measured"))


def test_a_full_platform_volume_makes_the_page_critical():
    with given([*_BASE_GIVEN, *_platform_admin("env-admin-vol-full@example.com")]) as context:
        _quiet_cluster(context)
        k8s = _cluster(context)
        k8s.list_pvcs.return_value = [_claim("data-postgres-app-0", "10Gi")]
        k8s.list_pods.return_value = [_mounting_pod("postgres-app-0", "data-postgres-app-0")]
        k8s.kubelet_stats_summary.return_value = _kubelet_summary(
            "data-postgres-app-0", size=10 * _GiB, used=int(9.5 * _GiB)
        )

        body = _every_part(context)

        assert_that(_usage_by_name(body)["data-postgres-app-0"], has_entries(level="critical"))
        assert_that(body["level"], equal_to("critical"))


def test_one_node_that_cannot_answer_keeps_the_others_readings():
    with given([*_BASE_GIVEN, *_platform_admin("env-admin-vol-node@example.com")]) as context:
        _quiet_cluster(context)
        k8s = _cluster(context)
        k8s.list_pvcs.return_value = [_claim("data-postgres-app-0", "10Gi"), _claim("data-garage-0", "10Gi")]
        k8s.list_pods.return_value = [
            _mounting_pod("postgres-app-0", "data-postgres-app-0", node="node-a"),
            _mounting_pod("garage-0", "data-garage-0", node="node-b"),
        ]

        def summary(address: str) -> dict:
            if address == _NODE_ADDRESSES["node-b"]:
                raise ApiException(status=503, reason="Service Unavailable")
            return _kubelet_summary("data-postgres-app-0", size=10 * _GiB, used=_GiB)

        k8s.kubelet_stats_summary.side_effect = summary

        body = _every_part(context)

        assert_that(_sources(body)["kubelet"], equal_to("unavailable"))
        usage = _usage_by_name(body)
        assert_that(usage["data-postgres-app-0"], has_entries(level="ok", source="kubelet"))
        assert_that(usage["data-garage-0"], has_entries(level="not_measured", not_measured="no_reading"))


# --- Each Agent's volume, for the storage alerts and the Agent's storage tile (AF-543) ---


def _health_service(context) -> EnvironmentHealthService:
    return context.injector.get(EnvironmentHealthService)


def test_each_agents_own_volume_is_measured_the_way_the_page_measures_it():
    with given([*_BASE_GIVEN, _two_organizations("env-av-a@example.com", "env-av-b@example.com")]) as context:
        _quiet_cluster(context)
        ada = context.ada.id
        k8s = _cluster(context)
        restore_point_labels = {**_agent_labels(ada), "agentbarn.io/component": "restore-point"}
        k8s.list_pvcs.return_value = [
            _claim(f"agent-{ada}", "1Gi", _agent_labels(ada)),
            _claim("restore-point-1", "1Gi", restore_point_labels),
            _claim("data-postgres-app-0", "10Gi"),
        ]
        k8s.list_pods.return_value = [
            _mounting_pod(f"agent-{ada}-0", f"agent-{ada}", _agent_labels(ada), node="node-a"),
            _mounting_pod("postgres-app-0", "data-postgres-app-0", node="node-b"),
        ]
        summaries = {
            _NODE_ADDRESSES["node-a"]: _kubelet_summary(f"agent-{ada}", size=_GiB, used=_GiB // 2),
            _NODE_ADDRESSES["node-b"]: _kubelet_summary("data-postgres-app-0", size=10 * _GiB, used=_GiB),
        }
        k8s.kubelet_stats_summary.side_effect = lambda address: summaries[address]

        usage = _health_service(context).agent_volume_usage()

        # Neither the platform's volume nor the restore point's: only each Agent's own.
        assert_that(list(usage), contains_exactly(ada))
        row = usage[ada]
        assert_that(row.used_bytes, equal_to(_GiB // 2))
        assert_that(row.level, equal_to(VolumeUsageLevel.OK))
        assert_that(row.source, equal_to(VolumeUsageSource.KUBELET))
        assert row.agent is not None
        assert_that(row.agent.organization_id, equal_to(context.acme.id))


def test_without_the_kubelet_an_agent_speaks_for_its_volume_and_a_stopped_one_keeps_its_last_figure():
    with given([*_BASE_GIVEN, _two_organizations("env-av-c@example.com", "env-av-d@example.com")]) as context:
        _quiet_cluster(context)
        ada, cy = context.ada.id, context.cy.id
        k8s = _cluster(context)
        stopped_claim = _claim(f"agent-{cy}", "1Gi", _agent_labels(cy))
        # A last figure counts only once its claim is known to predate it.
        stopped_claim.metadata.creation_timestamp = datetime(2026, 11, 1, tzinfo=UTC)
        k8s.list_pvcs.return_value = [_claim(f"agent-{ada}", "1Gi", _agent_labels(ada)), stopped_claim]
        k8s.list_pods.return_value = [_mounting_pod(f"agent-{ada}-0", f"agent-{ada}", _agent_labels(ada))]
        k8s.kubelet_stats_summary.side_effect = ApiException(status=403, reason="Forbidden")
        measured_at = datetime(2026, 12, 6, 9, 30, tzinfo=UTC)
        target = {"app": f"agent-{cy}", "job": "agent"}

        def answer(promql: str, at):
            if "last_over_time" in promql:
                return [
                    *(
                        PrometheusSample({**target, "__name__": sample.labels["__name__"]}, sample.value)
                        for sample in _volume_gauges(cy, size=_GiB, used=int(0.95 * _GiB))
                    ),
                    PrometheusSample({**target, "figure": "measured_at"}, measured_at.timestamp()),
                ]
            if "agent_volume" in promql:
                return _volume_gauges(ada, size=_GiB, used=int(0.8 * _GiB))
            return []

        _prometheus(context).query.side_effect = answer

        usage = _health_service(context).agent_volume_usage()

        assert_that(usage[ada].level, equal_to(VolumeUsageLevel.WARNING))
        assert_that(usage[ada].source, equal_to(VolumeUsageSource.AGENT))
        assert_that(usage[ada].last_measured_at, none())
        assert_that(usage[cy].level, equal_to(VolumeUsageLevel.CRITICAL))
        assert_that(usage[cy].last_measured_at, equal_to(measured_at))


@pytest.mark.parametrize("failing", ["pods", "claims", "prometheus"])
def test_a_read_that_fails_is_raised_rather_than_reported_as_nothing_measured(failing):
    # Read as "not measured", a passing outage would look like every volume emptying.
    with given(
        [*_BASE_GIVEN, _two_organizations(f"env-av-{failing}-a@example.com", f"env-av-{failing}-b@example.com")]
    ) as context:
        _quiet_cluster(context)
        ada = context.ada.id
        k8s = _cluster(context)
        k8s.list_pvcs.return_value = [_claim(f"agent-{ada}", "1Gi", _agent_labels(ada))]
        k8s.list_pods.return_value = [_mounting_pod(f"agent-{ada}-0", f"agent-{ada}", _agent_labels(ada))]
        if failing == "pods":
            k8s.list_pods.side_effect = ApiException(status=500, reason="Internal Server Error")
        elif failing == "claims":
            k8s.list_pvcs.side_effect = ApiException(status=500, reason="Internal Server Error")
        else:

            def answer(promql: str, at):
                if "last_over_time" not in promql and "agent_volume" in promql:
                    raise PrometheusError("Prometheus request failed: ReadTimeout")
                return []

            _prometheus(context).query.side_effect = answer

        with pytest.raises((ApiException, PrometheusError)):
            _health_service(context).agent_volume_usage()


# --- Platform volumes, for the platform storage alerts (AF-544) -----------------


def _sidecar_gauges(claim: str, *, size: int, used: int) -> list[PrometheusSample]:
    target = {"claim": claim, "job": "volume-stats"}
    return [
        PrometheusSample({**target, "__name__": "platform_volume_size_bytes"}, float(size)),
        PrometheusSample({**target, "__name__": "platform_volume_used_bytes"}, float(used)),
        PrometheusSample({**target, "__name__": "platform_volume_available_bytes"}, float(size - used)),
    ]


def _answer_platform(samples: list[PrometheusSample]):
    def answer(promql: str, at):
        return samples if "platform_volume" in promql else []

    return answer


def test_without_the_kubelet_the_page_shows_what_is_measured_beside_a_platform_volume():
    with given([*_BASE_GIVEN, *_platform_admin("env-admin-vol-sidecar@example.com")]) as context:
        _quiet_cluster(context)
        k8s = _cluster(context)
        k8s.list_pvcs.return_value = [_claim("data-postgres-app-0", "10Gi")]
        k8s.list_pods.return_value = [_mounting_pod("postgres-app-0", "data-postgres-app-0")]
        k8s.kubelet_stats_summary.side_effect = ApiException(status=403, reason="Forbidden")
        _prometheus(context).query.side_effect = _answer_platform(
            _sidecar_gauges("data-postgres-app-0", size=10 * _GiB, used=8 * _GiB)
        )

        body = _every_part(context)

        assert_that(_usage_by_name(body)["data-postgres-app-0"], has_entries(level="warning", source="platform"))


def test_platform_volumes_and_node_disks_are_measured_for_the_alerts():
    with given([*_BASE_GIVEN, _two_organizations("env-pv-a@example.com", "env-pv-b@example.com")]) as context:
        _quiet_cluster(context)
        ada = context.ada.id
        k8s = _cluster(context)
        k8s.list_pvcs.return_value = [
            _claim(f"agent-{ada}", "1Gi", _agent_labels(ada)),
            _claim("data-postgres-app-0", "10Gi"),
            _claim("storage-prometheus-server-0", "10Gi"),
        ]
        k8s.list_pods.return_value = [
            _mounting_pod(f"agent-{ada}-0", f"agent-{ada}", _agent_labels(ada), node="node-a"),
            _mounting_pod("postgres-app-0", "data-postgres-app-0", node="node-a"),
            _mounting_pod("prometheus-server-0", "storage-prometheus-server-0", node="node-b"),
        ]
        k8s.kubelet_stats_summary.side_effect = ApiException(status=403, reason="Forbidden")
        _prometheus(context).query.side_effect = _answer_platform(
            [
                *_sidecar_gauges("data-postgres-app-0", size=10 * _GiB, used=int(9.5 * _GiB)),
                # Storage that doesn't enforce sizes: the node's disk, not the claim.
                *_sidecar_gauges("storage-prometheus-server-0", size=200 * _GiB, used=160 * _GiB),
            ]
        )

        usage = _health_service(context).platform_volume_usage()

        # Only the platform's volumes, never an Agent's.
        by_name = {row.name: row for row in usage.volumes}
        assert_that(list(by_name), contains_inanyorder("data-postgres-app-0", "storage-prometheus-server-0"))
        assert_that(by_name["data-postgres-app-0"].level, equal_to(VolumeUsageLevel.CRITICAL))
        assert_that(by_name["storage-prometheus-server-0"].level, equal_to(VolumeUsageLevel.NOT_MEASURED))
        (disk,) = usage.nodes
        assert_that(disk.node, equal_to("node-b"))
        assert_that(disk.used_ratio, equal_to(0.8))
        assert_that(disk.level, equal_to(VolumeUsageLevel.WARNING))


@pytest.mark.parametrize("failing", ["pods", "claims", "prometheus"])
def test_a_failed_platform_read_is_raised_rather_than_reported_as_nothing_measured(failing):
    with given([*_BASE_GIVEN, *_platform_admin(f"env-admin-pv-{failing}@example.com")]) as context:
        _quiet_cluster(context)
        k8s = _cluster(context)
        k8s.list_pvcs.return_value = [_claim("data-postgres-app-0", "10Gi")]
        k8s.list_pods.return_value = [_mounting_pod("postgres-app-0", "data-postgres-app-0")]
        if failing == "pods":
            k8s.list_pods.side_effect = ApiException(status=500, reason="Internal Server Error")
        elif failing == "claims":
            k8s.list_pvcs.side_effect = ApiException(status=500, reason="Internal Server Error")
        else:

            def answer(promql: str, at):
                if "platform_volume" in promql:
                    raise PrometheusError("Prometheus request failed: ReadTimeout")
                return []

            _prometheus(context).query.side_effect = answer

        with pytest.raises((ApiException, PrometheusError)):
            _health_service(context).platform_volume_usage()
