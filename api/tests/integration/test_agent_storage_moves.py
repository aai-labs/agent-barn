"""Integration tests for moving an Agent's data to a volume of another size (AF-500).

- An Agent reads the state of a move: none, in progress, interrupted, or how the last one ended.
- The backup a move takes is an automatic one: retention may prune it past the limit, but never
  while a move runs, since it is that move's way back.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from hamcrest import assert_that, contains_inanyorder, equal_to, has_entries, none

from api.domains.agent_storage_sizes.models import GIB, AgentStorageSize
from api.domains.agents.models import (
    STORAGE_MOVE_STALE_SECONDS,
    Agent,
    AgentRestorePoint,
    AgentStatus,
    RestorePointOrigin,
    RestorePointStatus,
    StorageMoveOutcome,
    StorageMoveStep,
)
from api.domains.restore_points.repository import RestorePointRepository
from api.domains.restore_points.service import RestorePointService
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
