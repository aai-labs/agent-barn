"""Integration tests for an Agent's listen-in tools.

The contract under test (docs/features/silent-contributors/):

- by default, an unmentioned (listen-in) turn may use every tool the Agent has;
  `listen_in_allowed_tools: null` says so;
- only Organization Owners and Admins (`agent.listen_in.manage`) set a list, never Agent
  Owners or Editors; an Agent the caller cannot see is not found; a Bot is refused (409);
- a list holds tool names only, at most 50, without repeats;
- a change never stops the Agent: it applies at the next start, and
  `pending_listen_in_tools` says so; both runtimes' guards get the list at that start;
- every change leaves one audit Event, and an unchanged save none.
"""

import json
from datetime import UTC, datetime
from uuid import UUID, uuid7

import pytest
import yaml
from fastapi import status
from hamcrest import assert_that, equal_to, has_entries, has_item, has_length, is_not

from api.domains.agents.models import Agent, AgentStatus, AgentType
from api.domains.communications.models import CommunicationConnection
from api.domains.events.catalog import AGENT_LISTEN_IN_TOOLS_CHANGED
from api.domains.events.models import EventScope, OutboxMessage
from api.domains.rbac.catalog import (
    AGENT_EDITOR_ROLE_ID,
    AGENT_OWNER_ROLE_ID,
    AGENT_VIEWER_ROLE_ID,
    PERMISSION_ID_BY_KEY,
    PermissionKey,
)
from api.domains.rbac.models import AgentAccessRole, AgentAccessRolePermission
from api.domains.users.organization_users.models import OrganizationRole
from api.infrastructure.crypto import encrypt_token
from api.infrastructure.kubernetes.client import KubernetesClient
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.tests.core.givenpy import given, then, when
from api.tests.core.modules import create_test_client, prepare_api_server, prepare_injector, set_env_variable
from api.tests.steps.agent import (
    TEST_ENCRYPTION_KEY,
    MockK8sModule,
    MockLiteLLMModule,
    there_is_agent_access,
    there_is_an_agent,
    use_org_for_auth,
)
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.organization import there_is_an_organization_with_user_and_access_token
from api.tests.steps.template import there_is_a_template
from api.tests.steps.user import there_is_a_user, there_is_an_access_token_for_user

_AGENTS = "/api/v1/organizations/{organization_id}/agents"

_GIVEN = [
    set_env_variable(
        {
            "AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY,
            "LITELLM_BASE_URL": "http://litellm:4000",
            "LITELLM_SECRET_NAME": "litellm",
            "AGENT_DEFAULT_MODEL": "litellm/openrouter/gpt-5-mini",
            "AGENT_LITELLM_BASE_URL": "http://litellm:4000",
            "API_EXTERNAL_URL": "https://api.test.com",
            "HERMES_IMAGE": "nousresearch/hermes-agent:v1.0",
            "SKIP_SLACK_TOKEN_VALIDATION": "true",
        }
    ),
    prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
    prepare_api_server(),
    create_test_client(),
    database_repo_is_ready(),
    database_is_clean(),
    there_is_an_organization_with_user_and_access_token(email="listen-in-owner@example.com"),
    use_org_for_auth(),
    there_is_a_template(),
]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _delegate(context) -> PostgresRepositoryDelegate:
    return context.injector.get(PostgresRepositoryDelegate)


def _member(context, role: OrganizationRole, *, email_verified: bool = True, organization_id: UUID | None = None):
    """A Membership and its token, without replacing the test's Owner as the actor."""
    saved = {
        name: getattr(context, name, None) for name in ("user", "organization", "organization_user", "access_token")
    }
    user_id = uuid7()
    there_is_a_user(
        id=user_id,
        email=f"{role.value.lower()}-{user_id}@example.com",
        role=role,
        organization_id=organization_id or context.organization.id,
        email_verified=email_verified,
    )(context)
    membership = context.organization_user
    there_is_an_access_token_for_user(user_id)(context)
    token = context.access_token
    for name, value in saved.items():
        setattr(context, name, value)
    return token, membership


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


def _set_tools(context, token: str, allowed_tools, agent_id: UUID | None = None):
    url = f"{_AGENTS}/{agent_id or context.agent.id}/listen-in-tools"
    return context.client.put(url, json={"allowed_tools": allowed_tools}, headers=_auth(token))


def _events(context) -> list[OutboxMessage]:
    return [
        message
        for message in _delegate(context).find_all(OutboxMessage)
        if message.event_name == AGENT_LISTEN_IN_TOOLS_CHANGED
    ]


def _stored_agent(context, agent_id: UUID | None = None) -> Agent:
    agent = _delegate(context).find_by_id(Agent, agent_id or context.agent.id)
    assert agent is not None
    return agent


def _started_config_map(context) -> dict[str, str]:
    return context.injector.get(KubernetesClient).create_config_map.call_args.args[1].data


def _listens_in_on_slack(context) -> None:
    _delegate(context).save(
        CommunicationConnection(
            organization_id=context.agent.organization_id,
            agent_id=context.agent.id,
            platform_key="slack",
            display_name="Native slack",
            settings={"group_policy": "allowlist", "channel_ids": ["C1"], "listen_in_channel_ids": ["C1"]},
            credentials_encrypted=encrypt_token(
                json.dumps({"bot_token": "xoxb-token", "app_token": "xapp-token"}), TEST_ENCRYPTION_KEY
            ),
        )
    )


def _owner(context):
    return context.access_token


def _admin(context):
    return _member(context, OrganizationRole.ADMIN)[0]


def _with_agent_role(role_id):
    def persona(context):
        token, membership = _member(context, OrganizationRole.MEMBER)
        there_is_agent_access(membership_id=membership.id, access_role_id=role_id)(context)
        return token

    return persona


def _with_custom_role_carrying_the_key(context):
    """A Member whose custom Agent Access Role lists the key, which only the Organization role grants."""
    delegate = _delegate(context)
    role = AgentAccessRole(organization_id=context.organization.id, name="Listen-in", is_system=False)
    delegate.save(role)
    for key in (PermissionKey.AGENT_READ, PermissionKey.AGENT_LISTEN_IN_MANAGE):
        delegate.save(AgentAccessRolePermission(role_id=role.id, permission_id=PERMISSION_ID_BY_KEY[key]))
    return _with_agent_role(role.id)(context)


def _unassigned_member(context):
    return _member(context, OrganizationRole.MEMBER)[0]


def _pending_member(context):
    return _member(context, OrganizationRole.MEMBER, email_verified=False)[0]


# --- the default ------------------------------------------------------------------


def test_an_agent_may_use_every_tool_on_listen_in_turns_by_default():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        read = context.client.get(f"{_AGENTS}/{context.agent.id}", headers=_auth(context.access_token)).json()

        assert_that(read, has_entries(listen_in_allowed_tools=None, pending_listen_in_tools=False))


# --- who may set it -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("persona", "expected"),
    [
        (_owner, status.HTTP_200_OK),
        (_admin, status.HTTP_200_OK),
        (_with_agent_role(AGENT_OWNER_ROLE_ID), status.HTTP_403_FORBIDDEN),
        (_with_agent_role(AGENT_EDITOR_ROLE_ID), status.HTTP_403_FORBIDDEN),
        (_with_agent_role(AGENT_VIEWER_ROLE_ID), status.HTTP_403_FORBIDDEN),
        (_with_custom_role_carrying_the_key, status.HTTP_403_FORBIDDEN),
        (_unassigned_member, status.HTTP_404_NOT_FOUND),
        (_pending_member, status.HTTP_404_NOT_FOUND),
        (_platform_admin, status.HTTP_403_FORBIDDEN),
    ],
    ids=[
        "owner",
        "admin",
        "agent-owner",
        "agent-editor",
        "agent-viewer",
        "custom-role-with-key",
        "unassigned",
        "pending",
        "platform-admin",
    ],
)
def test_only_owners_and_admins_limit_an_agents_listen_in_tools(persona, expected):
    with given([*_GIVEN, there_is_an_agent()]) as context:
        token = persona(context)

        response = _set_tools(context, token, ["web_search"])

        assert_that(response.status_code, equal_to(expected))
        stored = _stored_agent(context).listen_in_allowed_tools
        assert_that(stored, equal_to(["web_search"] if expected == status.HTTP_200_OK else None))


def test_an_agent_in_another_organization_or_deleted_is_not_found():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        home_agent = context.agent

        with when("an Owner of another Organization names this Agent under their own"):
            organization = context.organization
            outsider_org = uuid7()
            outsider, _ = _member(context, OrganizationRole.OWNER, organization_id=outsider_org)
            response = context.client.put(
                f"/api/v1/organizations/{outsider_org}/agents/{home_agent.id}/listen-in-tools",
                json={"allowed_tools": ["web_search"]},
                headers=_auth(outsider),
            )
            context.organization = organization

        with then("it is not found and nothing changes"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))
            assert_that(_stored_agent(context).listen_in_allowed_tools, equal_to(None))

        with when("the Agent is soft-deleted"):
            deleted = _stored_agent(context)
            deleted.deleted_at = datetime.now(UTC)
            _delegate(context).save(deleted)

        with then("its own Owner cannot change it either"):
            assert_that(
                _set_tools(context, context.access_token, ["web_search"]).status_code,
                equal_to(status.HTTP_404_NOT_FOUND),
            )


def test_the_listen_in_action_is_offered_to_owners_and_admins_only():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        url = f"{_AGENTS}/{context.agent.id}"
        editor = _with_agent_role(AGENT_EDITOR_ROLE_ID)(context)

        owner_actions = context.client.get(url, headers=_auth(context.access_token)).json()["allowed_actions"]
        editor_actions = context.client.get(url, headers=_auth(editor)).json()["allowed_actions"]

        assert_that(owner_actions, has_item("agent.listen_in.manage"))
        assert_that(editor_actions, is_not(has_item("agent.listen_in.manage")))


def test_a_bot_is_refused_and_reads_as_using_every_tool():
    with given([*_GIVEN, there_is_an_agent(name="Parent")]) as context:
        parent = context.agent
        there_is_an_agent(name="Bot", parent_agent_id=parent.id, bot_slot=1)(context)

        response = _set_tools(context, context.access_token, ["web_search"])

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
        assert_that(_stored_agent(context).listen_in_allowed_tools, equal_to(None))
        read = context.client.get(f"{_AGENTS}/{context.agent.id}", headers=_auth(context.access_token)).json()
        assert_that(read, has_entries(listen_in_allowed_tools=None, pending_listen_in_tools=False))


# --- what a list may hold ------------------------------------------------------------


@pytest.mark.parametrize(
    "allowed_tools",
    [["web search"], [""], ["x" * 65], ["rm -rf"], [f"tool_{index}" for index in range(51)], "web_search"],
    ids=["space", "empty", "too-long", "shell", "too-many", "not-a-list"],
)
def test_a_list_holds_tool_names_only_and_at_most_fifty(allowed_tools):
    with given([*_GIVEN, there_is_an_agent()]) as context:
        response = _set_tools(context, context.access_token, allowed_tools)

        assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT))
        assert_that(_stored_agent(context).listen_in_allowed_tools, equal_to(None))
        assert_that(_events(context), has_length(0))


def test_a_list_keeps_each_tool_once_in_order_and_may_be_empty():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        owner = context.access_token

        repeated = _set_tools(context, owner, ["web_search", "mcp:jira.get-issue", "web_search"])
        empty = _set_tools(context, owner, [])

        assert_that(repeated.json()["listen_in_allowed_tools"], equal_to(["web_search", "mcp:jira.get-issue"]))
        assert_that(empty.json()["listen_in_allowed_tools"], equal_to([]))


def test_the_body_names_only_the_list():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        response = context.client.put(
            f"{_AGENTS}/{context.agent.id}/listen-in-tools",
            json={"allowed_tools": None, "mode": "all"},
            headers=_auth(context.access_token),
        )

        assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT))


# --- a change applies at the next start ---------------------------------------------


def test_a_running_openclaw_agent_gets_its_list_at_its_next_start():
    with given([*_GIVEN, there_is_an_agent(), _listens_in_on_slack]) as context:
        owner = context.access_token
        agent_url = f"{_AGENTS}/{context.agent.id}"

        with when("the Agent starts without a list"):
            assert_that(
                context.client.post(f"{agent_url}/start", headers=_auth(owner)).status_code,
                equal_to(status.HTTP_200_OK),
            )

        with then("its guard lets listen-in turns use every tool"):
            overlay = json.loads(_started_config_map(context)["openclaw-config-overlay.json"])
            guard = overlay["plugins"]["entries"]["agentbarn-listen-in"]["config"]
            assert_that("allowedTools" in guard, equal_to(False))
            assert_that(_stored_agent(context).running_listen_in_tools, equal_to({"allowed_tools": None}))

        with when("the Owner limits it to web search while it runs"):
            context.injector.get(KubernetesClient).reset_mock()
            response = _set_tools(context, owner, ["web_search"])

        with then("it keeps running, and a restart is pending"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(
                response.json(),
                has_entries(
                    status=AgentStatus.RUNNING.value,
                    listen_in_allowed_tools=["web_search"],
                    pending_listen_in_tools=True,
                    restart_reasons=["listen_in_tools"],
                ),
            )
            k8s = context.injector.get(KubernetesClient)
            assert_that(k8s.delete_deployment.called or k8s.create_deployment.called, equal_to(False))

        with then("the change is audited once"):
            events = _events(context)
            assert_that(events, has_length(1))
            assert_that(events[0].event_scope, equal_to(EventScope.ORGANIZATION))
            assert_that(
                events[0].payload,
                has_entries(agent_id=str(context.agent.id), allowed_tools=["web_search"], previous_allowed_tools=None),
            )

        with when("the same list is saved again"):
            _set_tools(context, owner, ["web_search"])

        with then("nothing is recorded"):
            assert_that(_events(context), has_length(1))

        with when("the Agent restarts"):
            context.client.post(f"{agent_url}/stop", headers=_auth(owner))
            assert_that(_stored_agent(context).running_listen_in_tools, equal_to(None))
            context.client.post(f"{agent_url}/start", headers=_auth(owner))

        with then("its guard has the list, and nothing is pending"):
            overlay = json.loads(_started_config_map(context)["openclaw-config-overlay.json"])
            guard = overlay["plugins"]["entries"]["agentbarn-listen-in"]["config"]
            assert_that(guard["allowedTools"], equal_to({"main": ["web_search"]}))
            read = context.client.get(agent_url, headers=_auth(owner)).json()
            assert_that(read["pending_listen_in_tools"], equal_to(False))

        with when("the Owner allows every tool again while it runs"):
            response = _set_tools(context, owner, None)

        with then("that is pending until the next start, and audited"):
            assert_that(response.json(), has_entries(listen_in_allowed_tools=None, pending_listen_in_tools=True))
            assert_that(
                _events(context)[-1].payload, has_entries(allowed_tools=None, previous_allowed_tools=["web_search"])
            )


def test_a_hermes_agent_gets_its_list_in_the_profile_config():
    with given([*_GIVEN, there_is_an_agent(agent_type=AgentType.HERMES), _listens_in_on_slack]) as context:
        owner = context.access_token
        _set_tools(context, owner, ["web_search", "web_extract"])

        response = context.client.post(f"{_AGENTS}/{context.agent.id}/start", headers=_auth(owner))

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        config = yaml.safe_load(_started_config_map(context)["hermes-config.yaml"])
        assert_that(config["_agentbarn_listen_in"], equal_to({"allowed_tools": ["web_search", "web_extract"]}))
        assert_that(
            _stored_agent(context).running_listen_in_tools, equal_to({"allowed_tools": ["web_search", "web_extract"]})
        )
