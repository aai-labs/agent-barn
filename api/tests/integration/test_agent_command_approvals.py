"""Always-allowed commands: the "always" grants a running Hermes Agent holds in its pod.

Listing needs `agent.read`. Revoking needs `agent.update` and `agent.lifecycle.manage`,
because Hermes drops a removed grant only when it restarts, so a revoke restarts the Agent.
"""

import json

import pytest
from fastapi import status
from hamcrest import assert_that, equal_to, has_item, not_

from api.core.config import Config
from api.domains.agents.models import AgentStatus, AgentType
from api.domains.agents.repository import AgentRepository
from api.domains.events.catalog import AGENT_STARTED, AGENT_STOPPED
from api.domains.events.models import OutboxMessage
from api.domains.rbac.catalog import AGENT_EDITOR_ROLE_ID, AGENT_VIEWER_ROLE_ID, PERMISSION_ID_BY_KEY, PermissionKey
from api.domains.rbac.models import AgentAccessRole, AgentAccessRolePermission
from api.domains.users.organization_users.models import OrganizationRole
from api.infrastructure.crypto import encrypt_token
from api.infrastructure.kubernetes.client import KubernetesClient
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.tests.core.givenpy import given, then, when
from api.tests.steps.agent import there_is_agent_access, there_is_an_agent, there_is_an_agent_in_another_org
from api.tests.steps.agent_memory import agent_memory_api_setup, signed_in_as

_APPROVALS = "/api/v1/organizations/{organization_id}/agents/{agent_id}/command-approvals"
_TRIGGER_KEY = "trigger-key"


def _auth(context) -> dict[str, str]:
    return {"Authorization": f"Bearer {context.access_token}"}


def _list(context, agent_id=None):
    return context.client.get(
        _APPROVALS.replace("{agent_id}", str(agent_id or context.agent.id)), headers=_auth(context)
    )


def _revoke(context, pattern: str, agent_id=None):
    return context.client.post(
        _APPROVALS.replace("{agent_id}", str(agent_id or context.agent.id)) + "/revoke",
        json={"pattern": pattern},
        headers=_auth(context),
    )


def the_agent_is_reachable(status_code: int = 200, patterns: tuple[str, ...] = ("git push *", "rm -rf ./build")):
    """The running Agent's trigger server answers with the grants it holds."""

    def step(context):
        context.agent.communication_key_encrypted = encrypt_token(
            _TRIGGER_KEY, context.injector.get(Config).agent_token_encryption_key
        )
        context.injector.get(AgentRepository).save(context.agent)
        k8s = context.injector.get(KubernetesClient)
        k8s.proxy_to_agent.reset_mock(side_effect=True)
        k8s.proxy_to_agent.return_value = (status_code, json.dumps({"patterns": list(patterns)}).encode(), {})
        context.k8s = k8s

    return step


def _a_running_hermes_agent(**overrides):
    return there_is_an_agent(agent_type=AgentType.HERMES, status=AgentStatus.RUNNING, **overrides)


def _event_names(context) -> list[str]:
    return [message.event_name for message in context.injector.get(PostgresRepositoryDelegate).find_all(OutboxMessage)]


def test_lists_the_commands_a_running_hermes_agent_always_runs():
    with given(agent_memory_api_setup(_a_running_hermes_agent(), the_agent_is_reachable())) as context:
        with when("the owner opens the Agent's always-allowed commands"):
            response = _list(context)

        with then("the grants come from the Agent's own trigger server"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
            assert_that(response.json(), equal_to({"patterns": ["git push *", "rm -rf ./build"]}))
            service, _namespace, port, path, method, _body, headers = context.k8s.proxy_to_agent.call_args.args
            assert_that(
                (service, port, path, method),
                equal_to((f"agent-{context.agent.id}", 8082, "/agent-triggers/v1/command-approvals", "GET")),
            )
            assert_that(headers["Authorization"], equal_to(f"Bearer {_TRIGGER_KEY}"))


def test_revoking_a_command_removes_it_in_the_pod_and_restarts_the_agent():
    with given(agent_memory_api_setup(_a_running_hermes_agent(), the_agent_is_reachable(status_code=204))) as context:
        with when("the owner revokes one command"):
            response = _revoke(context, "git push *")

        with then("the pod drops it and the Agent restarts to forget it"):
            assert_that(response.status_code, equal_to(status.HTTP_204_NO_CONTENT), response.text)
            _service, _namespace, _port, path, method, body, _headers = context.k8s.proxy_to_agent.call_args.args
            assert_that((path, method), equal_to(("/agent-triggers/v1/command-approvals/revoke", "POST")))
            assert_that(json.loads(body), equal_to({"pattern": "git push *"}))
            names = _event_names(context)
            assert_that(names, has_item(AGENT_STOPPED))
            assert_that(names, has_item(AGENT_STARTED))


def test_revoking_a_command_the_agent_does_not_hold_is_not_found():
    with given(agent_memory_api_setup(_a_running_hermes_agent(), the_agent_is_reachable(status_code=404))) as context:
        response = _revoke(context, "never granted")

        assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND), response.text)
        assert_that(_event_names(context), not_(has_item(AGENT_STOPPED)))


@pytest.mark.parametrize(
    "agent_step",
    [
        there_is_an_agent(agent_type=AgentType.OPENCLAW, status=AgentStatus.RUNNING),
        there_is_an_agent(agent_type=AgentType.HERMES, status=AgentStatus.STOPPED),
    ],
    ids=["openclaw", "stopped"],
)
def test_an_agent_without_grants_to_read_is_a_conflict(agent_step):
    with given(agent_memory_api_setup(agent_step, the_agent_is_reachable())) as context:
        listed = _list(context)
        revoked = _revoke(context, "git push *")

        assert_that((listed.status_code, revoked.status_code), equal_to((409, 409)))
        context.k8s.proxy_to_agent.assert_not_called()


def test_a_bot_points_to_its_parent_agent():
    with given(agent_memory_api_setup(_a_running_hermes_agent(name="Parent"), the_agent_is_reachable())) as context:
        parent = context.agent
        _a_running_hermes_agent(name="Bot", parent_agent_id=parent.id, bot_slot=1)(context)

        response = _list(context)

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
        context.k8s.proxy_to_agent.assert_not_called()


@pytest.mark.parametrize(
    "role_id, listed, revoked",
    [(AGENT_VIEWER_ROLE_ID, 200, 403), (AGENT_EDITOR_ROLE_ID, 200, 204)],
    ids=["viewer", "editor"],
)
def test_agent_access_decides_who_may_revoke(role_id, listed, revoked):
    with given(
        agent_memory_api_setup(
            _a_running_hermes_agent(),
            the_agent_is_reachable(status_code=200),
            signed_in_as(OrganizationRole.MEMBER),
            there_is_agent_access(access_role_id=role_id),
        )
    ) as context:
        list_response = _list(context)
        context.k8s.proxy_to_agent.return_value = (204, b"", {})
        revoke_response = _revoke(context, "git push *")

        assert_that((list_response.status_code, revoke_response.status_code), equal_to((listed, revoked)))


def _a_custom_role_that_may_edit_but_not_restart(context):
    delegate = context.injector.get(PostgresRepositoryDelegate)
    role = AgentAccessRole(organization_id=context.organization.id, name="Edits only", is_system=False)
    delegate.save(role)
    for key in (PermissionKey.AGENT_READ, PermissionKey.AGENT_UPDATE):
        delegate.save(AgentAccessRolePermission(role_id=role.id, permission_id=PERMISSION_ID_BY_KEY[key]))
    there_is_agent_access(access_role_id=role.id)(context)


def test_revoking_needs_lifecycle_access_as_well_as_update():
    with given(
        agent_memory_api_setup(
            _a_running_hermes_agent(),
            the_agent_is_reachable(status_code=204),
            signed_in_as(OrganizationRole.MEMBER),
            _a_custom_role_that_may_edit_but_not_restart,
        )
    ) as context:
        response = _revoke(context, "git push *")

        assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN), response.text)
        context.k8s.proxy_to_agent.assert_not_called()


def test_a_revoke_while_another_lifecycle_operation_runs_changes_nothing():
    with given(agent_memory_api_setup(_a_running_hermes_agent(), the_agent_is_reachable(status_code=204))) as context:
        with when("the owner revokes while the Agent is being started, stopped or updated"):
            with context.injector.get(AgentRepository).lifecycle_lock(context.agent.id) as acquired:
                assert acquired
                response = _revoke(context, "git push *")

        with then("the pod keeps the grant, so it is not gone from disk while Hermes still holds it"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT), response.text)
            context.k8s.proxy_to_agent.assert_not_called()
            assert_that(_event_names(context), not_(has_item(AGENT_STOPPED)))


def test_a_member_without_access_cannot_see_the_agent():
    with given(
        agent_memory_api_setup(
            _a_running_hermes_agent(), the_agent_is_reachable(), signed_in_as(OrganizationRole.MEMBER)
        )
    ) as context:
        assert_that(_list(context).status_code, equal_to(status.HTTP_404_NOT_FOUND))
        assert_that(_revoke(context, "git push *").status_code, equal_to(status.HTTP_404_NOT_FOUND))
        context.k8s.proxy_to_agent.assert_not_called()


def test_another_organizations_agent_is_not_found():
    with given(agent_memory_api_setup(there_is_an_agent_in_another_org(), the_agent_is_reachable())) as context:
        assert_that(_list(context).status_code, equal_to(status.HTTP_404_NOT_FOUND))
        context.k8s.proxy_to_agent.assert_not_called()


def test_an_unreachable_agent_is_reported_as_unavailable():
    with given(agent_memory_api_setup(_a_running_hermes_agent(), the_agent_is_reachable())) as context:
        context.k8s.proxy_to_agent.side_effect = RuntimeError("no pod")

        response = _list(context)

        assert_that(response.status_code, equal_to(status.HTTP_503_SERVICE_UNAVAILABLE))
