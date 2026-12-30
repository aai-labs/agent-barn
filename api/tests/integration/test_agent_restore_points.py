import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import cast
from unittest.mock import patch

import pytest
from fastapi import HTTPException, status
from hamcrest import (
    assert_that,
    calling,
    contains_string,
    equal_to,
    has_entries,
    has_item,
    has_key,
    has_length,
    is_not,
    none,
    not_none,
    raises,
)
from kubernetes.client import (
    V1Job,
    V1JobCondition,
    V1JobSpec,
    V1JobStatus,
    V1ObjectMeta,
    V1PersistentVolumeClaimVolumeSource,
    V1PodSpec,
    V1PodTemplateSpec,
    V1Volume,
)
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col

from api.domains.agent_storage_sizes.models import GIB, AgentStorageSize
from api.domains.agents.authorization import AgentAuthorization
from api.domains.agents.builders.restore_point import (
    COMPONENT_LABEL,
    COMPONENT_LABEL_KEY,
    RESTORE_POINT_ID_LABEL_KEY,
)
from api.domains.agents.models import (
    Agent,
    AgentRestorePoint,
    AgentStatus,
    AgentType,
    CommandApprovalMode,
    RestorePointOrigin,
    RestorePointStatus,
)
from api.domains.agents.repository import AgentRepository
from api.domains.agents.restore_point_job import EXIT_BACKUP_FAILED, EXIT_RESTORE_FAILED, EXIT_RESTORE_TOO_LARGE
from api.domains.agents.service import AgentService
from api.domains.auth.models import CurrentUserContext
from api.domains.events.catalog import (
    AGENT_RESTORE_POINT_CREATED,
    AGENT_RESTORE_POINT_DELETED,
    AGENT_RESTORE_POINT_RESTORED,
    AGENT_TEMPLATE_OVERRIDE_SELECTED,
    EVENT_REGISTRY,
    SECURITY_AUDIT_HANDLER,
)
from api.domains.events.dispatch import EventDeliveryDispatcher
from api.domains.events.models import ActorIdentity, ActorIdentityType, EventScope, OutboxMessage
from api.domains.llm_providers.models import OPENROUTER_CONNECTION_ID, LlmProviderConnection, OrganizationAccess
from api.domains.restore_points.constants import (
    RESTORE_POINT_RECONCILIATION_BATCH_SIZE,
    RESTORE_POINT_RECONCILIATION_MISSING_VOLUME_LIMIT,
    RESTORE_POINT_RECONCILIATION_STALE_SECONDS,
)
from api.domains.restore_points.models import AgentRestorePointCreate, AgentRestorePointRestore
from api.domains.restore_points.reconciliation import RestorePointReconciler
from api.domains.restore_points.repository import RestorePointRepository
from api.domains.restore_points.service import RestorePointService
from api.domains.templates.models import AgentTemplate
from api.domains.templates.repository import TemplateRepository
from api.infrastructure.kubernetes import KubernetesClient
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.tests.core.givenpy import given, then, when
from api.tests.core.modules import (
    create_test_client,
    prepare_api_server,
    prepare_injector,
    set_env_variable,
)
from api.tests.steps.agent import (
    FAKE_LITELLM_KEY,
    TEST_ENCRYPTION_KEY,
    MockK8sModule,
    MockLiteLLMModule,
    skill_is_assigned_to_agent,
    there_is_a_skill,
    there_is_an_agent,
    use_org_for_auth,
)
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.organization import (
    there_is_an_organization_with_user_and_access_token,
)
from api.tests.steps.template import there_is_a_template

_BASE = "/api/v1/organizations/{organization_id}/agents"

_TERMINATION_TIMEOUT = "api.domains.restore_points.service.RESTORE_POINT_POD_TERMINATION_TIMEOUT_SECONDS"
_TERMINATION_POLL = "api.domains.restore_points.service.RESTORE_POINT_POD_TERMINATION_POLL_SECONDS"

_GIVEN = [
    set_env_variable(
        {
            "AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY,
            "LITELLM_BASE_URL": "http://litellm:4000",
            "LITELLM_SECRET_NAME": "litellm",
            "AGENT_DEFAULT_MODEL": "litellm/openrouter/gpt-5-mini",
            "AGENT_LITELLM_BASE_URL": "http://litellm:4000",
            "API_IMAGE": "registry.example.com/agentbarn-api:test",
            "RESTORE_POINT_MAX_PER_AGENT": "2",
        }
    ),
    prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
    prepare_api_server(),
    create_test_client(),
    database_repo_is_ready(),
    database_is_clean(),
    there_is_an_organization_with_user_and_access_token(),
    use_org_for_auth(),
]


def _auth(context) -> dict:
    return {"Authorization": f"Bearer {context.access_token}"}


def _url(context) -> str:
    return f"{_BASE}/{context.agent.id}/restore-points"


def _seed(context, *, status_value=RestorePointStatus.READY, origin=RestorePointOrigin.MANUAL, label=None):
    repository: RestorePointRepository = context.injector.get(RestorePointRepository)
    return repository.save(
        AgentRestorePoint(
            agent_id=context.agent.id,
            label=label,
            status=status_value,
            origin=origin,
            agent_type=context.agent.agent_type,
            pvc_name=f"restore-point-{uuid.uuid4()}",
            config_manifest={},
        )
    )


def test_create_restore_point_without_auth_returns_401():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        with when("I capture without auth"):
            response = context.client.post(_url(context), json={})

        with then("it returns 401"):
            assert_that(response.status_code, equal_to(status.HTTP_401_UNAUTHORIZED))


def test_create_restore_point_on_a_stopped_agent_returns_202_pending():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        with when("I capture a restore point"):
            response = context.client.post(_url(context), json={"label": "before change"}, headers=_auth(context))

        with then("it is accepted and starts pending"):
            assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))
            body = response.json()
            assert_that(body["status"], equal_to(RestorePointStatus.PENDING.value))
            assert_that(body["origin"], equal_to(RestorePointOrigin.MANUAL.value))
            assert_that(body["label"], equal_to("before change"))
            assert_that(body["captured_at"], none())


def test_create_restore_point_provisions_a_volume_and_a_job():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        with when("I capture a restore point"):
            context.client.post(_url(context), json={}, headers=_auth(context))

        with then("a destination volume and a capture job are created"):
            k8s = context.injector.get(KubernetesClient)
            assert_that(k8s.create_pvc.called, equal_to(True))
            assert_that(k8s.create_job.called, equal_to(True))


def _backup_volume_request(context) -> str:
    claim = context.injector.get(KubernetesClient).create_pvc.call_args.args[1]
    return claim.spec.resources.requests["storage"]


def _with_storage(context, *, size_gibibytes: int | None = None, has_gibibytes: int | None = None) -> None:
    delegate = context.injector.get(PostgresRepositoryDelegate)
    agent = delegate.find_by_id(Agent, context.agent.id)
    if size_gibibytes is not None:
        size = AgentStorageSize(name=f"{size_gibibytes} GiB", storage_bytes=size_gibibytes * GIB)
        delegate.save(size)
        agent.agent_storage_size_id = size.id
    if has_gibibytes is not None:
        agent.provisioned_storage_bytes = has_gibibytes * GIB
    delegate.save(agent)


@pytest.mark.parametrize(
    ("size_gibibytes", "has_gibibytes", "expected"),
    [
        (None, None, "1792Mi"),
        (20, None, "23040Mi"),
        (20, 1, "23040Mi"),
        (None, 50, "56832Mi"),
    ],
    ids=["default", "its-size", "its-size-over-what-it-has", "what-it-has-over-its-size"],
)
def test_a_backup_volume_holds_the_agents_storage_and_a_margin(size_gibibytes, has_gibibytes, expected):
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        _with_storage(context, size_gibibytes=size_gibibytes, has_gibibytes=has_gibibytes)

        with when("I capture a restore point"):
            context.client.post(_url(context), json={}, headers=_auth(context))

        with then("its volume holds the Agent's storage, a tenth more and 512Mi, rounded up to 256Mi"):
            assert_that(_backup_volume_request(context), equal_to(expected))


def test_a_backup_volume_is_never_below_the_restore_point_size():
    with given(
        [
            *_GIVEN[:1],
            set_env_variable({"RESTORE_POINT_SIZE": "5Gi"}),
            *_GIVEN[1:],
            there_is_an_agent(status=AgentStatus.STOPPED),
        ]
    ) as context:
        with when("I capture a restore point of an Agent on the 1 GiB default"):
            context.client.post(_url(context), json={}, headers=_auth(context))

        with then("its volume gets the configured restore point size"):
            assert_that(_backup_volume_request(context), equal_to("5Gi"))


def test_create_restore_point_on_a_running_agent_returns_409():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        with when("I capture while the agent runs"):
            response = context.client.post(_url(context), json={}, headers=_auth(context))

        with then("it is refused"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))


def test_create_restore_point_on_a_never_started_agent_returns_409():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        context.injector.get(KubernetesClient).get_pvc.return_value = None

        with when("I capture an agent that has never run"):
            response = context.client.post(_url(context), json={}, headers=_auth(context))

        with then("it is refused with a distinct message"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
            assert_that(response.json()["detail"], contains_string("never run"))


def test_create_restore_point_while_one_is_in_flight_returns_409():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        _seed(context, status_value=RestorePointStatus.CAPTURING)

        with when("I capture again"):
            response = context.client.post(_url(context), json={}, headers=_auth(context))

        with then("it is refused"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))


def test_create_restore_point_at_the_cap_returns_409_naming_the_count():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        _seed(context)
        _seed(context)

        with when("I capture beyond the cap"):
            response = context.client.post(_url(context), json={}, headers=_auth(context))

        with then("the message names the cap and the count"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
            assert_that(response.json()["detail"], contains_string("2 of 2"))


def test_pre_restore_rows_do_not_count_against_the_cap():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        _seed(context, origin=RestorePointOrigin.PRE_RESTORE)
        _seed(context, origin=RestorePointOrigin.PRE_RESTORE)

        with when("I capture with only system-created rows present"):
            response = context.client.post(_url(context), json={}, headers=_auth(context))

        with then("it is accepted"):
            assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))


def test_list_restore_points_returns_newest_first():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        _seed(context, label="older")
        newer = _seed(context, label="newer")

        with when("I list restore points"):
            response = context.client.get(_url(context), headers=_auth(context))

        with then("the newest is first"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            body = response.json()
            assert_that(body["items"], has_length(2))
            assert_that(body["items"][0]["id"], equal_to(str(newer.id)))


def test_list_restore_points_reports_the_cap_and_the_manual_count():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        _seed(context)
        _seed(context, origin=RestorePointOrigin.PRE_RESTORE)
        _seed(context, status_value=RestorePointStatus.FAILED)

        with when("I list restore points"):
            response = context.client.get(_url(context), headers=_auth(context))

        with then("the count excludes what the cap excludes, unlike the page total"):
            body = response.json()
            assert_that(body["total"], equal_to(3))
            assert_that(body["cap"], equal_to(2))
            assert_that(body["manual_count"], equal_to(1))


def test_capture_records_the_template_pin_in_the_config_manifest():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        pinned = context.injector.get(TemplateRepository).get_pinned_template(context.agent)

        with when("I capture a restore point"):
            response = context.client.post(_url(context), json={}, headers=_auth(context))

        with then("the manifest names the version the Agent was pinned to"):
            manifest = response.json()["config_manifest"]
            assert_that(manifest["template_key"], equal_to(pinned.template_key))
            assert_that(manifest["template_version"], equal_to(1))
            assert_that(manifest["template_selection_type"], equal_to("organization"))
            assert_that(manifest["override_version"], none())


def test_capture_records_skill_pins_in_the_config_manifest():
    with given(
        [
            *_GIVEN,
            there_is_an_agent(status=AgentStatus.STOPPED),
            there_is_a_skill(name="Calendar"),
            skill_is_assigned_to_agent(),
        ]
    ) as context:
        with when("I capture a restore point"):
            response = context.client.post(_url(context), json={}, headers=_auth(context))

        with then("each assigned skill is recorded with the version it was pinned to"):
            skills = response.json()["config_manifest"]["skills"]
            assert_that(skills, has_length(1))
            assert_that(skills[0]["skill_id"], equal_to(str(context.skill.id)))
            assert_that(skills[0]["name"], equal_to("Calendar"))
            assert_that(skills[0]["pinned_version"], equal_to(1))


def test_config_manifest_holds_no_credentials():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        with when("I capture a restore point"):
            response = context.client.post(_url(context), json={}, headers=_auth(context))

        with then("nothing secret rides along in the display record"):
            manifest = response.json()["config_manifest"]
            serialized = json.dumps(manifest)
            assert_that(serialized, is_not(contains_string(FAKE_LITELLM_KEY)))
            assert_that(serialized, is_not(contains_string(TEST_ENCRYPTION_KEY)))


def test_list_restore_points_for_an_unknown_agent_returns_404():
    with given(_GIVEN) as context:
        with when("I list for an unknown agent"):
            response = context.client.get(f"{_BASE}/{uuid.uuid4()}/restore-points", headers=_auth(context))

        with then("it returns 404"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_get_restore_point_returns_the_row():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        seeded = _seed(context, label="named")

        with when("I read it"):
            response = context.client.get(f"{_url(context)}/{seeded.id}", headers=_auth(context))

        with then("it returns the restore point"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json()["label"], equal_to("named"))


def test_get_unknown_restore_point_returns_404():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        with when("I read an unknown restore point"):
            response = context.client.get(f"{_url(context)}/{uuid.uuid4()}", headers=_auth(context))

        with then("it returns 404"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_a_second_active_capture_is_refused_by_the_database_not_only_the_service():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        _seed(context, status_value=RestorePointStatus.PENDING)

        with when("a second active capture row is written directly through the repository"):

            def _write_second():
                _seed(context, status_value=RestorePointStatus.CAPTURING)

        with then("the partial unique index rejects it"):
            assert_that(calling(_write_second), raises(IntegrityError))


def test_a_restoring_row_may_coexist_with_an_active_capture():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        _seed(context, status_value=RestorePointStatus.RESTORING)

        with when("a pre-restore capture is written alongside it"):
            second = _seed(context, status_value=RestorePointStatus.PENDING, origin=RestorePointOrigin.PRE_RESTORE)

        with then("the index permits it, because restore holds both rows at once"):
            assert_that(second.id, not_none())


def _job_mounting(name: str, labelled_for: str, *claim_names: str) -> V1Job:
    volumes = [
        V1Volume(name=f"volume-{index}", persistent_volume_claim=V1PersistentVolumeClaimVolumeSource(claim_name=claim))
        for index, claim in enumerate(claim_names)
    ]
    labels = {COMPONENT_LABEL_KEY: COMPONENT_LABEL, RESTORE_POINT_ID_LABEL_KEY: labelled_for}
    return V1Job(
        metadata=V1ObjectMeta(name=name, labels=labels),
        spec=V1JobSpec(template=V1PodTemplateSpec(spec=V1PodSpec(containers=[], volumes=volumes))),
    )


def _cluster_with(k8s, jobs: list[V1Job]) -> None:
    """List Jobs the way the cluster does: only those carrying every label the selector asks for."""

    def list_jobs(namespace: str, label_selector: str = "") -> list[V1Job]:
        wanted = dict(term.split("=", 1) for term in label_selector.split(",") if term)
        return [job for job in jobs if all(job.metadata.labels.get(k) == v for k, v in wanted.items())]

    k8s.list_jobs.side_effect = list_jobs


def _job_with(status_kwargs) -> V1Job:
    return V1Job(status=V1JobStatus(**status_kwargs))


def _failed_status(reason: str | None = "BackoffLimitExceeded") -> V1JobStatus:
    """A Job that has given up, as the cluster reports it once it has no tries left."""
    return V1JobStatus(failed=1, conditions=[V1JobCondition(type="Failed", status="True", reason=reason)])


def _reconcilable(context, job_name="rp-cap-test"):
    repository: RestorePointRepository = context.injector.get(RestorePointRepository)
    row = _seed(context, status_value=RestorePointStatus.PENDING)
    row.job_name = job_name
    return repository.save(row)


def _backdate(context, restore_point_id) -> None:
    engine = context.injector.get(PostgresRepositoryDelegate).engine
    with Session(engine) as session:
        session.exec(
            update(AgentRestorePoint)
            .where(col(AgentRestorePoint.id) == restore_point_id)
            .values(updated_at=datetime.now(UTC) - timedelta(hours=1))
        )
        session.commit()


def test_a_succeeded_job_moves_the_row_to_ready_with_its_manifest():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        seeded = _reconcilable(context)
        k8s = context.injector.get(KubernetesClient)
        k8s.get_job.return_value = _job_with({"succeeded": 1})
        k8s.read_job_logs.return_value = '{"bytes": 4096, "file_count": 12}\n'

        with when("I read the restore point"):
            body = context.client.get(f"{_url(context)}/{seeded.id}", headers=_auth(context)).json()

        with then("it is ready and carries the archive measurements"):
            assert_that(body["status"], equal_to(RestorePointStatus.READY.value))
            assert_that(body["archive_bytes"], equal_to(4096))
            assert_that(body["file_count"], equal_to(12))
            assert_that(body["captured_at"], not_none())


def test_a_ready_row_carries_how_much_its_files_take_once_restored():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        seeded = _reconcilable(context)
        k8s = context.injector.get(KubernetesClient)
        k8s.get_job.return_value = _job_with({"succeeded": 1})
        k8s.read_job_logs.return_value = '{"bytes": 4096, "file_count": 12, "content_bytes": 6442450944}\n'

        with when("I read the restore point"):
            body = context.client.get(f"{_url(context)}/{seeded.id}", headers=_auth(context)).json()

        with then("it says how much its files take on a volume, not just the compressed archive"):
            assert_that(body["status"], equal_to(RestorePointStatus.READY.value))
            assert_that(body["content_bytes"], equal_to(6442450944))


def test_a_manifest_without_content_bytes_leaves_it_unknown():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        seeded = _reconcilable(context)
        k8s = context.injector.get(KubernetesClient)
        k8s.get_job.return_value = _job_with({"succeeded": 1})
        k8s.read_job_logs.return_value = '{"bytes": 4096, "file_count": 12}\n'

        with when("I read a capture from a Job that did not measure its files"):
            body = context.client.get(f"{_url(context)}/{seeded.id}", headers=_auth(context)).json()

        with then("how much they take is unknown, not zero"):
            assert_that(body["content_bytes"], none())


def test_a_ready_row_carries_the_files_that_changed_while_it_was_taken():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        seeded = _reconcilable(context)
        k8s = context.injector.get(KubernetesClient)
        k8s.get_job.return_value = _job_with({"succeeded": 1})
        k8s.read_job_logs.return_value = '{"bytes": 4096, "file_count": 12, "skipped": 1, "changed": 2}\n'

        with when("I read a snapshot taken while the Agent wrote to its files"):
            body = context.client.get(f"{_url(context)}/{seeded.id}", headers=_auth(context)).json()

        with then("it says how many files shrank or vanished mid-capture"):
            assert_that(body["status"], equal_to(RestorePointStatus.READY.value))
            assert_that(body["changed_file_count"], equal_to(2))
            assert_that(body["skipped_file_count"], equal_to(1))


def test_a_manifest_without_change_counts_leaves_them_unknown():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        seeded = _reconcilable(context)
        k8s = context.injector.get(KubernetesClient)
        k8s.get_job.return_value = _job_with({"succeeded": 1})
        k8s.read_job_logs.return_value = '{"bytes": 4096, "file_count": 12}\n'

        with when("I read a capture from a Job that did not count changed files"):
            body = context.client.get(f"{_url(context)}/{seeded.id}", headers=_auth(context)).json()

        with then("the change counts are unknown, not zero"):
            assert_that(body["changed_file_count"], none())
            assert_that(body["skipped_file_count"], none())


def test_an_empty_archive_is_ready_not_failed():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        seeded = _reconcilable(context)
        k8s = context.injector.get(KubernetesClient)
        k8s.get_job.return_value = _job_with({"succeeded": 1})
        k8s.read_job_logs.return_value = '{"bytes": 120, "file_count": 0}'

        with when("I read a capture whose volume held only excluded state"):
            body = context.client.get(f"{_url(context)}/{seeded.id}", headers=_auth(context)).json()

        with then("it is ready with a zero file count"):
            assert_that(body["status"], equal_to(RestorePointStatus.READY.value))
            assert_that(body["file_count"], equal_to(0))


def test_a_failed_job_moves_the_row_to_failed_with_a_bounded_reason():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        seeded = _reconcilable(context)
        k8s = context.injector.get(KubernetesClient)
        k8s.get_job.return_value = V1Job(status=_failed_status())
        k8s.read_job_logs.return_value = "x" * 5000

        with when("I read the restore point"):
            body = context.client.get(f"{_url(context)}/{seeded.id}", headers=_auth(context)).json()

        with then("it is failed and the reason fits the column"):
            assert_that(body["status"], equal_to(RestorePointStatus.FAILED.value))
            assert_that(len(body["failure_reason"]), equal_to(500))


@pytest.mark.parametrize("active", [None, 1], ids=["between tries", "second try running"])
def test_a_capture_with_a_try_left_is_not_failed(active):
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        seeded = _reconcilable(context)
        k8s = context.injector.get(KubernetesClient)
        k8s.get_job.return_value = _job_with({"failed": 1, "active": active})
        k8s.read_job_logs.return_value = "the first try failed"
        k8s.delete_pvc.reset_mock()

        with when("the first try failed and I read the restore point before the second has ended"):
            body = context.client.get(f"{_url(context)}/{seeded.id}", headers=_auth(context)).json()

        with then("it is still under way and the volume it writes into is kept"):
            assert_that(body["status"] != RestorePointStatus.FAILED.value, equal_to(True))
            assert_that(k8s.delete_pvc.called, equal_to(False))


def test_a_failed_capture_releases_its_destination_volume():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        seeded = _reconcilable(context)
        k8s = context.injector.get(KubernetesClient)
        k8s.get_job.return_value = V1Job(status=_failed_status())
        k8s.read_job_logs.return_value = "capture failed"
        k8s.delete_pvc.reset_mock()

        with when("the capture job failed"):
            context.client.get(f"{_url(context)}/{seeded.id}", headers=_auth(context))

        with then("the volume it was writing into is reclaimed"):
            deleted = [call.args[0] for call in k8s.delete_pvc.call_args_list if call.args]
            assert_that(deleted, has_item(seeded.pvc_name))


def test_a_failed_capture_reports_the_exception_without_its_module_path():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        seeded = _reconcilable(context)
        k8s = context.injector.get(KubernetesClient)
        k8s.get_job.return_value = V1Job(status=_failed_status())
        k8s.read_job_logs.return_value = (
            "Traceback (most recent call last):\n"
            "api.domains.agents.restore_point_job.DestinationFullError: the volume is full\n"
        )

        with when("the capture job failed with a Python exception"):
            body = context.client.get(f"{_url(context)}/{seeded.id}", headers=_auth(context)).json()

        with then("the reason names the exception but not the module it lives in"):
            assert_that(body["failure_reason"], equal_to("DestinationFullError: the volume is full"))


def test_failed_captures_do_not_consume_the_per_agent_cap():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        _seed(context, status_value=RestorePointStatus.FAILED)
        _seed(context, status_value=RestorePointStatus.FAILED)

        with when("I capture after two failures at a cap of two"):
            response = context.client.post(_url(context), json={}, headers=_auth(context))

        with then("failures do not lock the Agent out of capturing"):
            assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))


def test_a_row_whose_job_is_not_created_yet_is_left_for_the_next_read():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        seeded = _reconcilable(context)
        context.injector.get(KubernetesClient).get_job.return_value = None

        with when("a read lands between the row being committed and its job being created"):
            body = context.client.get(f"{_url(context)}/{seeded.id}", headers=_auth(context)).json()

        with then("the row is not failed and its volume is not released"):
            assert_that(body["status"], equal_to(RestorePointStatus.PENDING.value))
            assert_that(context.injector.get(KubernetesClient).delete_pvc.called, equal_to(False))


def test_a_restoring_row_that_lost_track_of_its_job_keeps_its_archive_volume():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        target = _seed(context, status_value=RestorePointStatus.RESTORING)
        _backdate(context, target.id)
        k8s = context.injector.get(KubernetesClient)
        k8s.delete_pvc.reset_mock()

        with when("a restoring row with no job name is reconciled"):
            body = context.client.get(f"{_url(context)}/{target.id}", headers=_auth(context)).json()

        with then("it fails without deleting the archive a retry would read from"):
            assert_that(body["status"], equal_to(RestorePointStatus.FAILED.value))
            deleted = [call.args[0] for call in k8s.delete_pvc.call_args_list if call.args]
            assert_that(deleted, is_not(has_item(target.pvc_name)))


def test_the_restoring_transition_records_its_job_name_in_the_same_write():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        target = _seed(context, status_value=RestorePointStatus.READY)
        repository: RestorePointRepository = context.injector.get(RestorePointRepository)
        actor = ActorIdentity(type=ActorIdentityType.USER, id=context.user.id)
        payload = {
            "organization_id": context.organization.id,
            "agent_id": context.agent.id,
            "agent_name": context.agent.name,
            "restore_point_id": target.id,
            "origin": target.origin,
        }

        with when("the target is moved to restoring"):
            result = repository.update_status_with_event(
                target.id,
                RestorePointStatus.RESTORING,
                from_statuses=(RestorePointStatus.READY,),
                job_name="rp-res-atomic",
                event_name=AGENT_RESTORE_POINT_RESTORED,
                actor=actor,
                payload=payload,
            )

        with then("no reader can observe the row restoring without its job name"):
            assert result is not None
            assert_that(result.restore_point.status, equal_to(RestorePointStatus.RESTORING))
            assert_that(result.restore_point.job_name, equal_to("rp-res-atomic"))


def test_a_vanished_job_does_not_leave_the_row_stuck_forever():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        seeded = _reconcilable(context)
        _backdate(context, seeded.id)
        context.injector.get(KubernetesClient).get_job.return_value = None

        with when("the job has been ttl-reaped before anyone looked"):
            body = context.client.get(f"{_url(context)}/{seeded.id}", headers=_auth(context)).json()

        with then("the row becomes terminal instead of blocking the agent forever"):
            assert_that(body["status"], equal_to(RestorePointStatus.FAILED.value))


def test_an_active_job_moves_pending_to_capturing():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        seeded = _reconcilable(context)
        context.injector.get(KubernetesClient).get_job.return_value = _job_with({"active": 1})

        with when("I read while the job runs"):
            body = context.client.get(f"{_url(context)}/{seeded.id}", headers=_auth(context)).json()

        with then("it reports capturing"):
            assert_that(body["status"], equal_to(RestorePointStatus.CAPTURING.value))


def test_a_reconciliation_failure_never_fails_the_read():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        seeded = _reconcilable(context)
        context.injector.get(KubernetesClient).get_job.side_effect = RuntimeError("cluster unreachable")

        with when("the cluster cannot be reached"):
            response = context.client.get(f"{_url(context)}/{seeded.id}", headers=_auth(context))

        with then("the last known status is still served"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json()["status"], equal_to(RestorePointStatus.PENDING.value))


def _restore_url(context, restore_point_id) -> str:
    return f"{_url(context)}/{restore_point_id}/restore"


def test_restore_creates_a_pre_restore_backup_and_marks_the_target_restoring():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        target = _seed(context, status_value=RestorePointStatus.READY)

        with when("I restore it"):
            response = context.client.post(_restore_url(context, target.id), headers=_auth(context))

        with then("a safety net is created and the target is marked restoring"):
            assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))
            assert_that(response.json()["status"], equal_to(RestorePointStatus.RESTORING.value))

            listed = context.client.get(_url(context), headers=_auth(context)).json()["items"]
            origins = [item["origin"] for item in listed]
            assert_that(origins, has_item(RestorePointOrigin.PRE_RESTORE.value))


def test_restore_runs_a_single_job_serving_both_rows():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        target = _seed(context, status_value=RestorePointStatus.READY)
        k8s = context.injector.get(KubernetesClient)
        k8s.create_job.reset_mock()

        with when("I restore it"):
            context.client.post(_restore_url(context, target.id), headers=_auth(context))

        with then("exactly one job is created"):
            assert_that(k8s.create_job.call_count, equal_to(1))


def test_restore_without_backup_takes_no_backup_and_says_so_in_the_audit_event():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        target = _seed(context, status_value=RestorePointStatus.READY)
        k8s = context.injector.get(KubernetesClient)
        k8s.create_job.reset_mock()

        with when("I restore it after choosing to go on without a backup"):
            response = context.client.post(
                _restore_url(context, target.id), json={"skip_backup": True}, headers=_auth(context)
            )

        with then("no backup row or volume is made and the Job has no backup volume"):
            assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))
            listed = context.client.get(_url(context), headers=_auth(context)).json()["items"]
            origins = [item["origin"] for item in listed]
            assert_that(origins, is_not(has_item(RestorePointOrigin.PRE_RESTORE.value)))
            job = k8s.create_job.call_args.args[1]
            env_names = {e.name for e in job.spec.template.spec.containers[0].env}
            assert_that("RESTORE_POINT_BACKUP" not in env_names, equal_to(True))

        with then("the restore event records that the backup was skipped"):
            messages = _outbox(context, AGENT_RESTORE_POINT_RESTORED)
            assert_that(messages, has_length(1))
            assert_that(messages[0].payload["backup_skipped"], equal_to(True))


def test_a_failed_extraction_without_a_backup_keeps_the_target_restorable():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        target = _seed(context, status_value=RestorePointStatus.READY)
        k8s = context.injector.get(KubernetesClient)
        context.client.post(_restore_url(context, target.id), json={"skip_backup": True}, headers=_auth(context))
        created = k8s.create_job.call_args.args[1]
        k8s.get_job.return_value = V1Job(metadata=created.metadata, spec=created.spec, status=_failed_status())
        k8s.get_pod_name_for_job.return_value = "rp-res-pod"
        k8s.get_job_exit_code.return_value = EXIT_RESTORE_FAILED
        k8s.read_job_logs.return_value = "restore failed: corrupt archive"
        k8s.delete_pvc.reset_mock()

        with when("the extraction fails and the user had skipped the backup"):
            rows = context.client.get(_url(context), headers=_auth(context)).json()["items"]

        with then("the target is ready to restore again, says why it failed, and keeps its volume"):
            assert_that(rows, has_length(1))
            assert_that(rows[0]["status"], equal_to(RestorePointStatus.READY.value))
            assert_that(rows[0]["failure_reason"], contains_string("corrupt archive"))
            assert_that(k8s.delete_pvc.called, equal_to(False))


def test_a_lost_restore_job_without_a_backup_keeps_the_target_restorable():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        target = _seed(context, status_value=RestorePointStatus.READY)
        k8s = context.injector.get(KubernetesClient)
        context.client.post(_restore_url(context, target.id), json={"skip_backup": True}, headers=_auth(context))
        _backdate(context, target.id)
        k8s.get_job.return_value = None
        k8s.delete_pvc.reset_mock()

        with when("the Job is deleted before anyone read how it ended"):
            row = context.client.get(f"{_url(context)}/{target.id}", headers=_auth(context)).json()

        with then("the target is ready to restore again and keeps its volume"):
            assert_that(row["status"], equal_to(RestorePointStatus.READY.value))
            assert_that(row["failure_reason"], contains_string("no longer available"))
            assert_that(k8s.delete_pvc.called, equal_to(False))


def test_restore_on_a_running_agent_returns_409():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        target = _seed(context, status_value=RestorePointStatus.READY)

        with when("I restore while the agent runs"):
            response = context.client.post(_restore_url(context, target.id), headers=_auth(context))

        with then("it is refused"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))


def test_restoring_a_non_ready_restore_point_returns_409():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        target = _seed(context, status_value=RestorePointStatus.FAILED)

        with when("I restore a failed restore point"):
            response = context.client.post(_restore_url(context, target.id), headers=_auth(context))

        with then("it is refused"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))


def test_restoring_an_unknown_restore_point_returns_404():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        with when("I restore an unknown restore point"):
            response = context.client.post(_restore_url(context, uuid.uuid4()), headers=_auth(context))

        with then("it returns 404"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_a_successful_restore_returns_the_target_to_ready_without_altering_its_archive():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        target = _seed(context, status_value=RestorePointStatus.READY)
        context.client.post(_restore_url(context, target.id), headers=_auth(context))

        k8s = context.injector.get(KubernetesClient)
        k8s.get_job.return_value = _job_with({"succeeded": 1})
        k8s.read_job_logs.return_value = '{"bytes": 999, "file_count": 3}'

        with when("the job succeeds and I read the rows"):
            items = context.client.get(_url(context), headers=_auth(context)).json()["items"]

        with then("the target is ready again and the backup carries the manifest"):
            by_origin = {item["origin"]: item for item in items}
            restored = by_origin[RestorePointOrigin.MANUAL.value]
            backup = by_origin[RestorePointOrigin.PRE_RESTORE.value]
            assert_that(restored["status"], equal_to(RestorePointStatus.READY.value))
            assert_that(restored["archive_bytes"], none())
            assert_that(backup["status"], equal_to(RestorePointStatus.READY.value))
            assert_that(backup["archive_bytes"], equal_to(999))


def test_a_failed_safety_net_leaves_the_target_intact():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        target = _seed(context, status_value=RestorePointStatus.READY)
        context.client.post(_restore_url(context, target.id), headers=_auth(context))

        k8s = context.injector.get(KubernetesClient)
        k8s.get_job.return_value = V1Job(status=_failed_status())
        k8s.get_job_exit_code.return_value = EXIT_BACKUP_FAILED
        k8s.read_job_logs.return_value = "pre-restore capture failed: disk full"

        with when("the safety net could not be taken"):
            items = context.client.get(_url(context), headers=_auth(context)).json()["items"]

        with then("the volume was never touched, so the target stays usable"):
            by_origin = {item["origin"]: item for item in items}
            assert_that(by_origin[RestorePointOrigin.MANUAL.value]["status"], equal_to(RestorePointStatus.READY.value))
            assert_that(
                by_origin[RestorePointOrigin.PRE_RESTORE.value]["status"], equal_to(RestorePointStatus.FAILED.value)
            )


def test_a_failed_extraction_keeps_the_safety_net_usable():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        target = _seed(context, status_value=RestorePointStatus.READY)
        context.client.post(_restore_url(context, target.id), headers=_auth(context))

        k8s = context.injector.get(KubernetesClient)
        k8s.get_job.return_value = V1Job(status=_failed_status())
        k8s.get_job_exit_code.return_value = EXIT_RESTORE_FAILED
        k8s.read_job_logs.return_value = '{"bytes": 500, "file_count": 2}\nrestore failed: corrupt archive'

        with when("the extraction failed after the safety net was taken"):
            items = context.client.get(_url(context), headers=_auth(context)).json()["items"]

        with then("the safety net is ready to roll back to and the failure is reported"):
            by_origin = {item["origin"]: item for item in items}
            assert_that(
                by_origin[RestorePointOrigin.PRE_RESTORE.value]["status"], equal_to(RestorePointStatus.READY.value)
            )
            assert_that(by_origin[RestorePointOrigin.MANUAL.value]["status"], equal_to(RestorePointStatus.FAILED.value))


def _restore_failed(context, *, pod=True, exit_code=None, logs=None, deadline=False):
    target = _seed(context, status_value=RestorePointStatus.READY)
    context.client.post(_restore_url(context, target.id), headers=_auth(context))
    failed = _failed_status("DeadlineExceeded") if deadline else _failed_status()
    k8s = context.injector.get(KubernetesClient)
    # The Job the service built, so the reconciler sees it ran a safety copy first.
    created = k8s.create_job.call_args.args[1]
    k8s.get_job.return_value = V1Job(spec=created.spec, status=failed)
    k8s.get_pod_name_for_job.return_value = "rp-res-pod" if pod else None
    k8s.get_job_exit_code.return_value = exit_code
    k8s.read_job_logs.return_value = logs
    k8s.delete_pvc.reset_mock()
    return target, k8s


def _rows_by_origin(context) -> dict:
    items = context.client.get(_url(context), headers=_auth(context)).json()["items"]
    return {item["origin"]: item for item in items}


def test_an_unknown_restore_outcome_releases_neither_volume():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        _, k8s = _restore_failed(context, pod=False)

        with when("the job's pod is gone so the failed phase cannot be established"):
            rows = _rows_by_origin(context)

        with then("both rows fail and no volume is deleted"):
            assert_that(rows[RestorePointOrigin.MANUAL.value]["status"], equal_to(RestorePointStatus.FAILED.value))
            assert_that(rows[RestorePointOrigin.PRE_RESTORE.value]["status"], equal_to(RestorePointStatus.FAILED.value))
            assert_that(k8s.delete_pvc.called, equal_to(False))


def test_a_restore_that_hit_its_deadline_keeps_the_backup_and_names_the_timeout_setting():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        _, k8s = _restore_failed(context, pod=False, deadline=True)

        with when("the job was killed by its deadline and its pod deleted"):
            rows = _rows_by_origin(context)

        with then("the backup volume is kept and the reason points at the right setting"):
            backup = rows[RestorePointOrigin.PRE_RESTORE.value]
            assert_that(backup["status"], equal_to(RestorePointStatus.FAILED.value))
            assert_that(backup["failure_reason"], contains_string("RESTORE_POINT_RESTORE_TIMEOUT_SECONDS"))
            assert_that(k8s.delete_pvc.called, equal_to(False))


def test_a_capture_that_hit_its_deadline_names_the_capture_timeout_setting():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        seeded = _reconcilable(context)
        k8s = context.injector.get(KubernetesClient)
        k8s.get_job.return_value = V1Job(
            status=V1JobStatus(
                failed=1,
                conditions=[V1JobCondition(type="Failed", status="True", reason="DeadlineExceeded")],
            )
        )
        k8s.read_job_logs.return_value = None

        with when("the capture job was killed by its deadline"):
            body = context.client.get(f"{_url(context)}/{seeded.id}", headers=_auth(context)).json()

        with then("the reason names the capture setting rather than pointing at logs that no longer exist"):
            assert_that(body["failure_reason"], contains_string("RESTORE_POINT_CAPTURE_TIMEOUT_SECONDS"))


def test_an_unexpected_exit_after_the_safety_net_keeps_the_backup():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        _restore_failed(context, exit_code=137, logs='{"bytes": 800, "file_count": 5}\n')

        with when("the pod was killed after printing its backup manifest"):
            rows = _rows_by_origin(context)

        with then("the manifest proves the backup finished, so it is kept ready"):
            backup = rows[RestorePointOrigin.PRE_RESTORE.value]
            assert_that(backup["status"], equal_to(RestorePointStatus.READY.value))
            assert_that(backup["archive_bytes"], equal_to(800))
            assert_that(rows[RestorePointOrigin.MANUAL.value]["status"], equal_to(RestorePointStatus.FAILED.value))


def test_an_unexpected_exit_before_the_safety_net_leaves_the_target_usable():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        _, k8s = _restore_failed(context, exit_code=137, logs="")

        with when("the pod was killed before printing any manifest"):
            rows = _rows_by_origin(context)

        with then("the wipe never ran, so the target is ready again and the empty backup is released"):
            assert_that(rows[RestorePointOrigin.MANUAL.value]["status"], equal_to(RestorePointStatus.READY.value))
            assert_that(rows[RestorePointOrigin.PRE_RESTORE.value]["status"], equal_to(RestorePointStatus.FAILED.value))
            assert_that(k8s.delete_pvc.called, equal_to(True))


def test_the_failure_reason_is_the_error_even_when_stderr_is_logged_before_the_manifest():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        _restore_failed(
            context,
            exit_code=3,
            logs='restore failed: corrupt archive\n{"bytes": 800, "file_count": 5}\n',
        )

        with when("the pod log recorded the stderr line ahead of the stdout manifest"):
            rows = _rows_by_origin(context)

        with then("the reported reason is the error, not the manifest"):
            target = rows[RestorePointOrigin.MANUAL.value]
            assert_that(target["failure_reason"], equal_to("restore failed: corrupt archive"))


def test_delete_restore_point_removes_the_row_its_volume_and_its_job():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        seeded = _seed(context, status_value=RestorePointStatus.READY)
        repository: RestorePointRepository = context.injector.get(RestorePointRepository)
        seeded.job_name = "rp-cap-done"
        repository.save(seeded)
        k8s = context.injector.get(KubernetesClient)

        with when("I delete it"):
            response = context.client.delete(f"{_url(context)}/{seeded.id}", headers=_auth(context))

        with then("it returns 204 and the cluster resources go with it"):
            assert_that(response.status_code, equal_to(status.HTTP_204_NO_CONTENT))
            assert_that(k8s.delete_pvc.called, equal_to(True))
            assert_that(k8s.delete_job.called, equal_to(True))
            follow_up = context.client.get(f"{_url(context)}/{seeded.id}", headers=_auth(context))
            assert_that(follow_up.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_deleting_an_in_flight_restore_point_returns_409():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        seeded = _reconcilable(context)
        context.injector.get(KubernetesClient).get_job.return_value = _job_with({"active": 1})

        with when("I delete while it is still capturing"):
            response = context.client.delete(f"{_url(context)}/{seeded.id}", headers=_auth(context))

        with then("it is refused"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))


def test_start_agent_is_refused_while_a_capture_is_running():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        _reconcilable(context)
        context.injector.get(KubernetesClient).get_job.return_value = _job_with({"active": 1})

        with when("I start the agent"):
            response = context.client.post(
                f"{_BASE}/{context.agent.id}/start".replace("{organization_id}", str(context.organization.id)),
                headers=_auth(context),
            )

        with then("it is refused"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))


def test_start_agent_is_allowed_once_a_stale_job_has_been_reconciled():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        stale = _reconcilable(context)
        _backdate(context, stale.id)
        context.injector.get(KubernetesClient).get_job.return_value = None

        with when("I start the agent after the job was ttl-reaped"):
            response = context.client.post(
                f"{_BASE}/{context.agent.id}/start".replace("{organization_id}", str(context.organization.id)),
                headers=_auth(context),
            )

        with then("the stale row does not block the agent forever"):
            assert_that(response.status_code, is_not(equal_to(status.HTTP_409_CONFLICT)))


def test_delete_restore_point_removes_every_job_that_used_it_before_its_volume():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        seeded = _seed(context, status_value=RestorePointStatus.READY)
        k8s = context.injector.get(KubernetesClient)
        _cluster_with(
            k8s,
            [
                _job_mounting(f"rp-cap-{seeded.id}", str(seeded.id), seeded.pvc_name),
                _job_mounting(f"rp-res-{seeded.id}-a1b2c3", str(seeded.id), "agent-volume", seeded.pvc_name),
                _job_mounting("rp-cap-another", str(uuid.uuid4()), "restore-point-another"),
            ],
        )

        with when("I delete a ready restore point its capture and a restore ran from"):
            response = context.client.delete(f"{_url(context)}/{seeded.id}", headers=_auth(context))

        with then("both finished Jobs go first, so nothing holds the volume once it is deleted"):
            assert_that(response.status_code, equal_to(status.HTTP_204_NO_CONTENT))
            calls = [(c[0], c.args[0]) for c in k8s.method_calls if c[0] in ("delete_job", "delete_pvc")]
            assert_that(
                calls,
                equal_to(
                    [
                        ("delete_job", f"rp-cap-{seeded.id}"),
                        ("delete_job", f"rp-res-{seeded.id}-a1b2c3"),
                        ("delete_pvc", seeded.pvc_name),
                    ]
                ),
            )


def test_delete_agent_is_refused_while_a_capture_is_running():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        _reconcilable(context)
        context.injector.get(KubernetesClient).get_job.return_value = _job_with({"active": 1})

        with when("I delete the agent"):
            response = context.client.delete(
                f"{_BASE}/{context.agent.id}".replace("{organization_id}", str(context.organization.id)),
                headers=_auth(context),
            )

        with then("it is refused"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))


def test_delete_agent_purges_restore_point_rows_and_resources_by_label():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        _seed(context, status_value=RestorePointStatus.READY)
        _seed(context, status_value=RestorePointStatus.READY)
        k8s = context.injector.get(KubernetesClient)

        with when("I delete the agent"):
            response = context.client.delete(
                f"{_BASE}/{context.agent.id}".replace("{organization_id}", str(context.organization.id)),
                headers=_auth(context),
            )

        with then("the rows are gone and cleanup looked them up by label"):
            assert_that(response.status_code, equal_to(status.HTTP_204_NO_CONTENT))
            repository: RestorePointRepository = context.injector.get(RestorePointRepository)
            assert_that(repository.find_non_terminal_for_agent(context.agent.id), equal_to([]))
            selectors = [call.args[1] for call in k8s.list_pvcs.call_args_list if len(call.args) > 1]
            assert_that(selectors, has_item(f"agentbarn.io/agent-id={context.agent.id}"))


def _outbox(context, event_name: str) -> list[OutboxMessage]:
    messages = context.injector.get(PostgresRepositoryDelegate).find_all(OutboxMessage)
    return [m for m in messages if m.event_name == event_name]


def test_capturing_a_restore_point_stages_an_organization_scoped_event():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        with when("I capture a restore point"):
            body = context.client.post(_url(context), json={"label": "before"}, headers=_auth(context)).json()

        with then("one organization-scoped event is staged with identifiers only"):
            messages = _outbox(context, AGENT_RESTORE_POINT_CREATED)
            assert_that(messages, has_length(1))
            message = messages[0]
            assert_that(message.event_scope, equal_to(EventScope.ORGANIZATION))
            assert_that(message.organization_id, equal_to(context.organization.id))
            assert_that(message.payload["restore_point_id"], equal_to(body["id"]))
            assert_that(message.payload["agent_id"], equal_to(str(context.agent.id)))
            assert_that(message.payload["label"], equal_to("before"))
            assert_that(message.payload["origin"], equal_to("MANUAL"))
            assert_that("config_manifest" not in message.payload, equal_to(True))


def test_a_capture_that_cannot_be_provisioned_fails_the_row_and_releases_the_volume(caplog):
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        k8s = context.injector.get(KubernetesClient)
        k8s.create_job.side_effect = RuntimeError("cluster rejected the job")

        with when("the job cannot be created"):
            with caplog.at_level("ERROR"):
                response = context.client.post(_url(context), json={}, headers=_auth(context))

        with then("the row is failed and its volume is reclaimed"):
            assert_that(response.status_code, equal_to(status.HTTP_500_INTERNAL_SERVER_ERROR))
            # The stored reason is fixed copy, so the cluster's account of the
            # rejection is only ever recoverable from the log.
            assert_that(caplog.text, contains_string("cluster rejected the job"))
            repository: RestorePointRepository = context.injector.get(RestorePointRepository)
            rows = repository.find_non_terminal_for_agent(context.agent.id)
            assert_that(rows, equal_to([]))
            assert_that(k8s.delete_pvc.called, equal_to(True))


def test_restoring_stages_an_event_and_produces_a_security_audit_record():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        target = _seed(context, status_value=RestorePointStatus.READY)

        with when("I restore it"):
            context.client.post(_restore_url(context, target.id), headers=_auth(context))

        with then("the restore is staged and projected into the audit trail"):
            messages = _outbox(context, AGENT_RESTORE_POINT_RESTORED)
            assert_that(messages, has_length(1))
            assert_that(messages[0].payload["restore_point_id"], equal_to(str(target.id)))
            definition = EVENT_REGISTRY.get(AGENT_RESTORE_POINT_RESTORED, 1)
            assert_that(definition.handler_names, has_item(SECURITY_AUDIT_HANDLER))


def test_a_dispatch_failure_does_not_fail_the_request():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        dispatcher = context.injector.get(EventDeliveryDispatcher)
        with patch.object(dispatcher, "enqueue_immediate", side_effect=RuntimeError("broker down")):
            with when("the broker is unreachable"):
                response = context.client.post(_url(context), json={}, headers=_auth(context))

        with then("the capture is still accepted and the delivery stays staged"):
            assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))
            assert_that(_outbox(context, AGENT_RESTORE_POINT_CREATED), has_length(1))


def test_the_automatic_pre_restore_backup_does_not_emit_its_own_created_event():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        target = _seed(context, status_value=RestorePointStatus.READY)

        with when("I restore, which creates a safety net row"):
            context.client.post(_restore_url(context, target.id), headers=_auth(context))

        with then("only the restore itself is reported, not the system-created backup"):
            assert_that(_outbox(context, AGENT_RESTORE_POINT_CREATED), equal_to([]))
            assert_that(_outbox(context, AGENT_RESTORE_POINT_RESTORED), has_length(1))


def test_a_backup_being_removed_by_retention_does_not_block_starting_the_agent():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        _seed(context, status_value=RestorePointStatus.DELETING, origin=RestorePointOrigin.PRE_UPGRADE)

        with when("I start the agent while retention is removing an old update backup"):
            response = context.client.post(
                f"{_BASE}/{context.agent.id}/start".replace("{organization_id}", str(context.organization.id)),
                headers=_auth(context),
            )

        with then("the start goes ahead, since the removal never touches the Agent's volume"):
            assert_that(response.status_code, is_not(equal_to(status.HTTP_409_CONFLICT)))


def test_deleting_a_restore_point_stages_an_event():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        seeded = _seed(context, status_value=RestorePointStatus.READY)

        with when("I delete it"):
            context.client.delete(f"{_url(context)}/{seeded.id}", headers=_auth(context))

        with then("the deletion is recorded even though the row is gone"):
            messages = _outbox(context, AGENT_RESTORE_POINT_DELETED)
            assert_that(messages, has_length(1))
            assert_that(messages[0].payload["restore_point_id"], equal_to(str(seeded.id)))


def test_the_read_dto_never_exposes_internal_resource_names():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        seeded = _seed(context)

        with when("I read it"):
            body = context.client.get(f"{_url(context)}/{seeded.id}", headers=_auth(context)).json()

        with then("pvc and job names stay internal"):
            assert_that(body.get("pvc_name"), none())
            assert_that(body.get("job_name"), none())
            assert_that(body.get("id"), not_none())


def _manifest_for(context, *, template_key: str, template_version: int = 1) -> dict:
    return {
        "version": 2,
        "agent_type": context.agent.agent_type,
        "template_key": template_key,
        "template_version": template_version,
        "template_selection_type": "organization",
        "override_version": None,
        "model": "",
        "effective_model": "",
        "approval_mode": "auto",
        "verbose_mode": False,
        "skills": [],
    }


def _seed_with_manifest(context, manifest: dict):
    repository: RestorePointRepository = context.injector.get(RestorePointRepository)
    return repository.save(
        AgentRestorePoint(
            agent_id=context.agent.id,
            label="recorded",
            status=RestorePointStatus.READY,
            origin=RestorePointOrigin.MANUAL,
            agent_type=context.agent.agent_type,
            pvc_name=f"restore-point-{uuid.uuid4()}",
            config_manifest=manifest,
        )
    )


def test_a_replayable_restore_starts_the_job():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        pinned = cast(AgentTemplate, context.injector.get(TemplateRepository).get_pinned_template(context.agent))
        row = _seed_with_manifest(context, _manifest_for(context, template_key=pinned.template_key))

        with when("I restore and ask for the recorded configuration back"):
            response = context.client.post(
                f"{_url(context)}/{row.id}/restore",
                json={"reapply_configuration": True},
                headers=_auth(context),
            )

        with then("it is accepted and the Job is created"):
            assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))
            assert_that(context.injector.get(KubernetesClient).create_job.called, equal_to(True))


def test_a_configuration_that_cannot_be_applied_refuses_before_the_job_starts():
    """The files must not be replaced to discover the configuration will not apply."""
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        row = _seed_with_manifest(context, _manifest_for(context, template_key="a-template-that-was-deleted"))
        k8s = context.injector.get(KubernetesClient)
        k8s.create_job.reset_mock()

        with when("I restore and ask for a configuration that no longer resolves"):
            response = context.client.post(
                f"{_url(context)}/{row.id}/restore",
                json={"reapply_configuration": True},
                headers=_auth(context),
            )

        with then("it is refused and nothing was started"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))
            assert_that(k8s.create_job.called, equal_to(False))
            after = context.client.get(f"{_url(context)}/{row.id}", headers=_auth(context)).json()
            assert_that(after["status"], equal_to(RestorePointStatus.READY.value))


def test_a_v1_manifest_cannot_be_replayed_and_says_so():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        row = _seed_with_manifest(context, {"version": 1, "agent_type": context.agent.agent_type})
        k8s = context.injector.get(KubernetesClient)
        k8s.create_job.reset_mock()

        with when("I ask to replay a manifest that predates the recorded pins"):
            response = context.client.post(
                f"{_url(context)}/{row.id}/restore",
                json={"reapply_configuration": True},
                headers=_auth(context),
            )

        with then("it is refused without starting anything"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(response.json()["detail"], contains_string("nothing to re-apply"))
            assert_that(k8s.create_job.called, equal_to(False))


def test_restoring_without_asking_for_the_configuration_skips_the_check():
    """An unreplayable manifest must not block a plain volume restore."""
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        row = _seed_with_manifest(context, {"version": 1, "agent_type": context.agent.agent_type})

        with when("I restore the volume alone"):
            response = context.client.post(f"{_url(context)}/{row.id}/restore", json={}, headers=_auth(context))

        with then("it is accepted"):
            assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))


def test_applying_the_recorded_configuration_repins_the_agent():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        template_repository: TemplateRepository = context.injector.get(TemplateRepository)
        pinned = cast(AgentTemplate, template_repository.get_pinned_template(context.agent))
        row = _seed_with_manifest(context, _manifest_for(context, template_key=pinned.template_key))

        with when("I apply the configuration the restore point recorded"):
            response = context.client.post(f"{_url(context)}/{row.id}/configuration", headers=_auth(context))

        with then("it is applied"):
            assert_that(response.status_code, equal_to(status.HTTP_204_NO_CONTENT))
            agent = context.client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()
            assert_that(agent["template_key"], equal_to(pinned.template_key))


def test_a_recorded_model_the_organization_cannot_use_is_not_applied():
    with given(
        [*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED, model="litellm/openrouter/gpt-5-mini")]
    ) as context:
        template_repository: TemplateRepository = context.injector.get(TemplateRepository)
        pinned = cast(AgentTemplate, template_repository.get_pinned_template(context.agent))
        row = _seed_with_manifest(context, _manifest_for(context, template_key=pinned.template_key))
        with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
            connection = session.get_one(LlmProviderConnection, OPENROUTER_CONNECTION_ID)
            connection.organization_access = OrganizationAccess.NONE
            session.add(connection)
            session.commit()

        with when("I apply a configuration that returns the Agent to a default on a closed connection"):
            response = context.client.post(f"{_url(context)}/{row.id}/configuration", headers=_auth(context))

        with then("it is refused and the Agent keeps its model"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(
                response.json()["detail"],
                equal_to("This organization has no LLM provider. Ask a Platform Administrator."),
            )
            agent = context.client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()
            assert_that(agent["model"], equal_to("litellm/openrouter/gpt-5-mini"))


def test_applying_the_recorded_configuration_reaches_a_parents_bots():
    with given([*_GIVEN, there_is_an_agent(agent_type=AgentType.HERMES, status=AgentStatus.STOPPED)]) as context:
        parent = context.agent
        there_is_an_agent(
            name="Bot",
            agent_type=AgentType.HERMES,
            status=AgentStatus.STOPPED,
            parent_agent_id=parent.id,
            bot_slot=1,
        )(context)
        bot_id = context.agent.id
        context.agent = parent
        pinned = cast(AgentTemplate, context.injector.get(TemplateRepository).get_pinned_template(parent))
        manifest = {
            **_manifest_for(context, template_key=pinned.template_key),
            "approval_mode": "manual",
            "max_turns": 41,
        }
        row = _seed_with_manifest(context, manifest)

        with when("I apply the parent's recorded configuration"):
            response = context.client.post(f"{_url(context)}/{row.id}/configuration", headers=_auth(context))

        with then("its Bot follows the parent's approval mode and turn limit"):
            assert_that(response.status_code, equal_to(status.HTTP_204_NO_CONTENT), response.text)
            bot = cast(Agent, context.injector.get(AgentRepository).get_by_id(bot_id))
            assert_that(bot.max_turns, equal_to(41))
            assert_that(bot.approval_mode, equal_to(CommandApprovalMode.MANUAL))


def test_applying_a_configuration_that_no_longer_resolves_is_refused():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        row = _seed_with_manifest(context, _manifest_for(context, template_key="gone"))

        with when("I apply a configuration whose template no longer exists"):
            response = context.client.post(f"{_url(context)}/{row.id}/configuration", headers=_auth(context))

        with then("it is refused"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_applying_the_configuration_while_the_agent_runs_is_refused():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        pinned = cast(AgentTemplate, context.injector.get(TemplateRepository).get_pinned_template(context.agent))
        row = _seed_with_manifest(context, _manifest_for(context, template_key=pinned.template_key))

        with when("I apply the configuration on a running Agent"):
            response = context.client.post(f"{_url(context)}/{row.id}/configuration", headers=_auth(context))

        with then("it is refused"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))


def _restoring_with_replay(context, manifest: dict, job_name="rp-res-test"):
    """A restore that has been accepted and is waiting on its Job."""
    repository: RestorePointRepository = context.injector.get(RestorePointRepository)
    row = _seed_with_manifest(context, manifest)
    row.status = RestorePointStatus.RESTORING
    row.job_name = job_name
    row.reapply_configuration = True
    return repository.save(row)


def test_the_recorded_configuration_lands_only_after_the_job_succeeds():
    """The browser is not involved: reconciliation applies it on the next read."""
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        pinned = cast(AgentTemplate, context.injector.get(TemplateRepository).get_pinned_template(context.agent))
        there_is_a_template(template_key="recorded-template", name="Recorded")(context)
        row = _restoring_with_replay(context, _manifest_for(context, template_key="recorded-template"))
        assert pinned.template_key != "recorded-template"

        k8s = context.injector.get(KubernetesClient)
        k8s.get_job.return_value = _job_with({"succeeded": 1})

        with when("someone reads the list, which is what advances the restore"):
            body = context.client.get(_url(context), headers=_auth(context)).json()

        with then("the row is ready and the recorded configuration has been written"):
            entry = next(item for item in body["items"] if item["id"] == str(row.id))
            assert_that(entry["status"], equal_to(RestorePointStatus.READY.value))
            assert_that(entry["reapply_configuration"], equal_to(False))
            assert_that(entry["configuration_error"], none())
            agent = context.client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()
            assert_that(agent["template_key"], equal_to("recorded-template"))


def test_a_failed_restore_job_leaves_the_configuration_alone():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        pinned = cast(AgentTemplate, context.injector.get(TemplateRepository).get_pinned_template(context.agent))
        there_is_a_template(template_key="recorded-template", name="Recorded")(context)
        _restoring_with_replay(context, _manifest_for(context, template_key="recorded-template"))

        k8s = context.injector.get(KubernetesClient)
        k8s.get_job.return_value = V1Job(status=_failed_status())
        k8s.read_job_logs.return_value = "restore failed: boom"

        with when("the Job failed and somebody reads the list"):
            context.client.get(_url(context), headers=_auth(context))

        with then("the Agent is still on the template it had"):
            agent = context.client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()
            assert_that(agent["template_key"], equal_to(pinned.template_key))


def test_a_configuration_that_stops_being_applicable_is_reported_on_the_row():
    """The volume is already back, so this cannot fail the restore — it is recorded."""
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        row = _restoring_with_replay(context, _manifest_for(context, template_key="deleted-between"))

        k8s = context.injector.get(KubernetesClient)
        k8s.get_job.return_value = _job_with({"succeeded": 1})

        with when("the Job succeeded but the recorded template is gone"):
            body = context.client.get(_url(context), headers=_auth(context)).json()

        with then("the restore stands and the row says the configuration did not"):
            entry = next(item for item in body["items"] if item["id"] == str(row.id))
            assert_that(entry["status"], equal_to(RestorePointStatus.READY.value))
            assert_that(entry["reapply_configuration"], equal_to(False))
            assert_that(entry["configuration_error"], not_none())


def test_asking_to_replay_without_configuration_permission_is_refused():
    with given(
        [
            *_GIVEN,
            there_is_an_agent(status=AgentStatus.STOPPED),
        ]
    ) as context:
        pinned = cast(AgentTemplate, context.injector.get(TemplateRepository).get_pinned_template(context.agent))
        row = _seed_with_manifest(context, _manifest_for(context, template_key=pinned.template_key))
        k8s = context.injector.get(KubernetesClient)
        k8s.create_job.reset_mock()

        with when("a Member without agent.update asks for the configuration back"):
            with patch.object(
                AgentAuthorization,
                "require_action_for_visible",
                side_effect=HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent not found"),
            ):
                response = context.client.post(
                    f"{_url(context)}/{row.id}/restore",
                    json={"reapply_configuration": True},
                    headers=_auth(context),
                )

        with then("nothing is started"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))
            assert_that(k8s.create_job.called, equal_to(False))


def test_a_replay_interrupted_before_it_was_written_is_picked_up_later():
    """The process stopped after the restore was marked done, before the write.

    The row is terminal by then, so nothing in the non-terminal sweep would find it
    again; the stored intent is what keeps the work discoverable.
    """
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        there_is_a_template(template_key="recorded-template", name="Recorded")(context)
        repository: RestorePointRepository = context.injector.get(RestorePointRepository)
        row = _seed_with_manifest(context, _manifest_for(context, template_key="recorded-template"))
        row.status = RestorePointStatus.READY
        row.job_name = None
        row.reapply_configuration = True
        row.restored_by_user_id = context.user.id
        repository.save(row)

        with when("someone reads the list well after the restore finished"):
            context.client.get(_url(context), headers=_auth(context))

        with then("the configuration is written and the intent is cleared"):
            agent = context.client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()
            assert_that(agent["template_key"], equal_to("recorded-template"))
            after = context.client.get(f"{_url(context)}/{row.id}", headers=_auth(context)).json()
            assert_that(after["reapply_configuration"], equal_to(False))


def test_two_readers_cannot_both_apply_the_same_replay():
    """A stale sweep result must not replay an already committed selection."""
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        there_is_a_template(template_key="recorded-template", name="Recorded")(context)
        repository: RestorePointRepository = context.injector.get(RestorePointRepository)
        row = _seed_with_manifest(context, _manifest_for(context, template_key="recorded-template"))
        row.status = RestorePointStatus.READY
        row.job_name = None
        row.reapply_configuration = True
        repository.save(row)

        service = context.injector.get(RestorePointService)
        before = len(_outbox(context, AGENT_TEMPLATE_OVERRIDE_SELECTED))
        with when("two readers act on the same stale sweep result"):
            service._apply_recorded_configuration_after_restore(row)
            service._apply_recorded_configuration_after_restore(row)

        with then("only one selection is committed"):
            assert_that(_outbox(context, AGENT_TEMPLATE_OVERRIDE_SELECTED), has_length(before + 1))
            assert_that(repository.find_owing_replay_for_agent(context.agent.id), equal_to([]))


def test_a_replay_waits_while_the_agent_is_running():
    """The lock is what keeps a deferred write out of a lifecycle operation."""
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        there_is_a_template(template_key="recorded-template", name="Recorded")(context)
        repository: RestorePointRepository = context.injector.get(RestorePointRepository)
        row = _seed_with_manifest(context, _manifest_for(context, template_key="recorded-template"))
        row.status = RestorePointStatus.READY
        row.job_name = None
        row.reapply_configuration = True
        repository.save(row)
        before = context.client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()

        with when("the list is read while the Agent runs"):
            context.client.get(_url(context), headers=_auth(context))

        with then("the configuration is left for later rather than written underneath it"):
            after = context.client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()
            assert_that(after["template_key"], equal_to(before["template_key"]))
            still = context.client.get(f"{_url(context)}/{row.id}", headers=_auth(context)).json()
            assert_that(still["reapply_configuration"], equal_to(True))


def test_the_replay_is_attributed_to_whoever_asked_for_the_restore():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        pinned = cast(AgentTemplate, context.injector.get(TemplateRepository).get_pinned_template(context.agent))
        row = _seed_with_manifest(context, _manifest_for(context, template_key=pinned.template_key))

        with when("I ask for the restore with the configuration"):
            context.client.post(
                f"{_url(context)}/{row.id}/restore",
                json={"reapply_configuration": True},
                headers=_auth(context),
            )

        with then("the restoring Member is recorded, not the one who captured it"):
            delegate: PostgresRepositoryDelegate = context.injector.get(PostgresRepositoryDelegate)
            with Session(delegate.engine) as session:
                stored = session.get(AgentRestorePoint, row.id)
                assert stored is not None
                assert_that(stored.restored_by_user_id, equal_to(context.user.id))
                assert_that(stored.restored_by_display, not_none())

        with when("the Job completes and the recorded configuration is applied"):
            context.injector.get(KubernetesClient).get_job.return_value = _job_with({"succeeded": 1})
            context.client.get(_url(context), headers=_auth(context))

        with then("the selection event identifies the restorer even without a capture author"):
            event = _outbox(context, AGENT_TEMPLATE_OVERRIDE_SELECTED)[-1]
            assert_that(event.actor["type"], equal_to(ActorIdentityType.USER.value))
            assert_that(event.actor["id"], equal_to(str(context.user.id)))
            assert_that(event.payload["actor_display"], equal_to(context.user.full_name or context.user.email))


def test_replay_completion_rolls_back_with_an_interrupted_configuration_transaction():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        there_is_a_template(template_key="recorded-template", name="Recorded")(context)
        repository = context.injector.get(RestorePointRepository)
        service = context.injector.get(RestorePointService)
        row = _seed_with_manifest(context, _manifest_for(context, template_key="recorded-template"))
        row.reapply_configuration = True
        repository.save(row)
        agent_repository = context.injector.get(AgentRepository)
        before = agent_repository.get_by_id(context.agent.id)
        assert before is not None
        events_before = len(_outbox(context, AGENT_TEMPLATE_OVERRIDE_SELECTED))
        with when("the process is interrupted while staging the replay audit event"):
            with (
                patch.object(service.override_repository.outbox_repository, "stage", side_effect=KeyboardInterrupt),
                pytest.raises(KeyboardInterrupt),
            ):
                service._apply_recorded_configuration_after_restore(row)

        with then("both configuration and completion roll back, leaving retryable work"):
            after = agent_repository.get_by_id(context.agent.id)
            assert after is not None
            assert_that(after.agent_template_id, equal_to(before.agent_template_id))
            assert_that(after.updated_at, equal_to(before.updated_at))
            assert_that(repository.find_owing_replay_for_agent(context.agent.id), has_length(1))
            assert_that(_outbox(context, AGENT_TEMPLATE_OVERRIDE_SELECTED), has_length(events_before))
            service.reconcile_agent(context.agent.id)
            assert_that(repository.find_owing_replay_for_agent(context.agent.id), equal_to([]))
            assert_that(_outbox(context, AGENT_TEMPLATE_OVERRIDE_SELECTED), has_length(events_before + 1))


def test_restore_provisioning_failure_cancels_configuration_replay(caplog):
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        there_is_a_template(template_key="recorded-template", name="Recorded")(context)
        row = _seed_with_manifest(context, _manifest_for(context, template_key="recorded-template"))
        k8s = context.injector.get(KubernetesClient)
        k8s.create_job.side_effect = RuntimeError("cluster rejected the job")
        before = len(_outbox(context, AGENT_TEMPLATE_OVERRIDE_SELECTED))

        with when("provisioning fails and someone reads the list afterwards"):
            with caplog.at_level("ERROR"):
                response = context.client.post(
                    f"{_url(context)}/{row.id}/restore", json={"reapply_configuration": True}, headers=_auth(context)
                )
            body = context.client.get(_url(context), headers=_auth(context)).json()

        with then("the archive remains ready but its configuration is never replayed"):
            assert_that(response.status_code, equal_to(status.HTTP_500_INTERNAL_SERVER_ERROR))
            entry = next(item for item in body["items"] if item["id"] == str(row.id))
            assert_that(entry["status"], equal_to("READY"))
            assert_that(entry["reapply_configuration"], equal_to(False))
            assert_that(_outbox(context, AGENT_TEMPLATE_OVERRIDE_SELECTED), has_length(before))
            assert_that(caplog.text, contains_string("cluster rejected the job"))


def test_start_reconciles_replay_before_loading_the_configuration_to_run():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        there_is_a_template(template_key="recorded-template", name="Recorded")(context)
        _restoring_with_replay(context, _manifest_for(context, template_key="recorded-template"))
        context.injector.get(KubernetesClient).get_job.return_value = _job_with({"succeeded": 1})
        service = context.injector.get(AgentService)

        with when("start is the first request after the Job succeeds"):
            with patch.object(service, "_start_agent_unchecked", side_effect=lambda agent, actor: agent) as start:
                response = context.client.post(
                    f"{_BASE}/{context.agent.id}/start".replace("{organization_id}", str(context.organization.id)),
                    headers=_auth(context),
                )

        with then("start receives the replayed configuration"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            start.assert_called_once()
            template = context.injector.get(TemplateRepository).get_pinned_template(start.call_args.args[0])
            assert template is not None
            assert_that(template.template_key, equal_to("recorded-template"))


def test_pending_replay_blocks_lifecycle_operations_while_the_lock_is_held():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        there_is_a_template(template_key="recorded-template", name="Recorded")(context)
        _restoring_with_replay(context, _manifest_for(context, template_key="recorded-template"))
        context.injector.get(KubernetesClient).get_job.return_value = _job_with({"succeeded": 1})
        service = context.injector.get(RestorePointService)

        with when("the Job finishes while a lifecycle caller already holds the lock"):
            with context.injector.get(AgentRepository).lifecycle_lock(context.agent.id) as acquired:
                assert acquired
                blocked = service.has_blocking_operation(context.agent.id)

        with then("READY with outstanding replay still blocks the caller"):
            assert_that(blocked, equal_to(True))
            service.reconcile_agent(context.agent.id)
            assert_that(service.has_blocking_operation(context.agent.id), equal_to(False))


def _claim(context, limit=RESTORE_POINT_RECONCILIATION_BATCH_SIZE):
    repository: RestorePointRepository = context.injector.get(RestorePointRepository)
    return repository.claim_reconciliation_candidates(
        stale_before=datetime.now(UTC) - timedelta(seconds=RESTORE_POINT_RECONCILIATION_STALE_SECONDS),
        limit=limit,
    )


def _stale_restoring(context, job_name):
    repository: RestorePointRepository = context.injector.get(RestorePointRepository)
    row = _seed(context, status_value=RestorePointStatus.RESTORING)
    row.job_name = job_name
    repository.save(row)
    _backdate(context, row.id)
    return row


def test_the_claim_selects_only_rows_that_have_been_stale_long_enough():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        _reconcilable(context, job_name="rp-cap-fresh")
        stale = _stale_restoring(context, "rp-res-stale")

        with when("the reconciler claims candidates"):
            claimed = _claim(context)

        with then("only the stale row is claimed"):
            assert_that([row.id for row in claimed], equal_to([stale.id]))


def test_the_claim_includes_a_ready_row_that_still_owes_a_configuration_replay():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        repository: RestorePointRepository = context.injector.get(RestorePointRepository)
        owing = _seed(context, status_value=RestorePointStatus.READY)
        owing.reapply_configuration = True
        repository.save(owing)
        settled = _seed(context, status_value=RestorePointStatus.READY)
        _backdate(context, owing.id)
        _backdate(context, settled.id)

        with when("the reconciler claims candidates"):
            claimed = _claim(context)

        with then("the owed replay is claimed and the settled row is left alone"):
            assert_that([row.id for row in claimed], equal_to([owing.id]))


def test_claiming_a_row_excludes_it_from_the_next_claim():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        stale = _reconcilable(context, job_name="rp-cap-stale")
        _backdate(context, stale.id)

        with when("two runs claim in succession"):
            first = _claim(context)
            second = _claim(context)

        with then("the second run sees nothing, because the first bumped the row out of the window"):
            assert_that([row.id for row in first], equal_to([stale.id]))
            assert_that(second, equal_to([]))


def test_the_claim_is_bounded_by_its_batch_size():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        for index in range(3):
            _stale_restoring(context, f"rp-res-{index}")

        with when("the reconciler claims with a smaller batch size"):
            claimed = _claim(context, limit=2)

        with then("only that many rows are claimed"):
            assert_that(claimed, has_length(2))


def test_ready_rows_whose_volume_is_gone_are_reported_and_live_ones_are_not():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        repository: RestorePointRepository = context.injector.get(RestorePointRepository)
        present = _seed(context, status_value=RestorePointStatus.READY)
        missing = _seed(context, status_value=RestorePointStatus.READY)
        capturing = _seed(context, status_value=RestorePointStatus.CAPTURING)

        with when("the live volumes are compared against the rows"):
            found = repository.find_ready_rows_missing_volumes(
                {present.pvc_name, capturing.pvc_name},
                limit=RESTORE_POINT_RECONCILIATION_MISSING_VOLUME_LIMIT,
            )

        with then("only the ready row without a volume is reported"):
            assert_that([row.id for row in found], equal_to([missing.id]))


def test_the_read_path_still_leaves_a_freshly_committed_row_alone():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        seeded = _reconcilable(context, job_name="rp-cap-not-created-yet")
        context.injector.get(KubernetesClient).get_job.return_value = None
        service = context.injector.get(RestorePointService)

        with when("a read reconciles the row inside the grace window"):
            service.reconcile_row(seeded)

        with then("it is left non-terminal for the next read"):
            body = context.client.get(f"{_url(context)}/{seeded.id}", headers=_auth(context)).json()
            assert_that(body["status"], equal_to(RestorePointStatus.PENDING.value))


def test_the_reconciler_resolves_a_claimed_row_without_waiting_out_the_grace_window():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        seeded = _reconcilable(context, job_name="rp-cap-vanished")
        context.injector.get(KubernetesClient).get_job.return_value = None
        service = context.injector.get(RestorePointService)

        with when("the reconciler resolves a row whose claim has just bumped updated_at"):
            service.reconcile_row(seeded, respect_grace=False)

        with then("the row is failed rather than skipped as fresh"):
            body = context.client.get(f"{_url(context)}/{seeded.id}", headers=_auth(context)).json()
            assert_that(body["status"], equal_to(RestorePointStatus.FAILED.value))


def test_apply_owed_replay_writes_the_recorded_configuration():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        there_is_a_template(template_key="recorded-template", name="Recorded")(context)
        repository = context.injector.get(RestorePointRepository)
        row = _seed_with_manifest(context, _manifest_for(context, template_key="recorded-template"))
        row.reapply_configuration = True
        repository.save(row)
        service = context.injector.get(RestorePointService)

        with when("the reconciler applies the owed replay directly"):
            service.apply_owed_replay(row)

        with then("the configuration lands and nothing is still owed"):
            assert_that(repository.find_owing_replay_for_agent(context.agent.id), equal_to([]))
            agent = context.injector.get(AgentRepository).get_by_id(context.agent.id)
            assert agent is not None
            template = context.injector.get(TemplateRepository).get_pinned_template(agent)
            assert template is not None
            assert_that(template.template_key, equal_to("recorded-template"))


def test_failing_a_ready_row_whose_volume_is_gone_writes_through():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        repository: RestorePointRepository = context.injector.get(RestorePointRepository)
        row = _seed(context, status_value=RestorePointStatus.READY)

        with when("the reconciler fails a terminal row whose archive volume has gone"):
            written = repository.mark_ready_row_failed(row.id, "The archive volume is no longer in the cluster.")

        with then("the write lands, which mark_failed could not do from a terminal status"):
            assert_that(written, equal_to(True))
            assert_that(repository.mark_failed(row.id, "second attempt"), equal_to(False))
            body = context.client.get(f"{_url(context)}/{row.id}", headers=_auth(context)).json()
            assert_that(body["status"], equal_to(RestorePointStatus.FAILED.value))
            assert_that(body["failure_reason"], contains_string("no longer in the cluster"))


def test_only_restore_points_that_still_exist_are_reported_as_known():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        repository: RestorePointRepository = context.injector.get(RestorePointRepository)
        live = _seed(context, status_value=RestorePointStatus.READY)
        deleted = uuid.uuid4()

        with when("the sweep matches cluster labels against rows"):
            known = repository.find_existing_ids({live.id, deleted})

        with then("only the surviving row is known, and an empty query is not run"):
            assert_that(known, equal_to({live.id}))
            assert_that(repository.find_existing_ids(set()), equal_to(set()))


def test_a_ready_row_owing_a_replay_keeps_its_archive_when_the_reconciler_resolves_it():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        there_is_a_template(template_key="recorded-template", name="Recorded")(context)
        repository = context.injector.get(RestorePointRepository)
        row = _seed_with_manifest(context, _manifest_for(context, template_key="recorded-template"))
        row.reapply_configuration = True
        row.job_name = None
        repository.save(row)
        k8s = context.injector.get(KubernetesClient)
        k8s.delete_pvc.reset_mock()

        with when("the reconciler resolves it the way the claim hands it over"):
            context.injector.get(RestorePointService).reconcile_row(row, respect_grace=False)

        with then("the archive it still owes a replay for is left intact"):
            assert_that(k8s.delete_pvc.called, equal_to(False))
            body = context.client.get(f"{_url(context)}/{row.id}", headers=_auth(context)).json()
            assert_that(body["status"], equal_to(RestorePointStatus.READY.value))


def test_a_full_reconciler_run_applies_an_owed_replay_without_touching_the_archive():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        there_is_a_template(template_key="recorded-template", name="Recorded")(context)
        repository = context.injector.get(RestorePointRepository)
        row = _seed_with_manifest(context, _manifest_for(context, template_key="recorded-template"))
        row.reapply_configuration = True
        row.job_name = None
        repository.save(row)
        _backdate(context, row.id)
        k8s = context.injector.get(KubernetesClient)
        k8s.delete_pvc.reset_mock()
        k8s.list_pvcs.return_value = []
        k8s.list_jobs.return_value = []

        with when("the reconciler runs the way the CronJob runs it"):
            result = context.injector.get(RestorePointReconciler).run_once()

        with then("the replay lands and the archive survives"):
            assert_that(result.claimed, equal_to(1))
            assert_that(result.replays_attempted, equal_to(1))
            assert_that(k8s.delete_pvc.called, equal_to(False))
            assert_that(repository.find_owing_replay_for_agent(context.agent.id), equal_to([]))
            body = context.client.get(f"{_url(context)}/{row.id}", headers=_auth(context)).json()
            assert_that(body["status"], equal_to(RestorePointStatus.READY.value))


def test_capture_is_refused_while_the_agent_pod_is_still_terminating():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        k8s = context.injector.get(KubernetesClient)
        k8s.has_pods_for_deployment.return_value = True

        with when("I capture while the pod still holds the volume"):
            with patch(_TERMINATION_TIMEOUT, 0):
                response = context.client.post(_url(context), json={}, headers=_auth(context))

        with then("it is refused rather than racing the dying pod"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
            assert_that(response.json()["detail"], contains_string("still shutting down"))
            assert_that(k8s.create_job.called, equal_to(False))


def test_restore_is_refused_while_the_agent_pod_is_still_terminating():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        seeded = _seed(context)
        k8s = context.injector.get(KubernetesClient)
        k8s.has_pods_for_deployment.return_value = True

        with when("I restore while the pod still holds the volume"):
            with patch(_TERMINATION_TIMEOUT, 0):
                response = context.client.post(f"{_url(context)}/{seeded.id}/restore", json={}, headers=_auth(context))

        with then("it is refused and nothing is provisioned"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
            assert_that(response.json()["detail"], contains_string("still shutting down"))
            assert_that(k8s.create_job.called, equal_to(False))


def test_capture_proceeds_once_the_pod_has_gone():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        k8s = context.injector.get(KubernetesClient)
        k8s.has_pods_for_deployment.side_effect = [True, False]

        with when("the pod disappears while we wait"):
            with patch(_TERMINATION_POLL, 0):
                response = context.client.post(_url(context), json={}, headers=_auth(context))

        with then("the capture is accepted rather than refused"):
            assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))
            assert_that(k8s.create_job.called, equal_to(True))


def test_get_by_id_returns_the_row():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        seeded = _seed(context, label="before update")

        with when("I read the row straight from the repository"):
            repository = context.injector.get(RestorePointRepository)
            row = repository.get_by_id(seeded.id)

        with then("the row is found without a scope"):
            assert_that(row, not_none())
            assert_that(str(row.id), equal_to(str(seeded.id)))
            assert_that(row.label, equal_to("before update"))


def test_get_by_id_returns_none_for_an_unknown_row():
    with given(_GIVEN) as context:
        with when("I read a restore point that does not exist"):
            repository = context.injector.get(RestorePointRepository)
            row = repository.get_by_id(uuid.uuid4())

        with then("there is nothing there"):
            assert_that(row, none())


def test_wait_until_terminal_returns_a_ready_row():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        seeded = _reconcilable(context)
        k8s = context.injector.get(KubernetesClient)
        k8s.get_job.return_value = _job_with({"succeeded": 1})
        k8s.read_job_logs.return_value = '{"bytes": 4096, "file_count": 12}\n'
        service = context.injector.get(RestorePointService)

        with when("I wait for the capture to resolve"):
            row = service.wait_until_terminal(context.agent.id, seeded.id, timeout_seconds=30, poll_seconds=0)

        with then("the row is ready"):
            assert_that(row.status, equal_to(RestorePointStatus.READY))
            assert_that(row.archive_bytes, equal_to(4096))


def test_wait_until_terminal_returns_a_failed_row():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        seeded = _reconcilable(context)
        k8s = context.injector.get(KubernetesClient)
        k8s.get_job.return_value = V1Job(status=_failed_status())
        k8s.read_job_logs.return_value = "capture failed"
        service = context.injector.get(RestorePointService)

        with when("I wait for a capture whose job failed"):
            row = service.wait_until_terminal(context.agent.id, seeded.id, timeout_seconds=30, poll_seconds=0)

        with then("the failed row is returned, not raised"):
            assert_that(row.status, equal_to(RestorePointStatus.FAILED))


def test_wait_until_terminal_times_out_when_the_job_never_finishes():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        seeded = _reconcilable(context)
        k8s = context.injector.get(KubernetesClient)
        k8s.get_job.return_value = _job_with({"active": 1})
        service = context.injector.get(RestorePointService)

        with when("I wait on a job that never finishes"):

            def wait():
                service.wait_until_terminal(context.agent.id, seeded.id, timeout_seconds=1, poll_seconds=0)

        with then("it gives up with 504"):
            with pytest.raises(HTTPException) as exc_info:
                wait()
            assert_that(exc_info.value.status_code, equal_to(504))


def test_a_managed_update_capture_is_recorded_as_pre_upgrade():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        service = context.injector.get(RestorePointService)
        user_context = CurrentUserContext(
            user=context.user,
            organization_ids=[context.organization.id],
            user_organization_map={context.organization.id: context.organization_user},
            current_user_organization=context.organization_user,
        )

        with when("a managed update captures its own Agent"):
            read = service.create_restore_point(
                context.agent.id,
                AgentRestorePointCreate(label="Automatic backup before managed update"),
                user_context,
                managed_update=True,
            )

        with then("the row is a pre-upgrade backup"):
            assert_that(read.origin, equal_to(RestorePointOrigin.PRE_UPGRADE.value))
            assert_that(read.label, equal_to("Automatic backup before managed update"))


def _managed_update_restore_failed(context, *, exit_code, logs):
    """A managed-update rollback's restore — no safety copy — whose Job then failed."""
    target = _seed(context, status_value=RestorePointStatus.READY)
    service = context.injector.get(RestorePointService)
    service.restore_restore_point(
        context.agent.id,
        target.id,
        AgentRestorePointRestore(),
        CurrentUserContext(
            user=context.user,
            organization_ids=[context.organization.id],
            user_organization_map={context.organization.id: context.organization_user},
            current_user_organization=context.organization_user,
        ),
        managed_update=True,
    )
    k8s = context.injector.get(KubernetesClient)
    created = k8s.create_job.call_args.args[1]
    k8s.get_job.return_value = V1Job(spec=created.spec, status=_failed_status())
    k8s.get_pod_name_for_job.return_value = "rp-res-pod"
    k8s.get_job_exit_code.return_value = exit_code
    k8s.read_job_logs.return_value = logs
    return target


def test_a_restore_without_a_safety_copy_killed_before_any_output_fails_its_target():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        _managed_update_restore_failed(context, exit_code=137, logs="")

        with when("the Job was killed and printed nothing"):
            rows = _rows_by_origin(context)

        with then("nothing proves the volume untouched, so the target is failed, not ready"):
            assert_that(rows[RestorePointOrigin.MANUAL.value]["status"], equal_to(RestorePointStatus.FAILED.value))
            assert_that(rows, is_not(has_key(RestorePointOrigin.PRE_RESTORE.value)))


def test_a_failed_restore_target_can_be_reopened_with_its_archive_kept():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        target = _managed_update_restore_failed(context, exit_code=EXIT_RESTORE_FAILED, logs="restore failed")
        _rows_by_origin(context)  # reconcile: the target fails
        k8s = context.injector.get(KubernetesClient)
        k8s.delete_pvc.reset_mock()

        with when("the archive is made restorable again"):
            reopened = context.injector.get(RestorePointService).reopen_failed_restore(target.id)

        with then("the row is ready, and its volume was never released"):
            assert_that(reopened, equal_to(True))
            row = _rows_by_origin(context)[RestorePointOrigin.MANUAL.value]
            assert_that(row["status"], equal_to(RestorePointStatus.READY.value))
            assert_that(k8s.delete_pvc.called, equal_to(False))


# --- a restore point larger than the Agent's storage (AF-500) -------------------------
# An Agent moved to a smaller size keeps the restore points it had. One whose files take more
# than the storage the Agent has now cannot be put back: it is refused before anything changes.

_GIB = 1024**3


def _agent_has(context, storage_bytes: int | None) -> None:
    if storage_bytes is not None:
        context.injector.get(AgentRepository).record_provisioned_storage(context.agent.id, storage_bytes)


def _measured(context, content_bytes: int | None) -> AgentRestorePoint:
    row = _seed(context, status_value=RestorePointStatus.READY)
    row.content_bytes = content_bytes
    return context.injector.get(RestorePointRepository).save(row)


def test_a_restore_point_larger_than_the_agents_storage_is_refused_before_anything_changes():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        _agent_has(context, 1 * _GIB)
        target = _measured(context, 2 * _GIB)
        k8s = context.injector.get(KubernetesClient)

        with when("I restore a restore point whose files take more than the Agent has now"):
            response = context.client.post(_restore_url(context, target.id), headers=_auth(context))

        with then("it is refused with what each takes, no Job runs, and the restore point stays ready"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
            assert_that(
                response.json()["detail"],
                has_entries(
                    code="RESTORE_POINT_TOO_LARGE",
                    content_bytes=2 * _GIB,
                    provisioned_storage_bytes=1 * _GIB,
                ),
            )
            assert_that(k8s.create_job.called, equal_to(False))
            row = context.injector.get(RestorePointRepository).get_by_id(target.id)
            assert row is not None
            assert_that(row.status, equal_to(RestorePointStatus.READY))


@pytest.mark.parametrize(
    ("has", "content"),
    [
        # The file system's share is left to the restore Job, which measures the real volume:
        # storage formatted without a root reserve, or grown since, holds more than an estimate.
        pytest.param(1 * _GIB, 1 * _GIB, id="files-exactly-the-storage-size"),
        pytest.param(1 * _GIB, None, id="restore-point-never-measured"),
        pytest.param(None, 2 * _GIB, id="storage-never-read"),
    ],
)
def test_a_restore_point_that_fits_or_cannot_be_judged_is_restored_as_before(has, content):
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        _agent_has(context, has)
        target = _measured(context, content)

        with when("I restore it"):
            response = context.client.post(_restore_url(context, target.id), headers=_auth(context))

        with then("the restore starts"):
            assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))


def test_each_restore_point_says_whether_it_fits_the_agents_storage():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        _agent_has(context, 1 * _GIB)
        too_large = _measured(context, 2 * _GIB)
        just_over = _measured(context, 1 * _GIB + 1)
        # Judged against the size the storage asks for; what its file system keeps for itself is
        # left to the restore Job, which reads the real volume.
        fits = _measured(context, 1 * _GIB)
        unmeasured = _measured(context, None)

        with when("I list the Agent's restore points and read one"):
            items = context.client.get(_url(context), headers=_auth(context)).json()["items"]
            one = context.client.get(f"{_url(context)}/{too_large.id}", headers=_auth(context)).json()

        with then("each says whether it fits, or that it cannot be told"):
            by_id = {item["id"]: item["fits_storage"] for item in items}
            assert_that(by_id[str(too_large.id)], equal_to(False))
            assert_that(by_id[str(just_over.id)], equal_to(False))
            assert_that(by_id[str(fits.id)], equal_to(True))
            assert_that(by_id[str(unmeasured.id)], none())
            assert_that(one["fits_storage"], equal_to(False))


def test_a_managed_update_rollback_is_never_refused_for_size():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        _agent_has(context, 1 * _GIB)
        target = _measured(context, 2 * _GIB)

        with when("a managed update rolls back to a backup it took minutes earlier"):
            context.injector.get(RestorePointService).restore_restore_point(
                context.agent.id,
                target.id,
                AgentRestorePointRestore(),
                CurrentUserContext(
                    user=context.user,
                    organization_ids=[context.organization.id],
                    user_organization_map={context.organization.id: context.organization_user},
                    current_user_organization=context.organization_user,
                ),
                managed_update=True,
            )

        with then("the restore runs"):
            assert_that(context.injector.get(KubernetesClient).create_job.called, equal_to(True))


def test_a_restore_its_job_finds_too_large_leaves_the_restore_point_ready_and_says_why():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        reason = "The restore point's files take 2.00 GiB, more than the 0.98 GiB the agent's storage holds."
        _, k8s = _restore_failed(context, exit_code=EXIT_RESTORE_TOO_LARGE, logs=reason)

        with when("the restore Job refused the archive before taking any backup"):
            rows = _rows_by_origin(context)

        with then("the restore point can still be used, says why, and the unused backup is released"):
            restored = rows[RestorePointOrigin.MANUAL.value]
            assert_that(restored["status"], equal_to(RestorePointStatus.READY.value))
            assert_that(restored["failure_reason"], equal_to(reason))
            assert_that(rows[RestorePointOrigin.PRE_RESTORE.value]["status"], equal_to(RestorePointStatus.FAILED.value))
            assert_that(k8s.delete_pvc.called, equal_to(True))
