"""Integration tests for asking for a storage move, and for what it holds off (AF-500).

- A size smaller than the Agent's volume needs its data moved, with downtime, so it is only
  done when asked for (`move_data`). Without it, the answer says so, with what the volume asks
  for and what its files last took.
- Asked for, the move is claimed and scheduled, and the answer is 202. The Organization and a
  Platform Administrator ask the same way.
- An interrupted move is finished by asking for it again.
- While a move is unfinished, nothing else may use the Agent or its volume.

The move itself is replaced by a recorder here; test_agent_storage_move_runs.py covers it.
"""

import uuid
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid7

import pytest
from fastapi import status
from hamcrest import assert_that, equal_to, has_entries, has_length, none, not_none

from api.domains.agent_storage_sizes.models import GIB, AgentStorageSize, OrganizationAgentStorageSize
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
from api.domains.agents.storage_capacity import move_limit_bytes
from api.domains.agents.storage_move import StorageMoveService
from api.domains.restore_points.repository import RestorePointRepository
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
from api.tests.steps.user import there_is_a_user, there_is_an_access_token_for_user

_AGENTS = "/api/v1/organizations/{organization_id}/agents"
_PLATFORM_AGENTS = "/api/v1/platform/agents"

_GIVEN = [
    set_env_variable(
        {
            "AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY,
            "LITELLM_BASE_URL": "http://litellm:4000",
            "LITELLM_SECRET_NAME": "litellm",
            "AGENT_DEFAULT_MODEL": "litellm/openrouter/gpt-5-mini",
            "AGENT_LITELLM_BASE_URL": "http://litellm:4000",
            "API_IMAGE": "registry.example.com/agentbarn-api:test",
        }
    ),
    prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
    prepare_api_server(),
    create_test_client(),
    database_repo_is_ready(),
    database_is_clean(),
    there_is_an_organization_with_user_and_access_token(email="storage-move-api@example.com"),
    use_org_for_auth(),
]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _delegate(context) -> PostgresRepositoryDelegate:
    return context.injector.get(PostgresRepositoryDelegate)


def _stored_agent(context) -> Agent:
    agent = _delegate(context).find_by_id(Agent, context.agent.id)
    assert agent is not None
    return agent


def _agent_url(context) -> str:
    return f"{_AGENTS.format(organization_id=context.organization.id)}/{context.agent.id}"


def _size(context, name: str, gibibytes: int) -> AgentStorageSize:
    size = AgentStorageSize(name=name, storage_bytes=gibibytes * GIB, sort_order=gibibytes)
    _delegate(context).save(size)
    _delegate(context).save(
        OrganizationAgentStorageSize(organization_id=context.organization.id, agent_storage_size_id=size.id)
    )
    return size


def _on_volume(context, gibibytes: int) -> None:
    agent = _stored_agent(context)
    agent.provisioned_storage_bytes = gibibytes * GIB
    _delegate(context).save(agent)


def _measured(context, content_bytes: int, *, age_minutes: int = 0) -> None:
    context.injector.get(RestorePointRepository).save(
        AgentRestorePoint(
            agent_id=context.agent.id,
            status=RestorePointStatus.READY,
            origin=RestorePointOrigin.SCHEDULED,
            agent_type=context.agent.agent_type,
            pvc_name=f"restore-point-{uuid.uuid4()}",
            config_manifest={},
            content_bytes=content_bytes,
            created_at=datetime.now(UTC) - timedelta(minutes=age_minutes),
            captured_at=datetime.now(UTC) - timedelta(minutes=age_minutes),
        )
    )


def _platform_admin(context) -> str:
    saved = {
        name: getattr(context, name, None) for name in ("user", "organization", "organization_user", "access_token")
    }
    context.organization = None
    admin_id = uuid7()
    there_is_a_user(id=admin_id, email=f"platform-{admin_id}@example.com", is_platform_admin=True)(context)
    there_is_an_access_token_for_user(admin_id)(context)
    token = context.access_token
    for name, value in saved.items():
        setattr(context, name, value)
    return token


class _Runs:
    """Stands in for the move's background task, recording what was scheduled."""

    def __init__(self, context) -> None:
        self.agent_ids: list[UUID] = []
        service = context.injector.get(StorageMoveService)
        service.run = lambda agent_id, actor, actor_display: self.agent_ids.append(agent_id)


def _set_size(context, size: AgentStorageSize | None, *, move_data: bool | None = None, token: str | None = None):
    body: dict = {"agent_storage_size_id": str(size.id) if size is not None else None}
    if move_data is not None:
        body["move_data"] = move_data
    return context.client.put(
        f"{_agent_url(context)}/agent-storage-size", json=body, headers=_auth(token or context.access_token)
    )


def _set_platform_size(context, token: str, size: AgentStorageSize, *, move_data: bool | None = None):
    body: dict = {"agent_storage_size_id": str(size.id)}
    if move_data is not None:
        body["move_data"] = move_data
    return context.client.put(
        f"{_PLATFORM_AGENTS}/{context.agent.id}/agent-storage-size", json=body, headers=_auth(token)
    )


def _moving(context, step: StorageMoveStep, *, beat_seconds_ago: int = 0) -> None:
    agent = _stored_agent(context)
    agent.storage_move_step = step
    agent.storage_move_heartbeat_at = datetime.now(UTC) - timedelta(seconds=beat_seconds_ago)
    _delegate(context).save(agent)


# --- asking for a smaller size -------------------------------------------------------------


def test_a_smaller_size_says_the_data_must_move_and_what_the_files_last_took():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        small = _size(context, "Small", 5)
        _on_volume(context, 20)
        _measured(context, 3 * GIB, age_minutes=600)
        _measured(context, 2 * GIB)
        runs = _Runs(context)

        with when("the Owner picks Small without asking for the data to move"):
            response = _set_size(context, small)

        with then("nothing happens, and the answer says a move is needed and what the files take"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
            assert_that(
                response.json()["detail"],
                has_entries(
                    code="STORAGE_MOVE_REQUIRED",
                    provisioned_storage_bytes=20 * GIB,
                    content_bytes=2 * GIB,
                    content_measured_at=not_none(),
                    fit_limit_bytes=move_limit_bytes(5 * GIB),
                ),
            )
            assert_that(_stored_agent(context).agent_storage_size_id, none())
            assert_that(_stored_agent(context).storage_move_step, none())
            assert_that(runs.agent_ids, has_length(0))


def test_without_a_measurement_the_files_are_unknown():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        small = _size(context, "Small", 5)
        _on_volume(context, 20)

        response = _set_size(context, small, move_data=False)

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
        assert_that(
            response.json()["detail"],
            has_entries(code="STORAGE_MOVE_REQUIRED", content_bytes=None, content_measured_at=None),
        )


@pytest.mark.parametrize(
    ("agent_status", "restart"), [(AgentStatus.RUNNING, True), (AgentStatus.STOPPED, False)], ids=["running", "stopped"]
)
def test_asking_for_the_data_to_move_starts_a_move(agent_status, restart):
    with given([*_GIVEN, there_is_an_agent(status=agent_status)]) as context:
        small = _size(context, "Small", 5)
        _on_volume(context, 20)
        runs = _Runs(context)

        with when("the Owner picks Small and confirms the data moves"):
            response = _set_size(context, small, move_data=True)

        with then("the move is accepted and scheduled, toward Small, and the size changes only once it is done"):
            assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))
            assert_that(
                response.json()["storage_move"],
                has_entries(in_progress=True, step="CAPTURING", target_storage_size=has_entries(name="Small")),
            )
            assert_that(runs.agent_ids, equal_to([context.agent.id]))
            agent = _stored_agent(context)
            assert_that(agent.storage_move_target_size_id, equal_to(small.id))
            assert_that(agent.storage_move_restart, equal_to(restart))
            assert_that(agent.storage_move_by_platform, equal_to(False))
            assert_that(agent.agent_storage_size_id, none())


def test_a_size_the_volume_already_holds_changes_at_once_whatever_was_asked():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        large = _size(context, "Large", 50)
        _on_volume(context, 20)
        runs = _Runs(context)

        response = _set_size(context, large, move_data=True)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        assert_that(_stored_agent(context).agent_storage_size_id, equal_to(large.id))
        assert_that(_stored_agent(context).storage_move_step, none())
        assert_that(runs.agent_ids, has_length(0))


def test_the_size_cannot_change_again_while_its_data_moves():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        large = _size(context, "Large", 50)
        _on_volume(context, 20)
        _moving(context, StorageMoveStep.RESTORING)

        response = _set_size(context, large)

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
        assert_that(_stored_agent(context).agent_storage_size_id, none())


# --- the platform override --------------------------------------------------------------


def test_a_platform_administrator_moves_an_agent_the_same_way():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        small = _size(context, "Small", 5)
        _on_volume(context, 20)
        admin = _platform_admin(context)
        runs = _Runs(context)

        with then("a smaller size without confirming says the data must move"):
            refused = _set_platform_size(context, admin, small)
            assert_that(refused.status_code, equal_to(status.HTTP_409_CONFLICT))
            assert_that(refused.json()["detail"], has_entries(code="STORAGE_MOVE_REQUIRED"))

        with when("the Platform Administrator confirms"):
            accepted = _set_platform_size(context, admin, small, move_data=True)

        with then("the move is the platform's, and is scheduled"):
            assert_that(accepted.status_code, equal_to(status.HTTP_202_ACCEPTED))
            assert_that(
                accepted.json()["storage_move"],
                has_entries(in_progress=True, interrupted=False, target_storage_size=has_entries(name="Small")),
            )
            assert_that(runs.agent_ids, equal_to([context.agent.id]))
            agent = _stored_agent(context)
            assert_that(agent.storage_move_by_platform, equal_to(True))
            assert_that(agent.storage_move_target_size_id, equal_to(small.id))


# --- finishing an interrupted move --------------------------------------------------------


def test_an_interrupted_move_is_finished_by_asking_again():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        _moving(context, StorageMoveStep.RESTORING, beat_seconds_ago=STORAGE_MOVE_STALE_SECONDS + 5)
        runs = _Runs(context)

        response = context.client.post(
            f"{_agent_url(context)}/storage-move/finish", headers=_auth(context.access_token)
        )

        assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))
        assert_that(response.json()["storage_move"], has_entries(in_progress=True, step="RESTORING"))
        assert_that(runs.agent_ids, equal_to([context.agent.id]))


@pytest.mark.parametrize("step", [None, StorageMoveStep.RESTORING], ids=["no-move", "running"])
def test_only_an_interrupted_move_can_be_finished(step):
    with given([*_GIVEN, there_is_an_agent()]) as context:
        if step is not None:
            _moving(context, step)
        runs = _Runs(context)

        response = context.client.post(
            f"{_agent_url(context)}/storage-move/finish", headers=_auth(context.access_token)
        )

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
        assert_that(runs.agent_ids, has_length(0))


def test_a_platform_administrator_can_finish_an_interrupted_move():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        _moving(context, StorageMoveStep.REPLACING, beat_seconds_ago=STORAGE_MOVE_STALE_SECONDS + 5)
        admin = _platform_admin(context)
        runs = _Runs(context)

        response = context.client.post(
            f"{_PLATFORM_AGENTS}/{context.agent.id}/storage-move/finish", headers=_auth(admin)
        )

        assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))
        assert_that(response.json()["storage_move"], has_entries(in_progress=True, step="REPLACING"))
        assert_that(runs.agent_ids, equal_to([context.agent.id]))


def test_the_platform_agents_list_shows_an_interrupted_move_and_how_the_last_one_ended():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        admin = _platform_admin(context)

        with when("the Agent's move was interrupted"):
            _moving(context, StorageMoveStep.RESTORING, beat_seconds_ago=STORAGE_MOVE_STALE_SECONDS + 5)
            listed = context.client.get(_PLATFORM_AGENTS, headers=_auth(admin)).json()["items"]

        with then("the list says it has to be finished"):
            assert_that(listed[0]["storage_move"], has_entries(in_progress=False, interrupted=True, step="RESTORING"))

        with when("the move ended"):
            agent = _stored_agent(context)
            agent.storage_move_step = None
            agent.storage_move_heartbeat_at = None
            agent.storage_move_outcome = StorageMoveOutcome.TOO_LARGE
            agent.storage_move_failure_reason = "Too big."
            _delegate(context).save(agent)
            listed = context.client.get(_PLATFORM_AGENTS, headers=_auth(admin)).json()["items"]

        with then("the list says how"):
            assert_that(
                listed[0]["storage_move"],
                has_entries(in_progress=False, interrupted=False, outcome="TOO_LARGE", failure_reason="Too big."),
            )


def test_the_platform_agents_list_has_no_move_for_an_agent_never_moved():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        admin = _platform_admin(context)

        listed = context.client.get(_PLATFORM_AGENTS, headers=_auth(admin)).json()["items"]

        assert_that(listed[0]["storage_move"], none())


# --- what an unfinished move holds off ----------------------------------------------------


def _start(context):
    return context.client.post(f"{_agent_url(context)}/start", headers=_auth(context.access_token))


def _stop(context):
    return context.client.post(f"{_agent_url(context)}/stop", headers=_auth(context.access_token))


def _delete(context):
    return context.client.delete(_agent_url(context), headers=_auth(context.access_token))


def _capture(context):
    return context.client.post(
        f"{_agent_url(context)}/restore-points", json={"label": "mine"}, headers=_auth(context.access_token)
    )


def _restore(context):
    point = context.injector.get(RestorePointRepository).find_for_agent_by_origin(
        context.agent.id, (RestorePointOrigin.SCHEDULED,), (RestorePointStatus.READY,)
    )[0]
    return context.client.post(
        f"{_agent_url(context)}/restore-points/{point.id}/restore", json={}, headers=_auth(context.access_token)
    )


def _delete_restore_point(context):
    point = context.injector.get(RestorePointRepository).find_for_agent_by_origin(
        context.agent.id, (RestorePointOrigin.SCHEDULED,), (RestorePointStatus.READY,)
    )[0]
    return context.client.delete(
        f"{_agent_url(context)}/restore-points/{point.id}", headers=_auth(context.access_token)
    )


def _managed_update(context):
    return context.client.post(f"{_agent_url(context)}/managed-update", headers=_auth(context.access_token))


def _platform_restart(context):
    return context.client.post(
        f"{_PLATFORM_AGENTS}/{context.agent.id}/restart", headers=_auth(_platform_admin(context))
    )


def _apply_isolation(context):
    return context.client.put(
        f"{_agent_url(context)}/integrations/github/isolation",
        json={"isolated": True, "restart": True},
        headers=_auth(context.access_token),
    )


def _apply_custom_api(context):
    return context.client.post(
        f"{_agent_url(context)}/custom-api-connections/apply",
        json={"restart": True},
        headers=_auth(context.access_token),
    )


def _set_mcp_servers(context):
    return context.client.put(
        f"{_agent_url(context)}/mcp-servers",
        json={"attached_server_ids": [], "restart": True},
        headers=_auth(context.access_token),
    )


def _update_and_restart(context):
    return context.client.patch(
        _agent_url(context), json={"removed_secret_providers": [], "restart": True}, headers=_auth(context.access_token)
    )


def _hire_bot(context):
    return context.client.post(
        f"{_agent_url(context)}/bots",
        json={"name": "Sales", "template_key": "test-template"},
        headers=_auth(context.access_token),
    )


def _edit_custom_api(context):
    # Refused before the connection is looked up, so any id shows it.
    return context.client.patch(
        f"{_agent_url(context)}/custom-api-connections/{uuid.uuid4()}",
        json={"name": "Inventory"},
        headers=_auth(context.access_token),
    )


def _platform_override(context):
    return context.client.put(
        f"{_PLATFORM_AGENTS}/{context.agent.id}/agent-storage-size",
        json={"agent_storage_size_id": None},
        headers=_auth(_platform_admin(context)),
    )


_HELD_OFF = {
    "start": (_start, AgentStatus.STOPPED),
    "stop": (_stop, AgentStatus.RUNNING),
    "delete": (_delete, AgentStatus.STOPPED),
    "capture": (_capture, AgentStatus.STOPPED),
    "restore": (_restore, AgentStatus.STOPPED),
    "delete-restore-point": (_delete_restore_point, AgentStatus.STOPPED),
    "managed-update": (_managed_update, AgentStatus.RUNNING),
    "platform-restart": (_platform_restart, AgentStatus.STOPPED),
    # Each of these can start the Agent, which during a move would start it on an empty volume.
    "apply-isolation": (_apply_isolation, AgentStatus.STOPPED),
    "apply-custom-api": (_apply_custom_api, AgentStatus.STOPPED),
    "set-mcp-servers": (_set_mcp_servers, AgentStatus.STOPPED),
    "update-and-restart": (_update_and_restart, AgentStatus.RUNNING),
    # A Bot runs in its parent's pod, on the volume being moved.
    "hire-bot": (_hire_bot, AgentStatus.STOPPED),
    "edit-custom-api": (_edit_custom_api, AgentStatus.STOPPED),
    "platform-override": (_platform_override, AgentStatus.STOPPED),
}


@pytest.mark.parametrize("action", list(_HELD_OFF))
@pytest.mark.parametrize(
    ("beat_seconds_ago", "message"),
    [(0, "being moved"), (STORAGE_MOVE_STALE_SECONDS + 5, "interrupted")],
    ids=["running", "interrupted"],
)
def test_nothing_else_touches_an_agent_whose_data_is_moving(action, beat_seconds_ago, message):
    request, agent_status = _HELD_OFF[action]
    with given([*_GIVEN, there_is_an_agent(status=agent_status)]) as context:
        _measured(context, GIB)
        _moving(context, StorageMoveStep.REPLACING, beat_seconds_ago=beat_seconds_ago)

        response = request(context)

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
        detail = response.json()["detail"]
        text = detail["message"] if isinstance(detail, dict) else detail
        assert message in text, text
        assert_that(_stored_agent(context).deleted_at, none())
