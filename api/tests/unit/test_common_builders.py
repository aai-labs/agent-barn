from uuid import UUID

from hamcrest import assert_that, equal_to, has_entries, none

from api.domains.agents.builders import build_pvc
from api.domains.agents.builders.common import build_service

_AGENT_ID = UUID("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
_ORG_ID = UUID("11111111-2222-3333-4444-555555555555")
_NS = "agent-farm"


def test_build_pvc_sets_storage_class_when_provided():
    pvc = build_pvc(_AGENT_ID, _ORG_ID, _NS, "rook-ceph-block-main", storage="1Gi")
    assert_that(pvc.spec.storage_class_name, equal_to("rook-ceph-block-main"))


def test_build_pvc_omits_storage_class_when_none():
    pvc = build_pvc(_AGENT_ID, _ORG_ID, _NS, storage="1Gi")
    assert_that(pvc.spec.storage_class_name, none())


def test_build_pvc_treats_empty_string_as_cluster_default():
    pvc = build_pvc(_AGENT_ID, _ORG_ID, _NS, "", storage="1Gi")
    assert_that(pvc.spec.storage_class_name, none())


def test_build_pvc_requests_the_storage_it_is_given():
    pvc = build_pvc(_AGENT_ID, _ORG_ID, _NS, storage="20Gi")
    assert_that(pvc.spec.resources.requests, equal_to({"storage": "20Gi"}))


def test_labels_include_stable_agent_component_label():
    service = build_service(_AGENT_ID, _ORG_ID, _NS)
    assert_that(
        service.metadata.labels,
        has_entries(
            {
                "app": f"agent-{_AGENT_ID}",
                "org-id": str(_ORG_ID),
                "agentbarn.io/component": "agent",
            }
        ),
    )
    pvc = build_pvc(_AGENT_ID, _ORG_ID, _NS, storage="1Gi")
    assert_that(pvc.metadata.labels, has_entries({"agentbarn.io/component": "agent"}))


def test_service_selector_stays_on_app_label_only():
    service = build_service(_AGENT_ID, _ORG_ID, _NS)
    assert_that(service.spec.selector, equal_to({"app": f"agent-{_AGENT_ID}"}))


def test_service_exposes_the_private_teams_webhook_only_when_requested():
    ordinary = build_service(_AGENT_ID, _ORG_ID, _NS)
    teams = build_service(_AGENT_ID, _ORG_ID, _NS, include_webhook_port=True)

    assert [port.name for port in ordinary.spec.ports] == ["gateway", "healthz", "triggers"]
    assert [(port.name, port.port, port.target_port) for port in teams.spec.ports] == [
        ("gateway", 80, 8080),
        ("healthz", 8081, 8081),
        ("triggers", 8082, 8082),
        ("webhook", 3978, 3978),
    ]


def test_service_exposes_the_private_telegram_webhook_only_when_requested():
    service = build_service(_AGENT_ID, _ORG_ID, _NS, include_telegram_webhook_port=True)

    assert [(port.name, port.port, port.target_port) for port in service.spec.ports][-1] == (
        "tg-webhook",
        8443,
        8443,
    )


def test_build_service_carries_org_name_slug_label():
    service = build_service(_AGENT_ID, _ORG_ID, _NS, org_name="Secure Capital Solutions!")
    assert_that(
        service.metadata.labels["org-name"],
        equal_to("secure-capital-solutions"),
    )


def test_build_service_org_name_falls_back_to_org_id():
    for empty_name in ("", "!!!"):
        service = build_service(_AGENT_ID, _ORG_ID, _NS, org_name=empty_name)
        assert_that(
            service.metadata.labels["org-name"],
            equal_to(str(_ORG_ID)),
        )


def test_build_service_carries_agent_name_slug_label():
    service = build_service(_AGENT_ID, _ORG_ID, _NS, agent_name="Naria the 2nd!")
    assert_that(
        service.metadata.labels["agent-name"],
        equal_to("naria-the-2nd"),
    )


def test_build_service_agent_name_falls_back_to_agent_id():
    for empty_name in ("", "!!!"):
        service = build_service(_AGENT_ID, _ORG_ID, _NS, agent_name=empty_name)
        assert_that(
            service.metadata.labels["agent-name"],
            equal_to(str(_AGENT_ID)),
        )


def test_build_service_org_name_slug_fits_k8s_label_limits():
    service = build_service(_AGENT_ID, _ORG_ID, _NS, org_name="Org " + "x" * 100 + " Ltd")
    slug = service.metadata.labels["org-name"]
    assert_that(len(slug) <= 63, equal_to(True))
    assert_that(slug.endswith("-"), equal_to(False))
    assert_that(slug.startswith("-"), equal_to(False))


def test_labels_carry_the_runtime_so_metrics_can_split_hermes_from_openclaw():
    """Container memory series are only actionable per-runtime: a Hermes pod over
    1Gi is unbounded context growth, an OpenClaw pod over 1Gi is V8 filling the
    heap its cgroup limit allows. Without this label the two are indistinguishable
    in Grafana and get the opposite fix."""
    service = build_service(_AGENT_ID, _ORG_ID, _NS, runtime="openclaw")
    assert_that(service.metadata.labels, has_entries({"agentbarn.io/runtime": "openclaw"}))

    pvc = build_pvc(_AGENT_ID, _ORG_ID, _NS, runtime="hermes", storage="1Gi")
    assert_that(pvc.metadata.labels, has_entries({"agentbarn.io/runtime": "hermes"}))


def test_labels_omit_runtime_when_not_supplied():
    """The label is additive: existing callers that pass no runtime must keep
    producing exactly the labels they did before."""
    service = build_service(_AGENT_ID, _ORG_ID, _NS)
    assert_that("agentbarn.io/runtime" in service.metadata.labels, equal_to(False))
