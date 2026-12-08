"""Integration tests for moving an Agent's data to a volume of another size (AF-500).

- An Agent reads the state of a move: none, in progress, interrupted, or how the last one ended.
- The backup a move takes is an automatic one: retention may prune it past the limit, but never
  while a move runs, since it is that move's way back.
- One move runs per Agent, never beside a managed update. An interrupted move is resumed, not
  replaced, since its files may exist only in its backup.
"""

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from hamcrest import assert_that, contains_inanyorder, equal_to, has_entries, has_key, is_not, none

from api.core.config import Config
from api.domains.agent_storage_sizes.models import GIB, AgentStorageSize
from api.domains.agents.models import (
    MANAGED_UPDATE_STALE_SECONDS,
    STORAGE_MOVE_STALE_SECONDS,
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
from api.domains.agents.restore_point_job import ENV_BACKUP
from api.domains.events import ActorIdentity, ActorIdentityType
from api.domains.restore_points.repository import RestorePointRepository
from api.domains.restore_points.service import RestorePointService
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

_AGENTS = "/api/v1/organizations/{organization_id}/agents"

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
    there_is_an_organization_with_user_and_access_token(email="storage-moves@example.com"),
    use_org_for_auth(),
]


def _delegate(context) -> PostgresRepositoryDelegate:
    return context.injector.get(PostgresRepositoryDelegate)


def _stored_agent(context) -> Agent:
    agent = _delegate(context).find_by_id(Agent, context.agent.id)
    assert agent is not None
    return agent


def _small(context) -> AgentStorageSize:
    size = AgentStorageSize(name="Small", storage_bytes=5 * GIB, sort_order=5)
    _delegate(context).save(size)
    return size


def _moving(context, step: StorageMoveStep, *, beat_seconds_ago: int = 0, target: AgentStorageSize | None = None):
    agent = _stored_agent(context)
    agent.storage_move_step = step
    agent.storage_move_heartbeat_at = datetime.now(UTC) - timedelta(seconds=beat_seconds_ago)
    agent.storage_move_target_size_id = target.id if target is not None else None
    _delegate(context).save(agent)


def _read(context) -> dict:
    response = context.client.get(
        f"{_AGENTS.format(organization_id=context.organization.id)}/{context.agent.id}",
        headers={"Authorization": f"Bearer {context.access_token}"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _seed(context, origin: RestorePointOrigin, *, age_minutes: int) -> AgentRestorePoint:
    return context.injector.get(RestorePointRepository).save(
        AgentRestorePoint(
            agent_id=context.agent.id,
            status=RestorePointStatus.READY,
            origin=origin,
            agent_type=context.agent.agent_type,
            pvc_name=f"restore-point-{uuid.uuid4()}",
            config_manifest={},
            created_at=datetime.now(UTC) - timedelta(minutes=age_minutes),
        )
    )


def _remaining_ids(context) -> list[uuid.UUID]:
    return [
        row.id
        for row in context.injector.get(RestorePointRepository).find_for_agent_by_origin(
            context.agent.id, tuple(RestorePointOrigin), (RestorePointStatus.READY,)
        )
    ]


# --- reading a move -------------------------------------------------------------------


def test_an_agent_that_never_moved_reads_no_move():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        assert_that(_read(context)["storage_move"], none())


def test_a_move_in_progress_reads_its_step_and_the_size_it_moves_to():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        small = _small(context)
        _moving(context, StorageMoveStep.CAPTURING, target=small)

        with when("I read the Agent while its data is being copied"):
            move = _read(context)["storage_move"]

        with then("it reads as moving, toward Small"):
            assert_that(
                move,
                has_entries(
                    in_progress=True,
                    interrupted=False,
                    step=StorageMoveStep.CAPTURING.value,
                    outcome=None,
                    target_storage_size=has_entries(name="Small", storage_bytes=5 * GIB),
                ),
            )


def test_a_move_toward_the_default_names_the_default():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        _moving(context, StorageMoveStep.CAPTURING, target=None)

        move = _read(context)["storage_move"]

        assert_that(move["target_storage_size"], has_entries(name="Standard", is_default=True))


def test_a_move_whose_process_died_reads_as_interrupted():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        _moving(context, StorageMoveStep.REPLACING, beat_seconds_ago=STORAGE_MOVE_STALE_SECONDS + 5)

        with when("I read the Agent after the move stopped beating"):
            move = _read(context)["storage_move"]

        with then("it is no longer in progress but did not finish either"):
            assert_that(move, has_entries(in_progress=False, interrupted=True, step=StorageMoveStep.REPLACING.value))


def test_a_finished_move_reads_how_it_ended():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        agent = _stored_agent(context)
        backup_id = uuid.uuid4()
        agent.storage_move_outcome = StorageMoveOutcome.TOO_LARGE
        agent.storage_move_restore_point_id = backup_id
        agent.storage_move_failure_reason = "Its files take 6 GiB, more than Small holds."
        _delegate(context).save(agent)

        move = _read(context)["storage_move"]

        assert_that(
            move,
            has_entries(
                in_progress=False,
                interrupted=False,
                step=None,
                outcome=StorageMoveOutcome.TOO_LARGE.value,
                restore_point_id=str(backup_id),
                failure_reason="Its files take 6 GiB, more than Small holds.",
            ),
        )


# --- the move's backup and retention --------------------------------------------------


def test_a_moves_backup_is_an_automatic_backup_that_retention_may_prune():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        first = _seed(context, RestorePointOrigin.MANUAL, age_minutes=900)
        second = _seed(context, RestorePointOrigin.MANUAL, age_minutes=800)
        _seed(context, RestorePointOrigin.PRE_STORAGE_MOVE, age_minutes=700)
        newest = _seed(context, RestorePointOrigin.PRE_STORAGE_MOVE, age_minutes=10)

        with when("retention runs with two backups past the limit of 2"):
            context.injector.get(RestorePointService).enforce_retention(context.agent.id)

        with then("the older move backup goes, as any automatic backup would"):
            assert_that(_remaining_ids(context), contains_inanyorder(first.id, second.id, newest.id))


@pytest.mark.parametrize("beat_seconds_ago", [0, STORAGE_MOVE_STALE_SECONDS + 5], ids=["running", "interrupted"])
def test_retention_removes_nothing_while_a_move_is_unfinished(beat_seconds_ago):
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        seeded = [
            _seed(context, RestorePointOrigin.MANUAL, age_minutes=900).id,
            _seed(context, RestorePointOrigin.MANUAL, age_minutes=800).id,
            _seed(context, RestorePointOrigin.PRE_STORAGE_MOVE, age_minutes=700).id,
            _seed(context, RestorePointOrigin.PRE_STORAGE_MOVE, age_minutes=10).id,
        ]
        # Interrupted past the volume's replacement, the Agent's files may exist only in a backup.
        _moving(context, StorageMoveStep.RESTORING, beat_seconds_ago=beat_seconds_ago)

        with when("retention runs before the Agent's data is back"):
            removed = context.injector.get(RestorePointService).enforce_retention(context.agent.id)

        with then("every backup stays, since the move may still need one"):
            assert_that(removed, equal_to(0))
            assert_that(_remaining_ids(context), contains_inanyorder(*seeded))


# --- claiming, beating and finishing a move -------------------------------------------


def _repository(context) -> AgentRepository:
    return context.injector.get(AgentRepository)


def _claim(context, target: AgentStorageSize | None = None, *, by_platform=False, restart=False) -> bool:
    return _repository(context).claim_storage_move(
        context.agent.id,
        target_size_id=target.id if target is not None else None,
        by_platform=by_platform,
        restart=restart,
    )


def test_a_claim_starts_a_move_at_its_first_step_and_clears_the_last_outcome():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        small = _small(context)
        agent = _stored_agent(context)
        agent.storage_move_outcome = StorageMoveOutcome.TOO_LARGE
        agent.storage_move_restore_point_id = uuid.uuid4()
        agent.storage_move_failure_reason = "too large"
        _delegate(context).save(agent)

        with when("a move to Small is claimed for a running Agent, by the platform"):
            claimed = _claim(context, small, by_platform=True, restart=True)

        with then("it is running at its first step, and the last move's outcome is gone"):
            assert_that(claimed, equal_to(True))
            stored = _stored_agent(context)
            assert_that(storage_move_in_flight(stored), equal_to(True))
            assert_that(stored.storage_move_step, equal_to(StorageMoveStep.CAPTURING))
            assert_that(stored.storage_move_target_size_id, equal_to(small.id))
            assert_that(stored.storage_move_by_platform, equal_to(True))
            assert_that(stored.storage_move_restart, equal_to(True))
            assert_that(stored.storage_move_outcome, none())
            assert_that(stored.storage_move_restore_point_id, none())
            assert_that(stored.storage_move_failure_reason, none())


def test_only_one_of_many_racing_claims_wins():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        start = threading.Barrier(8)

        def claim(_):
            start.wait()
            return _claim(context)

        with when("eight requests claim a move for the same Agent at once"):
            with ThreadPoolExecutor(max_workers=8) as pool:
                results = list(pool.map(claim, range(8)))

        with then("exactly one wins"):
            assert_that(results.count(True), equal_to(1))


def test_an_interrupted_move_cannot_be_replaced_by_a_new_one():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        _moving(context, StorageMoveStep.REPLACING, beat_seconds_ago=STORAGE_MOVE_STALE_SECONDS + 5)

        with when("a new move is claimed over the interrupted one"):
            claimed = _claim(context)

        with then("it is refused, and the interrupted move keeps its step"):
            assert_that(claimed, equal_to(False))
            assert_that(_stored_agent(context).storage_move_step, equal_to(StorageMoveStep.REPLACING))


def test_a_move_is_refused_while_a_managed_update_runs_but_not_after_one_died():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        agent = _stored_agent(context)
        agent.managed_update_heartbeat_at = datetime.now(UTC)
        _delegate(context).save(agent)

        with then("a move cannot start beside a running update"):
            assert_that(_claim(context), equal_to(False))

        with when("the update's process died long ago"):
            agent = _stored_agent(context)
            agent.managed_update_heartbeat_at = datetime.now(UTC) - timedelta(seconds=MANAGED_UPDATE_STALE_SECONDS + 5)
            _delegate(context).save(agent)

        with then("a move can start"):
            assert_that(_claim(context), equal_to(True))


@pytest.mark.parametrize("beat_seconds_ago", [0, STORAGE_MOVE_STALE_SECONDS + 5], ids=["running", "interrupted"])
def test_a_managed_update_is_refused_while_a_move_is_unfinished(beat_seconds_ago):
    with given([*_GIVEN, there_is_an_agent()]) as context:
        _moving(context, StorageMoveStep.RESTORING, beat_seconds_ago=beat_seconds_ago)

        with then("an update cannot start until the move has its files back"):
            assert_that(_repository(context).claim_managed_update(context.agent.id), equal_to(False))


def test_only_an_interrupted_move_can_be_resumed_and_it_keeps_where_it_was():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        small = _small(context)

        with then("there is nothing to resume without a move"):
            assert_that(_repository(context).resume_storage_move(context.agent.id), equal_to(False))

        with when("a move is running"):
            _moving(context, StorageMoveStep.REPLACING, target=small)

        with then("it cannot be taken over"):
            assert_that(_repository(context).resume_storage_move(context.agent.id), equal_to(False))

        with when("its process died"):
            _moving(context, StorageMoveStep.REPLACING, beat_seconds_ago=STORAGE_MOVE_STALE_SECONDS + 5, target=small)

        with then("it is resumed once, at the step it reached and for the same size"):
            assert_that(_repository(context).resume_storage_move(context.agent.id), equal_to(True))
            assert_that(_repository(context).resume_storage_move(context.agent.id), equal_to(False))
            stored = _stored_agent(context)
            assert_that(storage_move_in_flight(stored), equal_to(True))
            assert_that(stored.storage_move_step, equal_to(StorageMoveStep.REPLACING))
            assert_that(stored.storage_move_target_size_id, equal_to(small.id))


def test_a_beat_keeps_a_move_running_but_never_starts_one():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        _repository(context).beat_storage_move(context.agent.id)
        assert_that(_stored_agent(context).storage_move_heartbeat_at, none())

        _moving(context, StorageMoveStep.CAPTURING, beat_seconds_ago=STORAGE_MOVE_STALE_SECONDS - 5)
        _repository(context).beat_storage_move(context.agent.id)

        beat = _stored_agent(context).storage_move_heartbeat_at
        assert beat is not None
        assert_that(beat > datetime.now(UTC) - timedelta(seconds=5), equal_to(True))


def test_recording_a_step_keeps_the_backup_and_beats():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        backup_id = uuid.uuid4()
        _moving(context, StorageMoveStep.CAPTURING, beat_seconds_ago=STORAGE_MOVE_STALE_SECONDS - 5)

        _repository(context).record_storage_move_step(
            context.agent.id, StorageMoveStep.REPLACING, restore_point_id=backup_id
        )
        _repository(context).record_storage_move_step(context.agent.id, StorageMoveStep.RESTORING)

        stored = _stored_agent(context)
        assert_that(stored.storage_move_step, equal_to(StorageMoveStep.RESTORING))
        assert_that(stored.storage_move_restore_point_id, equal_to(backup_id))
        beat = stored.storage_move_heartbeat_at
        assert beat is not None
        assert_that(beat > datetime.now(UTC) - timedelta(seconds=5), equal_to(True))


def test_recording_a_step_without_a_move_starts_nothing():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        _repository(context).record_storage_move_step(context.agent.id, StorageMoveStep.RESTORING)

        assert_that(_stored_agent(context).storage_move_step, none())


def test_finishing_a_move_records_how_it_ended_and_frees_its_size():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        small = _small(context)
        backup_id = uuid.uuid4()
        _claim(context, small, by_platform=True, restart=True)
        _repository(context).record_storage_move_step(
            context.agent.id, StorageMoveStep.RESTORING, restore_point_id=backup_id
        )

        with when("the move ends having put the old volume back"):
            _repository(context).finish_storage_move(
                context.agent.id, StorageMoveOutcome.MOVE_FAILED, failure_reason="x" * 600
            )

        with then("it is over, says how it ended and which backup it took, and no longer holds Small"):
            stored = _stored_agent(context)
            assert_that(stored.storage_move_step, none())
            assert_that(stored.storage_move_heartbeat_at, none())
            assert_that(stored.storage_move_target_size_id, none())
            assert_that(stored.storage_move_by_platform, equal_to(False))
            assert_that(stored.storage_move_restart, equal_to(False))
            assert_that(stored.storage_move_outcome, equal_to(StorageMoveOutcome.MOVE_FAILED))
            assert_that(stored.storage_move_restore_point_id, equal_to(backup_id))
            assert_that(stored.storage_move_failure_reason, equal_to("x" * 500))


def test_releasing_a_move_that_did_not_finish_leaves_it_interrupted():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        _claim(context)
        _repository(context).record_storage_move_step(context.agent.id, StorageMoveStep.REPLACING)

        with when("the task running the move stops without finishing it"):
            _repository(context).release_storage_move(context.agent.id)

        with then("the move reads as interrupted at once, at the step it reached"):
            stored = _stored_agent(context)
            assert_that(storage_move_in_flight(stored), equal_to(False))
            assert_that(storage_move_unfinished(stored), equal_to(True))
            assert_that(stored.storage_move_step, equal_to(StorageMoveStep.REPLACING))


# --- the restore point operations a move runs -----------------------------------------


_ACTOR_DISPLAY = "Owner"


def _actor(context) -> ActorIdentity:
    return ActorIdentity(type=ActorIdentityType.USER, id=context.user.id, organization_id=context.organization.id)


def _job_claims(job) -> set[str]:
    return {v.persistent_volume_claim.claim_name for v in job.spec.template.spec.volumes if v.persistent_volume_claim}


def _job_env(job) -> dict[str, str]:
    return {env.name: env.value for env in job.spec.template.spec.containers[0].env}


def test_a_moves_capture_is_a_backup_before_storage_change_of_the_agents_volume():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        k8s = context.injector.get(KubernetesClient)
        k8s.has_pods_for_deployment.return_value = False

        with when("a move captures the stopped Agent's volume under the id it recorded"):
            named = uuid.uuid4()
            backup = context.injector.get(RestorePointService).capture_for_storage_move(
                context.agent.id, _actor(context), _ACTOR_DISPLAY, restore_point_id=named
            )

        with then("a backup before storage change is being written from the Agent's volume"):
            assert_that(backup.id, equal_to(named))
            assert_that(backup.origin, equal_to(RestorePointOrigin.PRE_STORAGE_MOVE))
            assert_that(backup.label, equal_to("Automatic backup before storage change"))
            assert_that(backup.status, equal_to(RestorePointStatus.PENDING))
            job = k8s.create_job.call_args.args[1]
            assert_that(_job_claims(job), equal_to({f"agent-{context.agent.id}", backup.pvc_name}))


def test_a_moves_capture_is_refused_while_the_agent_runs():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        context.injector.get(KubernetesClient).has_pods_for_deployment.return_value = False

        with pytest.raises(HTTPException) as refused:
            context.injector.get(RestorePointService).capture_for_storage_move(
                context.agent.id, _actor(context), _ACTOR_DISPLAY, restore_point_id=uuid.uuid4()
            )

        assert_that(refused.value.status_code, equal_to(409))


def test_a_moves_restore_extracts_the_backup_onto_the_agents_volume_without_a_safety_copy():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        backup = _seed(context, RestorePointOrigin.PRE_STORAGE_MOVE, age_minutes=1)
        k8s = context.injector.get(KubernetesClient)
        k8s.has_pods_for_deployment.return_value = False

        with when("a move restores its backup onto the new volume"):
            context.injector.get(RestorePointService).restore_for_storage_move(
                context.agent.id, backup.id, _actor(context), _ACTOR_DISPLAY
            )

        with then("one Job reads the backup into the Agent's volume, and copies nothing aside first"):
            job = k8s.create_job.call_args.args[1]
            assert_that(_job_claims(job), equal_to({f"agent-{context.agent.id}", backup.pvc_name}))
            assert_that(_job_env(job), is_not(has_key(ENV_BACKUP)))
            row = context.injector.get(RestorePointRepository).get_by_id(backup.id)
            assert row is not None
            assert_that(row.status, equal_to(RestorePointStatus.RESTORING))
            assert_that(row.reapply_configuration, equal_to(False))


def test_a_moves_restore_is_refused_from_a_backup_that_is_not_ready():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        backup = _seed(context, RestorePointOrigin.PRE_STORAGE_MOVE, age_minutes=1)
        backup.status = RestorePointStatus.FAILED
        context.injector.get(RestorePointRepository).save(backup)
        context.injector.get(KubernetesClient).has_pods_for_deployment.return_value = False

        with pytest.raises(HTTPException) as refused:
            context.injector.get(RestorePointService).restore_for_storage_move(
                context.agent.id, backup.id, _actor(context), _ACTOR_DISPLAY
            )

        assert_that(refused.value.status_code, equal_to(409))


def test_discarding_a_moves_backup_removes_its_volume_and_row():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        backup = _seed(context, RestorePointOrigin.PRE_STORAGE_MOVE, age_minutes=1)
        k8s = context.injector.get(KubernetesClient)
        k8s.list_jobs.return_value = []

        with when("the move no longer needs its backup"):
            context.injector.get(RestorePointService).discard_storage_move_backup(context.agent.id, backup.id)

        with then("its volume and its row are gone"):
            k8s.delete_pvc.assert_any_call(backup.pvc_name, context.injector.get(Config).k8s_namespace)
            assert_that(context.injector.get(RestorePointRepository).get_by_id(backup.id), none())
