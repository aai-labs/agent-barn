"""Integration tests for running a move of an Agent's data to a volume of another size (AF-500).

The cluster is a mock: volume claims live in a dict, and each test decides how its capture and
restore Jobs end. What is checked is what the move does with the Agent, its volume and its backup.

- A move stops the Agent, backs its files up, replaces its volume at the new size, restores the
  files onto it, records the size and starts the Agent again. The backup goes once it is not needed.
- Before the old volume is deleted, any failure leaves the Agent as it was, started again.
- After it, a failed restore puts the volume back at its old size with the files on it. If that
  fails too, or anything is in doubt, the move stops where it is, interrupted, keeping the backup.
- An interrupted move resumes from the step it reached.
- A volume is only deleted once no Job mounts it, as in the cluster: the move removes the finished
  restore point Jobs that still mount the Agent's, and leaves a running one alone.
"""

import json
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest
from fastapi import HTTPException, status
from hamcrest import assert_that, contains_string, equal_to, has_length, none, not_none
from kubernetes.client import (
    V1Job,
    V1JobCondition,
    V1JobSpec,
    V1JobStatus,
    V1ObjectMeta,
    V1PersistentVolumeClaim,
    V1PersistentVolumeClaimSpec,
    V1PersistentVolumeClaimVolumeSource,
    V1PodSpec,
    V1PodTemplateSpec,
    V1ResourceRequirements,
    V1Volume,
)
from kubernetes.client.exceptions import ApiException

from api.core.config import Config
from api.domains.agent_storage_sizes.models import GIB, AgentStorageSize
from api.domains.agents import service as agent_service
from api.domains.agents.builders.restore_point import COMPONENT_LABEL, COMPONENT_LABEL_KEY
from api.domains.agents.models import (
    STORAGE_MOVE_MAX_AUTOMATIC_RESUMES,
    Agent,
    AgentRestorePoint,
    AgentStatus,
    RestorePointOrigin,
    RestorePointStatus,
    StorageMoveOutcome,
    StorageMoveStep,
    storage_move_in_flight,
    storage_move_unfinished,
)
from api.domains.agents.repository import AgentRepository
from api.domains.agents.restore_point_job import EXIT_RESTORE_FAILED, EXIT_RESTORE_TOO_LARGE
from api.domains.agents.storage_move import NOT_STOPPED_DETAIL, StorageMoveService
from api.domains.agents.storage_move_resume import StorageMoveResumeRunner
from api.domains.events import ActorIdentity, ActorIdentityType
from api.domains.events.catalog import AGENT_FAILED
from api.domains.events.models import OutboxMessage
from api.domains.restore_points.repository import RestorePointRepository
from api.infrastructure.kubernetes import KubernetesClient
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.tests.core.givenpy import given, then, when
from api.tests.core.modules import create_test_client, prepare_api_server, prepare_injector, set_env_variable
from api.tests.steps.agent import (
    TEST_ENCRYPTION_KEY,
    MockK8sModule,
    MockLiteLLMModule,
    there_is_an_agent,
    use_org_for_auth,
)
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.organization import there_is_an_organization_with_user_and_access_token

_GIVEN = [
    set_env_variable(
        {
            "AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY,
            "LITELLM_BASE_URL": "http://litellm:4000",
            "LITELLM_SECRET_NAME": "litellm",
            "AGENT_DEFAULT_MODEL": "litellm/openrouter/gpt-5-mini",
            "AGENT_LITELLM_BASE_URL": "http://litellm:4000",
            "API_IMAGE": "registry.example.com/agentbarn-api:test",
            "AGENT_UPDATE_READY_POLL_SECONDS": "0",
        }
    ),
    prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
    prepare_api_server(),
    create_test_client(),
    database_repo_is_ready(),
    database_is_clean(),
    there_is_an_organization_with_user_and_access_token(email="storage-move-runs@example.com"),
    use_org_for_auth(),
]

_READY = ("ready", None)


@pytest.fixture(autouse=True)
def _volume_deletion_waits_no_time(monkeypatch):
    """A claim still being deleted is seen at once rather than after the move's real wait."""
    monkeypatch.setattr(agent_service, "STORAGE_MOVE_VOLUME_DELETE_TIMEOUT_SECONDS", 0)
    monkeypatch.setattr(agent_service, "RESTORE_POINT_POD_TERMINATION_POLL_SECONDS", 0)


_OLD_CLAIM = "20Gi"


def _delegate(context) -> PostgresRepositoryDelegate:
    return context.injector.get(PostgresRepositoryDelegate)


def _k8s(context):
    return context.injector.get(KubernetesClient)


def _stored_agent(context) -> Agent:
    agent = _delegate(context).find_by_id(Agent, context.agent.id)
    assert agent is not None
    return agent


def _volume_name(context) -> str:
    return f"agent-{context.agent.id}"


def _small(context) -> AgentStorageSize:
    size = AgentStorageSize(name="Small", storage_bytes=5 * GIB, sort_order=5)
    _delegate(context).save(size)
    return size


class _Cluster:
    """Volume claims kept in a dict, and Jobs that end as each test says.

    `restores` lists how each restore Job ends, in the order they are created. Jobs stay, finished
    or not, until deleted, and a claim any of them mounts is only marked for deletion, as volume
    protection does: it goes once the last Job mounting it does.
    """

    def __init__(self, context, *, content_bytes: int, capture_ok: bool = True, restores=("ok",)):
        self.claims: dict[str, V1PersistentVolumeClaim] = {}
        self.jobs: dict[str, V1Job] = {}
        self.terminating: set[str] = set()
        self.agent_claims_created: list[str] = []
        self.volume = _volume_name(context)
        self._restore_outcomes = list(restores)
        self._restore_jobs: dict[str, str] = {}
        self._capture_ok = capture_ok
        self.capture_running = False
        self.captures_started = 0
        self.restore_envs: list[dict[str, str]] = []
        self._manifest = json.dumps({"bytes": 4096, "file_count": 3, "content_bytes": content_bytes})
        self.claims[self.volume] = self._claim(self.volume, _OLD_CLAIM)

        k8s = _k8s(context)
        k8s.create_pvc.side_effect = self._create_pvc
        k8s.get_pvc.side_effect = lambda name, namespace: self.claims.get(name)
        k8s.delete_pvc.side_effect = self._delete_pvc
        k8s.create_job.side_effect = self._create_job
        k8s.delete_job.side_effect = self._delete_job
        k8s.list_jobs.side_effect = self._list_jobs
        k8s.has_pods_for_deployment.return_value = False
        k8s.get_job.side_effect = self._get_job
        k8s.read_job_logs.side_effect = self._logs
        k8s.get_job_exit_code.side_effect = lambda name, namespace: {
            "failed": EXIT_RESTORE_FAILED,
            "too_large": EXIT_RESTORE_TOO_LARGE,
        }.get(self._outcome(name))
        k8s.get_pod_name_for_job.return_value = "job-pod"
        k8s.read_pod_logs.return_value = ""
        k8s.get_pod_readiness.return_value = _READY

    @staticmethod
    def _claim(name: str, quantity: str) -> V1PersistentVolumeClaim:
        return V1PersistentVolumeClaim(
            metadata=V1ObjectMeta(name=name),
            spec=V1PersistentVolumeClaimSpec(resources=V1ResourceRequirements(requests={"storage": quantity})),
        )

    def _create_pvc(self, namespace, manifest):
        name = manifest.metadata.name
        if name in self.claims:
            return self.claims[name]
        quantity = manifest.spec.resources.requests["storage"]
        if name == self.volume:
            self.agent_claims_created.append(quantity)
        self.claims[name] = self._claim(name, quantity)
        return self.claims[name]

    def _mounted(self, claim: str) -> bool:
        return any(claim in _claims_of(job) for job in self.jobs.values())

    def _delete_pvc(self, name, namespace):
        if name not in self.claims:
            return
        if self._mounted(name):
            self.terminating.add(name)
        else:
            self.claims.pop(name)

    def _create_job(self, namespace, manifest):
        if manifest.metadata.name.startswith("rp-cap-"):
            self.captures_started += 1
        if manifest.metadata.name.startswith("rp-res-"):
            container = manifest.spec.template.spec.containers[0]
            self.restore_envs.append({env.name: env.value for env in container.env or []})
        self.jobs[manifest.metadata.name] = manifest
        return manifest

    def _delete_job(self, name, namespace):
        self.jobs.pop(name, None)
        for claim in [c for c in self.terminating if not self._mounted(c)]:
            self.terminating.discard(claim)
            self.claims.pop(claim, None)

    def _list_jobs(self, namespace, label_selector=""):
        wanted = {key: value for key, _, value in (term.partition("=") for term in label_selector.split(",") if term)}
        return [
            V1Job(metadata=job.metadata, spec=job.spec, status=self._get_job(name, namespace).status)
            for name, job in self.jobs.items()
            if all((job.metadata.labels or {}).get(k) == v for k, v in wanted.items())
        ]

    def add_running_job(self, name: str, *claims: str) -> None:
        """A restore point Job, not the move's, still running with these claims mounted."""
        volumes = [
            V1Volume(name=f"volume-{i}", persistent_volume_claim=V1PersistentVolumeClaimVolumeSource(claim_name=c))
            for i, c in enumerate(claims)
        ]
        self.jobs[name] = V1Job(
            metadata=V1ObjectMeta(name=name, labels={COMPONENT_LABEL_KEY: COMPONENT_LABEL}),
            spec=V1JobSpec(template=V1PodTemplateSpec(spec=V1PodSpec(containers=[], volumes=volumes))),
        )
        self._restore_jobs[name] = "running"

    def _outcome(self, job_name: str) -> str:
        if job_name.startswith("rp-cap-"):
            if self.capture_running:
                return "running"
            return "ok" if self._capture_ok else "failed"
        if job_name not in self._restore_jobs:
            self._restore_jobs[job_name] = self._restore_outcomes.pop(0) if self._restore_outcomes else "ok"
        return self._restore_jobs[job_name]

    def _get_job(self, name, namespace):
        outcome = self._outcome(name)
        if outcome == "running":
            return V1Job(status=V1JobStatus(active=1))
        if outcome == "ok":
            return V1Job(status=V1JobStatus(succeeded=1, conditions=[V1JobCondition(type="Complete", status="True")]))
        return V1Job(status=V1JobStatus(failed=1, conditions=[V1JobCondition(type="Failed", status="True")]))

    def _logs(self, name, namespace):
        if name.startswith("rp-cap-"):
            return self._manifest + "\n" if self._capture_ok else "capture failed: disk error"
        if self._outcome(name) == "too_large":
            return "The restore point's files take 5.00 GiB, more than the 4.92 GiB the agent's storage holds."
        return "restore failed: no space left on device" if self._outcome(name) == "failed" else ""

    def finish_running_restores(self) -> None:
        """A restore Job the move stopped waiting for ends, as one does once it is done or past its
        deadline."""
        for name, outcome in self._restore_jobs.items():
            if outcome == "running":
                self._restore_jobs[name] = "ok"

    @property
    def agent_volume_request(self) -> str | None:
        claim = self.claims.get(self.volume)
        return claim.spec.resources.requests["storage"] if claim is not None else None


def _claims_of(job: V1Job) -> set[str]:
    volumes = job.spec.template.spec.volumes if job.spec and job.spec.template.spec else None
    return {v.persistent_volume_claim.claim_name for v in volumes or [] if v.persistent_volume_claim}


def _actor(context) -> ActorIdentity:
    return ActorIdentity(type=ActorIdentityType.USER, id=context.user.id, organization_id=context.organization.id)


def _move(context, target: AgentStorageSize, *, restart: bool) -> None:
    """Claim a move and run it the way the background task does."""
    claimed = context.injector.get(AgentRepository).claim_storage_move(
        context.agent.id, target_size_id=target.id, by_platform=False, restart=restart
    )
    assert claimed
    context.injector.get(StorageMoveService).run(context.agent.id, _actor(context), "Owner")


def _resume(context) -> None:
    assert context.injector.get(AgentRepository).resume_storage_move(context.agent.id)
    context.injector.get(StorageMoveService).run(context.agent.id, _actor(context), "Owner")


def _backups(context) -> list[AgentRestorePoint]:
    return context.injector.get(RestorePointRepository).find_for_agent_by_origin(
        context.agent.id, (RestorePointOrigin.PRE_STORAGE_MOVE,), tuple(RestorePointStatus)
    )


def _deployments_created(context) -> int:
    return _k8s(context).create_deployment.call_count


# --- a move that succeeds -------------------------------------------------------------


def test_a_running_agent_moves_to_a_smaller_volume_and_runs_again():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        small = _small(context)
        cluster = _Cluster(context, content_bytes=1 * GIB)

        with when("a running Agent on a 20Gi volume is moved to Small"):
            _move(context, small, restart=True)

        with then("its volume asks for 5Gi, it runs again on Small, and the backup is gone"):
            assert_that(cluster.agent_volume_request, equal_to("5Gi"))
            agent = _stored_agent(context)
            assert_that(agent.status, equal_to(AgentStatus.RUNNING))
            assert_that(agent.agent_storage_size_id, equal_to(small.id))
            assert_that(agent.provisioned_storage_bytes, equal_to(5 * GIB))
            assert_that(agent.storage_move_outcome, equal_to(StorageMoveOutcome.SUCCEEDED))
            assert_that(agent.storage_move_step, none())
            assert_that(agent.storage_move_restore_point_id, none())
            assert_that(_backups(context), has_length(0))
            # Restored as the volume they came from, even onto one an earlier attempt half wrote.
            [restore_env] = cluster.restore_envs
            assert_that(restore_env.get("RESTORE_POINT_OWNER"), equal_to("recorded"))


@pytest.mark.parametrize("edited_gibibytes", [3, 6], ids=["smaller", "larger"])
def test_a_size_edited_while_the_files_move_records_the_volume_the_agent_got(monkeypatch, edited_gibibytes):
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        small = _small(context)
        cluster = _Cluster(context, content_bytes=1 * GIB)
        agents = context.injector.get(StorageMoveService).agents
        replace_volume = agents.replace_volume

        def replace_then_edit(agent_id, storage_bytes):
            replace_volume(agent_id, storage_bytes)
            small.storage_bytes = edited_gibibytes * GIB
            _delegate(context).save(small)

        monkeypatch.setattr(agents, "replace_volume", replace_then_edit)

        with when("a Platform Administrator edits Small once the new volume exists"):
            _move(context, small, restart=False)

        with then("the move finishes on Small, recording the 5Gi volume it really has"):
            assert_that(cluster.agent_volume_request, equal_to("5Gi"))
            agent = _stored_agent(context)
            assert_that(agent.storage_move_outcome, equal_to(StorageMoveOutcome.SUCCEEDED))
            assert_that(agent.agent_storage_size_id, equal_to(small.id))
            assert_that(agent.provisioned_storage_bytes, equal_to(5 * GIB))


def test_a_stopped_agent_moves_and_stays_stopped():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        small = _small(context)
        cluster = _Cluster(context, content_bytes=1 * GIB)

        with when("a stopped Agent is moved to Small"):
            _move(context, small, restart=False)

        with then("its files are on a 5Gi volume and nothing started it"):
            assert_that(cluster.agent_volume_request, equal_to("5Gi"))
            agent = _stored_agent(context)
            assert_that(agent.status, equal_to(AgentStatus.STOPPED))
            assert_that(agent.agent_storage_size_id, equal_to(small.id))
            assert_that(agent.provisioned_storage_bytes, equal_to(5 * GIB))
            assert_that(agent.storage_move_outcome, equal_to(StorageMoveOutcome.SUCCEEDED))
            assert_that(_deployments_created(context), equal_to(0))


def test_a_moved_agent_forgets_how_full_its_old_volume_was():
    # The figures and the alert were the old volume's: the new one alerts afresh once measured.
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        small = _small(context)
        _Cluster(context, content_bytes=1 * GIB)
        context.injector.get(AgentRepository).record_volume_state(
            context.agent.id,
            volume_used_bytes=19 * GIB,
            volume_available_bytes=GIB,
            volume_measured_at=datetime(2026, 12, 6, 9, 30, tzinfo=UTC),
            volume_not_measured=None,
            volume_alerted_level="critical",
        )

        with when("it is moved to Small"):
            _move(context, small, restart=False)

        with then("nothing of the old volume's fullness is kept"):
            agent = _stored_agent(context)
            assert_that(
                (agent.volume_used_bytes, agent.volume_measured_at, agent.volume_alerted_level),
                equal_to((None, None, None)),
            )


def test_a_move_whose_agent_does_not_come_back_up_keeps_its_backup():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        small = _small(context)
        _Cluster(context, content_bytes=1 * GIB)
        _k8s(context).get_pod_readiness.return_value = ("crashed", "CreateContainerConfigError")

        with when("the files move, but the Agent never becomes ready on the new volume"):
            _move(context, small, restart=True)

        with then("the move is done, and its backup stays in case the files are the reason"):
            agent = _stored_agent(context)
            assert_that(agent.agent_storage_size_id, equal_to(small.id))
            assert_that(agent.storage_move_outcome, equal_to(StorageMoveOutcome.SUCCEEDED))
            [backup] = _backups(context)
            assert_that(backup.status, equal_to(RestorePointStatus.READY))
            assert_that(agent.storage_move_restore_point_id, equal_to(backup.id))


def _failed_agents(context) -> list[str]:
    return [
        message.payload["agent_id"]
        for message in _delegate(context).find_all(OutboxMessage)
        if message.event_name == AGENT_FAILED
    ]


@pytest.mark.parametrize(
    ("cluster", "outcome"),
    [
        ({}, StorageMoveOutcome.SUCCEEDED),
        ({"capture_ok": False}, StorageMoveOutcome.BACKUP_FAILED),
        ({"restores": ("failed", "ok")}, StorageMoveOutcome.MOVE_FAILED),
    ],
    ids=["moved", "unchanged", "recovered"],
)
def test_a_move_whose_agent_cannot_start_again_is_reported_once(cluster, outcome):
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        small = _small(context)
        _Cluster(context, content_bytes=1 * GIB, **cluster)
        _k8s(context).create_deployment.side_effect = RuntimeError("cluster said no")

        with when("the move ends but the Agent cannot be started"):
            _move(context, small, restart=True)

        with then("the Agent is in ERROR and one failure is raised"):
            agent = _stored_agent(context)
            assert_that((agent.status, agent.storage_move_outcome), equal_to((AgentStatus.ERROR, outcome)))
            assert_that(_failed_agents(context), equal_to([str(agent.id)]))


def test_a_move_stays_open_when_its_failure_cannot_be_recorded(monkeypatch):
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        _Cluster(context, content_bytes=1 * GIB)
        _k8s(context).create_deployment.side_effect = RuntimeError("cluster said no")
        repository = context.injector.get(AgentRepository)

        with when("the failure of its start cannot be recorded"), monkeypatch.context() as broken:
            broken.setattr(repository, "_stage_failure", Mock(side_effect=RuntimeError("database went away")))
            _move(context, _small(context), restart=True)

        with then("the move can be finished later, and reports the failure then"):
            assert_that(_stored_agent(context).storage_move_step, equal_to(StorageMoveStep.STARTING))
            assert_that(_failed_agents(context), equal_to([]))
            _resume(context)
            assert_that(_stored_agent(context).storage_move_step, none())
            assert_that(_failed_agents(context), equal_to([str(context.agent.id)]))


def test_a_move_of_a_stopped_agent_in_error_raises_nothing():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.ERROR)]) as context:
        _Cluster(context, content_bytes=1 * GIB)

        _move(context, _small(context), restart=False)

        assert_that(_failed_agents(context), equal_to([]))


# --- a move that stops before the old volume goes ---------------------------------------


@pytest.mark.parametrize(
    "content_gibibytes",
    # 4.3 GiB is under 90% of Small's nominal 5 GiB, but over 90% of what a 5 GiB volume holds.
    [4.6, 4.3],
    ids=["over-90-percent-of-the-size", "over-90-percent-of-what-it-holds"],
)
def test_files_that_would_not_fit_leave_the_agent_where_it_was(content_gibibytes):
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        small = _small(context)
        cluster = _Cluster(context, content_bytes=int(content_gibibytes * GIB))

        with when("the Agent's files take more than 90% of what Small holds"):
            _move(context, small, restart=True)

        with then("the volume is never touched, the Agent runs again, and it says why"):
            assert_that(cluster.agent_claims_created, equal_to([]))
            assert_that(cluster.agent_volume_request, equal_to(_OLD_CLAIM))
            agent = _stored_agent(context)
            assert_that(agent.status, equal_to(AgentStatus.RUNNING))
            assert_that(agent.agent_storage_size_id, none())
            assert_that(agent.storage_move_outcome, equal_to(StorageMoveOutcome.TOO_LARGE))
            assert_that(agent.storage_move_failure_reason or "", contains_string("Small"))
            assert_that(_backups(context), has_length(0))


def test_a_move_that_stops_while_ending_unchanged_can_still_be_finished(monkeypatch):
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        small = _small(context)
        cluster = _Cluster(context, content_bytes=int(4.6 * GIB))
        agents = context.injector.get(StorageMoveService).agents
        start = agents.start_for_storage_move
        calls = []

        def dies_the_first_time(agent_id, actor):
            calls.append(agent_id)
            if len(calls) == 1:
                raise RuntimeError("the API went away")
            return start(agent_id, actor)

        monkeypatch.setattr(agents, "start_for_storage_move", dies_the_first_time)
        _move(context, small, restart=True)

        with when("the move, stopped while it ended with the files too large, is finished"):
            _resume(context)

        with then("it ends as too large, the Agent runs again, and the backup is gone"):
            agent = _stored_agent(context)
            assert_that(agent.storage_move_outcome, equal_to(StorageMoveOutcome.TOO_LARGE))
            assert_that(storage_move_unfinished(agent), equal_to(False))
            assert_that(agent.status, equal_to(AgentStatus.RUNNING))
            assert_that(agent.storage_move_restore_point_id, none())
            assert_that([b for b in _backups(context) if b.status == RestorePointStatus.READY], has_length(0))
            assert_that(cluster.agent_volume_request, equal_to(_OLD_CLAIM))


def test_a_backup_that_fails_leaves_the_agent_where_it_was():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        small = _small(context)
        cluster = _Cluster(context, content_bytes=1 * GIB, capture_ok=False)

        with when("the backup cannot be taken"):
            _move(context, small, restart=True)

        with then("the volume is never touched and the Agent runs again"):
            assert_that(cluster.agent_claims_created, equal_to([]))
            assert_that(cluster.agent_volume_request, equal_to(_OLD_CLAIM))
            agent = _stored_agent(context)
            assert_that(agent.status, equal_to(AgentStatus.RUNNING))
            assert_that(agent.agent_storage_size_id, none())
            assert_that(agent.storage_move_outcome, equal_to(StorageMoveOutcome.BACKUP_FAILED))
            assert_that(agent.storage_move_failure_reason, equal_to("capture failed: disk error"))
            assert_that(storage_move_unfinished(agent), equal_to(False))


def test_an_agent_that_cannot_be_stopped_is_left_running_and_says_why(monkeypatch):
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        small = _small(context)
        cluster = _Cluster(context, content_bytes=1 * GIB)

        def busy(agent_id, actor):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="lifecycle operation in progress")

        agents = context.injector.get(agent_service.AgentService)
        monkeypatch.setattr(agents, "stop_for_storage_move", busy)
        starts: list = []
        monkeypatch.setattr(agents, "start_for_storage_move", lambda agent_id, actor: starts.append(agent_id))

        with when("the Agent cannot be stopped for the move"):
            _move(context, small, restart=True)

        with then("no backup is taken, the running Agent is not started again, and the move says why"):
            assert_that(cluster.captures_started, equal_to(0))
            assert_that(starts, equal_to([]))
            agent = _stored_agent(context)
            assert_that(agent.status, equal_to(AgentStatus.RUNNING))
            assert_that(agent.storage_move_outcome, equal_to(StorageMoveOutcome.NOT_STOPPED))
            assert_that(agent.storage_move_failure_reason, equal_to(NOT_STOPPED_DETAIL))
            assert_that(agent.storage_move_restore_point_id, none())
            assert_that(storage_move_unfinished(agent), equal_to(False))


def test_a_backup_found_failed_after_it_was_measured_leaves_the_agent_where_it_was(monkeypatch):
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        small = _small(context)
        cluster = _Cluster(context, content_bytes=1 * GIB)
        restore_points = context.injector.get(StorageMoveService).restore_points
        wait = restore_points.wait_until_terminal

        def found_failed(*args, **kwargs):
            # A ready backup later marked failed keeps the size it measured.
            row = wait(*args, **kwargs)
            return row.model_copy(update={"status": RestorePointStatus.FAILED, "failure_reason": "archive lost"})

        monkeypatch.setattr(restore_points, "wait_until_terminal", found_failed)

        with when("the backup measured the files, but is failed by the time the move reads it"):
            _move(context, small, restart=True)

        with then("the volume is never touched, and the move says why"):
            assert_that(cluster.agent_claims_created, equal_to([]))
            agent = _stored_agent(context)
            assert_that(agent.storage_move_outcome, equal_to(StorageMoveOutcome.BACKUP_FAILED))
            assert_that(agent.storage_move_failure_reason, equal_to("archive lost"))
            assert_that(agent.status, equal_to(AgentStatus.RUNNING))


def test_a_backup_still_running_when_the_wait_ends_leaves_the_move_interrupted():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        small = _small(context)
        cluster = _Cluster(context, content_bytes=1 * GIB)
        cluster.capture_running = True
        context.injector.get(Config).restore_point_capture_timeout_seconds = 0

        with when("the backup has not finished when the move stops waiting"):
            _move(context, small, restart=True)

        with then("the Agent is not started while its files are still being read, and the backup is kept"):
            agent = _stored_agent(context)
            assert_that(agent.storage_move_step, equal_to(StorageMoveStep.CAPTURING))
            assert_that(storage_move_in_flight(agent), equal_to(False))
            assert_that(agent.status, equal_to(AgentStatus.STOPPED))
            assert_that(agent.storage_move_outcome, none())
            assert_that(_backups(context), has_length(1))
            assert_that(agent.storage_move_restore_point_id, equal_to(_backups(context)[0].id))
            assert_that(cluster.agent_volume_request, equal_to(_OLD_CLAIM))


def test_a_move_interrupted_while_backing_up_resumes_with_the_same_backup():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        small = _small(context)
        cluster = _Cluster(context, content_bytes=1 * GIB)
        cluster.capture_running = True
        config = context.injector.get(Config)
        config.restore_point_capture_timeout_seconds = 0
        _move(context, small, restart=True)
        config.restore_point_capture_timeout_seconds = 60
        cluster.capture_running = False

        with when("the interrupted move is resumed once the backup has finished"):
            _resume(context)

        with then("it moves the files from that backup and runs the Agent again"):
            agent = _stored_agent(context)
            assert_that(agent.storage_move_outcome, equal_to(StorageMoveOutcome.SUCCEEDED))
            assert_that(agent.status, equal_to(AgentStatus.RUNNING))
            assert_that(cluster.agent_claims_created, equal_to(["5Gi"]))
            assert_that(_backups(context), has_length(0))


def test_a_move_that_stopped_once_its_backup_started_resumes_with_that_backup(monkeypatch):
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        small = _small(context)
        cluster = _Cluster(context, content_bytes=1 * GIB)
        restore_points = context.injector.get(StorageMoveService).restore_points
        capture = restore_points.capture_for_storage_move

        def starts_then_dies(*args, **kwargs):
            capture(*args, **kwargs)
            raise SystemExit("the API went away")

        monkeypatch.setattr(restore_points, "capture_for_storage_move", starts_then_dies)
        with pytest.raises(SystemExit):
            _move(context, small, restart=True)
        monkeypatch.setattr(restore_points, "capture_for_storage_move", capture)
        context.injector.get(AgentRepository).release_storage_move(context.agent.id)

        with when("the move is finished"):
            _resume(context)

        with then("it moves the files from the one backup it started, and takes no other"):
            agent = _stored_agent(context)
            assert_that(agent.storage_move_outcome, equal_to(StorageMoveOutcome.SUCCEEDED))
            assert_that(agent.status, equal_to(AgentStatus.RUNNING))
            assert_that(cluster.agent_claims_created, equal_to(["5Gi"]))
            assert_that(cluster.captures_started, equal_to(1))
            assert_that(_backups(context), has_length(0))


def test_a_move_that_stopped_before_its_backup_started_takes_it_when_resumed(monkeypatch):
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        small = _small(context)
        cluster = _Cluster(context, content_bytes=1 * GIB)
        restore_points = context.injector.get(StorageMoveService).restore_points
        capture = restore_points.capture_for_storage_move

        def dies_first(*args, **kwargs):
            raise SystemExit("the API went away")

        monkeypatch.setattr(restore_points, "capture_for_storage_move", dies_first)
        with pytest.raises(SystemExit):
            _move(context, small, restart=True)
        monkeypatch.setattr(restore_points, "capture_for_storage_move", capture)
        context.injector.get(AgentRepository).release_storage_move(context.agent.id)

        with when("the move is finished"):
            _resume(context)

        with then("it takes the backup then, and moves the files"):
            agent = _stored_agent(context)
            assert_that(agent.storage_move_outcome, equal_to(StorageMoveOutcome.SUCCEEDED))
            assert_that(cluster.captures_started, equal_to(1))
            assert_that(cluster.agent_claims_created, equal_to(["5Gi"]))


# --- a move that fails once the old volume is gone --------------------------------------


def test_a_failed_restore_puts_the_volume_back_at_its_old_size_with_the_files():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        small = _small(context)
        cluster = _Cluster(context, content_bytes=1 * GIB, restores=("failed", "ok"))

        with when("the files cannot be restored onto the 5Gi volume"):
            _move(context, small, restart=True)

        with then("the volume is 20Gi again with the files back, the Agent runs, and the backup stays"):
            assert_that(cluster.agent_claims_created, equal_to(["5Gi", _OLD_CLAIM]))
            assert_that(cluster.agent_volume_request, equal_to(_OLD_CLAIM))
            agent = _stored_agent(context)
            assert_that(agent.status, equal_to(AgentStatus.RUNNING))
            assert_that(agent.agent_storage_size_id, none())
            assert_that(agent.provisioned_storage_bytes, equal_to(20 * GIB))
            assert_that(agent.storage_move_outcome, equal_to(StorageMoveOutcome.MOVE_FAILED))
            assert_that(agent.storage_move_failure_reason, not_none())
            [backup] = _backups(context)
            assert_that(backup.status, equal_to(RestorePointStatus.READY))


def test_a_new_volume_the_cluster_refuses_puts_the_old_one_back():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        small = _small(context)
        cluster = _Cluster(context, content_bytes=1 * GIB)
        create = _k8s(context).create_pvc.side_effect

        def refuse_the_small_volume(namespace, manifest):
            if manifest.metadata.name == cluster.volume and manifest.spec.resources.requests["storage"] == "5Gi":
                raise ApiException(status=403, reason="exceeded quota")
            return create(namespace, manifest)

        _k8s(context).create_pvc.side_effect = refuse_the_small_volume

        with when("the cluster refuses to create the 5Gi volume"):
            _move(context, small, restart=False)

        with then("the 20Gi volume is created again with the files on it"):
            assert_that(cluster.agent_volume_request, equal_to(_OLD_CLAIM))
            agent = _stored_agent(context)
            assert_that(agent.storage_move_outcome, equal_to(StorageMoveOutcome.MOVE_FAILED))
            assert_that(agent.agent_storage_size_id, none())


def test_a_recovery_that_fails_too_leaves_the_move_interrupted_and_the_agent_stopped():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        small = _small(context)
        _Cluster(context, content_bytes=1 * GIB, restores=("failed", "failed"))

        with when("neither the new volume nor the old size can take the files back"):
            _move(context, small, restart=True)

        with then("the move stops while recovering, nothing starts the Agent, and the backup can be used again"):
            agent = _stored_agent(context)
            assert_that(agent.status, equal_to(AgentStatus.STOPPED))
            assert_that(agent.storage_move_step, equal_to(StorageMoveStep.RECOVERING))
            assert_that(storage_move_in_flight(agent), equal_to(False))
            assert_that(storage_move_unfinished(agent), equal_to(True))
            assert_that(agent.storage_move_failure_reason, not_none())
            [backup] = _backups(context)
            assert_that(backup.status, equal_to(RestorePointStatus.READY))


def test_a_restore_still_running_when_the_wait_ends_leaves_the_move_interrupted():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        small = _small(context)
        cluster = _Cluster(context, content_bytes=1 * GIB, restores=("running",))
        context.injector.get(Config).restore_point_restore_timeout_seconds = 0

        with when("the restore onto the new volume has not finished when the move stops waiting"):
            _move(context, small, restart=False)

        with then("nothing is undone on a guess: the move waits to be finished, at the restore"):
            agent = _stored_agent(context)
            assert_that(agent.storage_move_step, equal_to(StorageMoveStep.RESTORING))
            assert_that(storage_move_in_flight(agent), equal_to(False))
            assert_that(cluster.agent_claims_created, equal_to(["5Gi"]))


def test_files_the_new_volume_cannot_hold_put_the_volume_back_at_its_old_size():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        small = _small(context)
        cluster = _Cluster(context, content_bytes=1 * GIB, restores=("too_large", "ok"))

        with when("the restore onto the new volume finds the files too large for it"):
            _move(context, small, restart=True)

        with then("the move is not taken for done: the volume is back at its old size, with the files"):
            assert_that(cluster.agent_volume_request, equal_to(_OLD_CLAIM))
            agent = _stored_agent(context)
            assert_that(agent.storage_move_outcome, equal_to(StorageMoveOutcome.MOVE_FAILED))
            assert_that(agent.agent_storage_size_id, none())
            assert_that(agent.status, equal_to(AgentStatus.RUNNING))


# --- the Jobs that mount the Agent's volume ----------------------------------------------


def test_the_finished_backup_job_no_longer_holds_the_old_volume():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        small = _small(context)
        cluster = _Cluster(context, content_bytes=1 * GIB)

        with when("a move replaces the volume its finished backup Job still mounts"):
            _move(context, small, restart=True)

        with then("the old volume is deleted, and the Agent runs again on the new one"):
            assert_that(cluster.agent_claims_created, equal_to(["5Gi"]))
            assert_that(cluster.terminating, equal_to(set()))
            agent = _stored_agent(context)
            assert_that(agent.storage_move_outcome, equal_to(StorageMoveOutcome.SUCCEEDED))
            assert_that(agent.status, equal_to(AgentStatus.RUNNING))


def test_a_job_still_running_on_the_volume_is_left_alone_and_the_move_waits():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        small = _small(context)
        cluster = _Cluster(context, content_bytes=1 * GIB)
        cluster.add_running_job("rp-res-elsewhere", cluster.volume, "restore-point-elsewhere")

        with when("a move meets a Job that is still running with the Agent's volume mounted"):
            _move(context, small, restart=False)

        with then("the Job runs on, no new volume is made, and the move stops to be finished later"):
            assert_that("rp-res-elsewhere" in cluster.jobs, equal_to(True))
            assert_that(cluster.agent_claims_created, equal_to([]))
            agent = _stored_agent(context)
            assert_that(agent.storage_move_step, equal_to(StorageMoveStep.REPLACING))
            assert_that(storage_move_in_flight(agent), equal_to(False))
            [backup] = _backups(context)
            assert_that(backup.status, equal_to(RestorePointStatus.READY))


# --- resuming ---------------------------------------------------------------------------


def test_a_move_asked_for_as_the_last_one_ends_is_left_to_its_own_task(monkeypatch):
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        small = _small(context)
        _Cluster(context, content_bytes=1 * GIB)
        repository = context.injector.get(StorageMoveService).repository
        finish = repository.finish_storage_move

        def finish_then_ask_again(agent_id, *args, **kwargs):
            finish(agent_id, *args, **kwargs)
            assert repository.claim_storage_move(agent_id, target_size_id=None, by_platform=False, restart=False)

        monkeypatch.setattr(repository, "finish_storage_move", finish_then_ask_again)

        with when("another move is claimed the moment the first one ends"):
            _move(context, small, restart=False)

        with then("the first move's task neither runs the new move nor makes it read as interrupted"):
            agent = _stored_agent(context)
            assert_that(agent.storage_move_step, equal_to(StorageMoveStep.CAPTURING))
            assert_that(agent.storage_move_restore_point_id, none())
            assert_that(storage_move_in_flight(agent), equal_to(True))


def test_an_interrupted_move_resumes_from_the_restore_and_finishes():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        small = _small(context)
        cluster = _Cluster(context, content_bytes=1 * GIB, restores=("running", "ok"))
        config = context.injector.get(Config)
        config.restore_point_restore_timeout_seconds = 0
        _move(context, small, restart=False)
        config.restore_point_restore_timeout_seconds = 60
        cluster.finish_running_restores()

        with when("the interrupted move is resumed"):
            _resume(context)

        with then("it restores again onto the new volume and finishes"):
            assert_that(cluster.agent_claims_created, equal_to(["5Gi"]))
            agent = _stored_agent(context)
            assert_that(agent.storage_move_outcome, equal_to(StorageMoveOutcome.SUCCEEDED))
            assert_that(agent.agent_storage_size_id, equal_to(small.id))
            assert_that(_backups(context), has_length(0))


def test_a_move_interrupted_while_recovering_resumes_the_recovery():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        small = _small(context)
        cluster = _Cluster(context, content_bytes=1 * GIB, restores=("failed", "failed", "ok"))
        _move(context, small, restart=True)

        with when("the move that stopped while recovering is resumed"):
            _resume(context)

        with then("the volume is back at its old size with the files, and the Agent runs again"):
            assert_that(cluster.agent_volume_request, equal_to(_OLD_CLAIM))
            agent = _stored_agent(context)
            assert_that(agent.status, equal_to(AgentStatus.RUNNING))
            assert_that(agent.storage_move_outcome, equal_to(StorageMoveOutcome.MOVE_FAILED))
            assert_that(agent.agent_storage_size_id, none())


def test_a_recovery_resumed_after_its_restore_finished_keeps_that_restore():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        cluster = _Cluster(context, content_bytes=1 * GIB, restores=("failed", "running"))
        config = context.injector.get(Config)
        config.restore_point_restore_timeout_seconds = 0
        _move(context, _small(context), restart=True)
        assert_that(_stored_agent(context).storage_move_step, equal_to(StorageMoveStep.RECOVERING))
        config.restore_point_restore_timeout_seconds = 60
        volumes_created = list(cluster.agent_claims_created)
        restores_started = len(cluster.restore_envs)

        with when("the recovery's restore finishes after the move stopped waiting, and it is resumed"):
            cluster.finish_running_restores()
            _resume(context)

        with then("it keeps the volume and the files that restore put back, and the Agent runs again"):
            assert_that(cluster.agent_claims_created, equal_to(volumes_created))
            assert_that(len(cluster.restore_envs), equal_to(restores_started))
            assert_that(cluster.agent_volume_request, equal_to(_OLD_CLAIM))
            agent = _stored_agent(context)
            assert_that(agent.status, equal_to(AgentStatus.RUNNING))
            assert_that(agent.storage_move_outcome, equal_to(StorageMoveOutcome.MOVE_FAILED))


# --- the sweep that finishes moves nobody is running ---------------------------------------


def _left_behind(
    context, *, beat_minutes_ago: int | None, auto_resumes: int = 0, target: AgentStorageSize | None = None
) -> None:
    """The move stopped at CAPTURING, as when the API restarts mid-move."""
    agent = _stored_agent(context)
    agent.storage_move_step = StorageMoveStep.CAPTURING
    agent.storage_move_target_size_id = (target or _small(context)).id
    agent.storage_move_restart = True
    agent.status = AgentStatus.STOPPED
    agent.storage_move_heartbeat_at = (
        None if beat_minutes_ago is None else datetime.now(UTC) - timedelta(minutes=beat_minutes_ago)
    )
    agent.storage_move_auto_resumes = auto_resumes
    _delegate(context).save(agent)


@pytest.mark.parametrize("beat_minutes_ago", [None, 20], ids=["its-task-let-go", "its-process-died"])
def test_the_sweep_finishes_a_move_nobody_is_running(beat_minutes_ago):
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        cluster = _Cluster(context, content_bytes=1 * GIB)
        _left_behind(context, beat_minutes_ago=beat_minutes_ago)

        with when("the sweep runs"):
            result = context.injector.get(StorageMoveResumeRunner).run_once()

        with then("it finishes the move, starts the Agent again, and counts the attempt"):
            assert_that((result.resumed, result.finished), equal_to((1, 1)))
            agent = _stored_agent(context)
            assert_that(agent.storage_move_outcome, equal_to(StorageMoveOutcome.SUCCEEDED))
            assert_that(agent.status, equal_to(AgentStatus.RUNNING))
            assert_that(cluster.agent_claims_created, equal_to(["5Gi"]))
            assert_that(agent.storage_move_auto_resumes, equal_to(1))


@pytest.mark.parametrize("beat_minutes_ago", [0, 5], ids=["beating", "quiet-for-a-few-minutes"])
def test_the_sweep_leaves_a_move_that_may_still_be_running(beat_minutes_ago):
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        cluster = _Cluster(context, content_bytes=1 * GIB)
        _left_behind(context, beat_minutes_ago=beat_minutes_ago)

        with when("the sweep runs while the move's own task may be between beats"):
            result = context.injector.get(StorageMoveResumeRunner).run_once()

        with then("it takes nothing over"):
            assert_that(result.resumed, equal_to(0))
            assert_that(cluster.captures_started, equal_to(0))
            assert_that(_stored_agent(context).storage_move_step, equal_to(StorageMoveStep.CAPTURING))


def test_the_sweep_gives_up_after_three_attempts_and_finishing_by_hand_starts_the_count_again():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        cluster = _Cluster(context, content_bytes=1 * GIB)
        _left_behind(context, beat_minutes_ago=None, auto_resumes=STORAGE_MOVE_MAX_AUTOMATIC_RESUMES)

        with when("the sweep runs on a move it has already tried three times"):
            result = context.injector.get(StorageMoveResumeRunner).run_once()

        with then("it leaves the move for someone to finish"):
            assert_that(result.resumed, equal_to(0))
            assert_that(cluster.captures_started, equal_to(0))

        with when("an Owner finishes it"):
            _resume(context)

        with then("it finishes, and the count starts again"):
            agent = _stored_agent(context)
            assert_that(agent.storage_move_outcome, equal_to(StorageMoveOutcome.SUCCEEDED))
            assert_that(agent.storage_move_auto_resumes, equal_to(0))


def test_a_move_the_sweep_cannot_finish_stays_interrupted_and_counts_the_attempt():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        cluster = _Cluster(context, content_bytes=1 * GIB)
        cluster.capture_running = True
        context.injector.get(Config).restore_point_capture_timeout_seconds = 0
        _left_behind(context, beat_minutes_ago=None, auto_resumes=1)

        with when("the sweep resumes a move whose backup is still being taken"):
            result = context.injector.get(StorageMoveResumeRunner).run_once()

        with then("the move stays interrupted, with the attempt counted"):
            assert_that((result.resumed, result.finished), equal_to((1, 0)))
            agent = _stored_agent(context)
            assert_that(agent.storage_move_step, equal_to(StorageMoveStep.CAPTURING))
            assert_that(agent.storage_move_heartbeat_at, none())
            assert_that(agent.storage_move_auto_resumes, equal_to(2))


@pytest.mark.parametrize(
    ("beat_minutes_ago", "auto_resumes"),
    [(5, 0), (None, STORAGE_MOVE_MAX_AUTOMATIC_RESUMES)],
    ids=["quiet-for-a-few-minutes", "out-of-tries"],
)
def test_the_sweep_cannot_take_a_move_it_found_once_it_no_longer_qualifies(beat_minutes_ago, auto_resumes):
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        _left_behind(context, beat_minutes_ago=beat_minutes_ago, auto_resumes=auto_resumes)

        with when("a sweep run that listed the move earlier claims it"):
            taken = context.injector.get(AgentRepository).resume_storage_move(_stored_agent(context).id, automatic=True)

        with then("the claim fails and the count is unchanged"):
            assert_that(taken, equal_to(False))
            assert_that(_stored_agent(context).storage_move_auto_resumes, equal_to(auto_resumes))


def test_each_sweep_run_takes_one_move_and_leaves_the_rest_to_the_next():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        small = _small(context)
        _left_behind(context, beat_minutes_ago=None, target=small)
        first = context.agent.id
        there_is_an_agent(name="Second Agent", status=AgentStatus.RUNNING)(context)
        _left_behind(context, beat_minutes_ago=None, target=small)
        ran: list = []
        context.injector.get(StorageMoveService).run = lambda agent_id, *_: ran.append(agent_id)
        runner = context.injector.get(StorageMoveResumeRunner)

        with when("the sweep runs, and runs again"):
            first_run = runner.run_once()
            after_first_run = list(ran)
            runner.run_once()

        with then("each run takes one move, so a slow one never holds back the other past its run"):
            assert_that(first_run.resumed, equal_to(1))
            assert_that(after_first_run, has_length(1))
            assert_that(sorted(ran), equal_to(sorted([first, context.agent.id])))
