"""Integration tests for an Agent's Browser setting.

The contract under test (docs/features/agent-browser.md):

- only Organization Owners and Admins (`agent.browser.manage`) turn it on or off, never Agent
  Owners or Editors; an Agent the caller cannot see is not found;
- turning it on needs a size with at least a 2Gi memory limit and, for an OpenClaw Agent, a
  storage size of at least 2Gi (409, naming the smallest the Organization can choose that has it);
- while it is on, the Organization cannot choose a size or storage size under that (409); a
  Platform Administrator's override can, and the Agent then starts without a browser;
- a change never stops the Agent: it applies at the next start, and `pending_browser` says so;
- a start with it gives an OpenClaw pod the install script and the AGENTS.md section, and points
  a Hermes pod at its image's Chrome; a start without it does none of that;
- every change leaves one audit Event, and an unchanged save none.
"""

from datetime import UTC, datetime
from uuid import UUID, uuid7

import pytest
import yaml
from fastapi import status
from hamcrest import assert_that, contains_string, equal_to, has_entries, has_item, has_key, has_length, is_not, not_

from api.domains.agent_sizes.models import GIB, MIB, AgentSize, OrganizationAgentSize
from api.domains.agent_storage_sizes.models import AgentStorageSize, OrganizationAgentStorageSize
from api.domains.agents.builders import HERMES_BROWSER_ENV
from api.domains.agents.models import Agent, AgentStatus, AgentType
from api.domains.agents.repository import (
    AgentRepository,
    AgentSizeTooSmallForBrowser,
    AgentStorageTooSmallForBrowser,
)
from api.domains.events import ActorIdentity, ActorIdentityType
from api.domains.events.catalog import AGENT_BROWSER_CHANGED
from api.domains.events.models import EventScope, OutboxMessage
from api.domains.rbac.catalog import AGENT_EDITOR_ROLE_ID, AGENT_OWNER_ROLE_ID, AGENT_VIEWER_ROLE_ID
from api.domains.users.organization_users.models import OrganizationRole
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
            "SKIP_SLACK_TOKEN_VALIDATION": "true",
        }
    ),
    prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
    prepare_api_server(),
    create_test_client(),
    database_repo_is_ready(),
    database_is_clean(),
    there_is_an_organization_with_user_and_access_token(email="browser-owner@example.com"),
    use_org_for_auth(),
    there_is_a_template(),
]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _delegate(context) -> PostgresRepositoryDelegate:
    return context.injector.get(PostgresRepositoryDelegate)


def _size(context, name: str, *, scale: int = 2) -> AgentSize:
    """Standard times `scale`: 2 is a 2Gi memory limit, the least a browser needs."""
    size = AgentSize(
        name=name,
        cpu_request_millicores=50 * scale,
        cpu_limit_millicores=500 * scale,
        memory_request_bytes=320 * MIB * scale,
        memory_limit_bytes=1 * GIB * scale,
        enabled=True,
        sort_order=scale,
    )
    _delegate(context).save(size)
    return size


def _allow(context, *sizes: AgentSize) -> None:
    for size in sizes:
        _delegate(context).save(OrganizationAgentSize(organization_id=context.organization.id, agent_size_id=size.id))


def _on_size(context, size: AgentSize, agent_id: UUID | None = None) -> None:
    agent = _stored_agent(context, agent_id)
    agent.agent_size_id = size.id
    _delegate(context).save(agent)


def _storage(context, name: str, *, gib: int = 2) -> AgentStorageSize:
    """A storage size of `gib`; 2 is the least a browser needs."""
    storage_size = AgentStorageSize(name=name, storage_bytes=gib * GIB, enabled=True, sort_order=gib)
    _delegate(context).save(storage_size)
    return storage_size


def _allow_storage(context, *storage_sizes: AgentStorageSize) -> None:
    for storage_size in storage_sizes:
        _delegate(context).save(
            OrganizationAgentStorageSize(organization_id=context.organization.id, agent_storage_size_id=storage_size.id)
        )


def _on_storage(context, storage_size: AgentStorageSize, agent_id: UUID | None = None) -> None:
    agent = _stored_agent(context, agent_id)
    agent.agent_storage_size_id = storage_size.id
    _delegate(context).save(agent)


def _ready_for_browser(context, agent_id: UUID | None = None) -> None:
    """A size and a storage size that hold a browser."""
    _on_size(context, _size(context, "Medium"), agent_id)
    _on_storage(context, _storage(context, "Roomy"), agent_id)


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


def _set_browser(context, token: str, enabled: bool, agent_id: UUID | None = None):
    url = f"{_AGENTS}/{agent_id or context.agent.id}/browser"
    return context.client.put(url, json={"enabled": enabled}, headers=_auth(token))


def _set_size(context, token: str, size_id, agent_id: UUID | None = None):
    url = f"{_AGENTS}/{agent_id or context.agent.id}/agent-size"
    return context.client.put(
        url, json={"agent_size_id": str(size_id) if size_id is not None else None}, headers=_auth(token)
    )


def _set_storage(context, token: str, storage_size_id, agent_id: UUID | None = None):
    url = f"{_AGENTS}/{agent_id or context.agent.id}/agent-storage-size"
    return context.client.put(
        url,
        json={"agent_storage_size_id": str(storage_size_id) if storage_size_id is not None else None},
        headers=_auth(token),
    )


def _events(context) -> list[OutboxMessage]:
    return [
        message for message in _delegate(context).find_all(OutboxMessage) if message.event_name == AGENT_BROWSER_CHANGED
    ]


def _stored_agent(context, agent_id: UUID | None = None) -> Agent:
    agent = _delegate(context).find_by_id(Agent, agent_id or context.agent.id)
    assert agent is not None
    return agent


def _started_config_map(context) -> dict[str, str]:
    return context.injector.get(KubernetesClient).create_config_map.call_args.args[1].data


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


def _unassigned_member(context):
    return _member(context, OrganizationRole.MEMBER)[0]


def _pending_member(context):
    return _member(context, OrganizationRole.MEMBER, email_verified=False)[0]


# --- who may turn it on -----------------------------------------------------------


@pytest.mark.parametrize(
    ("persona", "expected"),
    [
        (_owner, status.HTTP_200_OK),
        (_admin, status.HTTP_200_OK),
        (_with_agent_role(AGENT_OWNER_ROLE_ID), status.HTTP_403_FORBIDDEN),
        (_with_agent_role(AGENT_EDITOR_ROLE_ID), status.HTTP_403_FORBIDDEN),
        (_with_agent_role(AGENT_VIEWER_ROLE_ID), status.HTTP_403_FORBIDDEN),
        (_unassigned_member, status.HTTP_404_NOT_FOUND),
        (_pending_member, status.HTTP_404_NOT_FOUND),
        (_platform_admin, status.HTTP_403_FORBIDDEN),
    ],
    ids=["owner", "admin", "agent-owner", "agent-editor", "agent-viewer", "unassigned", "pending", "platform-admin"],
)
def test_only_owners_and_admins_turn_on_an_agents_browser(persona, expected):
    with given([*_GIVEN, there_is_an_agent()]) as context:
        _ready_for_browser(context)
        token = persona(context)

        response = _set_browser(context, token, True)

        assert_that(response.status_code, equal_to(expected))
        assert_that(_stored_agent(context).browser_enabled, equal_to(expected == status.HTTP_200_OK))


def test_an_agent_in_another_organization_or_deleted_is_not_found():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        _ready_for_browser(context)
        home_agent = context.agent

        with when("an Owner of another Organization names this Agent under their own"):
            organization = context.organization
            outsider_org = uuid7()
            outsider, _ = _member(context, OrganizationRole.OWNER, organization_id=outsider_org)
            response = context.client.put(
                f"/api/v1/organizations/{outsider_org}/agents/{home_agent.id}/browser",
                json={"enabled": True},
                headers=_auth(outsider),
            )
            context.organization = organization

        with then("it is not found and nothing changes"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))
            assert_that(_stored_agent(context).browser_enabled, equal_to(False))

        with when("the Agent is soft-deleted"):
            deleted = _stored_agent(context)
            deleted.deleted_at = datetime.now(UTC)
            _delegate(context).save(deleted)

        with then("its own Owner cannot change it either"):
            assert_that(
                _set_browser(context, context.access_token, True).status_code, equal_to(status.HTTP_404_NOT_FOUND)
            )


def test_the_browser_action_is_offered_to_owners_and_admins_only():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        url = f"{_AGENTS}/{context.agent.id}"
        editor = _with_agent_role(AGENT_EDITOR_ROLE_ID)(context)

        owner_actions = context.client.get(url, headers=_auth(context.access_token)).json()["allowed_actions"]
        editor_actions = context.client.get(url, headers=_auth(editor)).json()["allowed_actions"]

        assert_that(owner_actions, has_item("agent.browser.manage"))
        assert_that(editor_actions, is_not(has_item("agent.browser.manage")))


# --- what it needs ------------------------------------------------------------------


def test_turning_it_on_needs_a_size_with_enough_memory_and_names_it():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        owner = context.access_token
        _on_storage(context, _storage(context, "Roomy"))

        with when("the Agent is on the default, with a 1Gi limit, and the Organization can choose nothing bigger"):
            response = _set_browser(context, owner, True)

        with then("it is refused, saying to ask a platform administrator"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
            assert_that(response.json()["detail"], contains_string("at least 2 GiB"))
            assert_that(response.json()["detail"], contains_string("ask a platform administrator"))
            assert_that(_stored_agent(context).browser_enabled, equal_to(False))

        with when("the Organization may choose Medium (2Gi) and Large (4Gi)"):
            large = _size(context, "Large", scale=4)
            medium = _size(context, "Medium")
            _allow(context, large, medium)
            response = _set_browser(context, owner, True)

        with then("the refusal names the smallest that holds a browser"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
            assert_that(response.json()["detail"], contains_string("Choose Medium or bigger"))

        with when("the Owner chooses Medium and tries again"):
            assert_that(_set_size(context, owner, medium.id).status_code, equal_to(status.HTTP_200_OK))
            response = _set_browser(context, owner, True)

        with then("Browser is on"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json(), has_entries(browser_enabled=True, browser_size_too_small=False))


def test_a_hermes_agent_needs_the_memory_but_not_the_storage():
    with given([*_GIVEN, there_is_an_agent(agent_type=AgentType.HERMES)]) as context:
        owner = context.access_token
        medium = _size(context, "Medium")
        roomy = _storage(context, "Roomy")
        _allow(context, medium)
        _allow_storage(context, roomy)

        with when("the Hermes Agent is on the default size, with a 1Gi limit"):
            response = _set_browser(context, owner, True)

        with then("it is refused, naming a size that holds a browser"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
            assert_that(response.json()["detail"], contains_string("Choose Medium or bigger"))

        with when("it is on Medium, still with the default 1Gi storage"):
            assert_that(_set_size(context, owner, medium.id).status_code, equal_to(status.HTTP_200_OK))
            response = _set_browser(context, owner, True)

        with then("Browser is on, and nothing says its storage is too small"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json(), has_entries(browser_enabled=True, browser_storage_too_small=False))

        with when("the Owner picks a bigger storage size and goes back to the default"):
            assert_that(_set_storage(context, owner, roomy.id).status_code, equal_to(status.HTTP_200_OK))
            response = _set_storage(context, owner, None)

        with then("Browser does not stand in the way"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))


def test_a_hermes_agent_is_pointed_at_its_images_chrome_only_with_browser_on():
    with given([*_GIVEN, there_is_an_agent(agent_type=AgentType.HERMES)]) as context:
        owner = context.access_token
        _on_size(context, _size(context, "Medium"))
        agent_url = f"{_AGENTS}/{context.agent.id}"
        k8s = context.injector.get(KubernetesClient)

        with when("it starts with Browser off"):
            context.client.post(f"{agent_url}/start", headers=_auth(owner))

        with then("Hermes is told of no Chrome, and to use neither Browser Use mode nor a cloud browser"):
            config = yaml.safe_load(_started_config_map(context)["hermes-config.yaml"])
            assert_that(config["browser"], equal_to({"backend": "off", "cloud_provider": "local"}))
            secret = k8s.create_secret.call_args.args[1].string_data
            assert_that(secret, not_(has_key("AGENT_BROWSER_EXECUTABLE_PATH")))
            assert_that(_stored_agent(context).running_browser, equal_to(False))

        with when("Browser is turned on and it restarts"):
            assert_that(_set_browser(context, owner, True).json(), has_entries(pending_browser=True))
            context.client.post(f"{agent_url}/stop", headers=_auth(owner))
            context.client.post(f"{agent_url}/start", headers=_auth(owner))

        with then("it is pointed at the image's Chrome, with nothing to install"):
            secret = k8s.create_secret.call_args.args[1].string_data
            assert_that(secret, has_entries(HERMES_BROWSER_ENV))
            assert_that(secret["AGENT_BROWSER_ARGS"], not_(contains_string("--no-sandbox")))
            assert_that(_started_config_map(context), not_(has_key("browser-setup.sh")))
            assert_that(_stored_agent(context).running_browser, equal_to(True))


def test_while_it_is_on_the_organization_cannot_choose_a_smaller_size_but_the_platform_can():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        owner = context.access_token
        _on_storage(context, _storage(context, "Roomy"))
        medium = _size(context, "Medium")
        _allow(context, medium)
        assert_that(_set_size(context, owner, medium.id).status_code, equal_to(status.HTTP_200_OK))
        assert_that(_set_browser(context, owner, True).status_code, equal_to(status.HTTP_200_OK))

        with when("the Owner goes back to the default"):
            response = _set_size(context, owner, None)

        with then("it is refused, saying to turn Browser off first"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
            assert_that(response.json()["detail"], contains_string("Turn Browser off first"))
            assert_that(_stored_agent(context).agent_size_id, equal_to(medium.id))

        with when("a Platform Administrator puts it on the default instead"):
            admin = _platform_admin(context)
            standard_id = next(size.id for size in _delegate(context).find_all(AgentSize) if size.is_default)
            override = context.client.put(
                f"/api/v1/platform/agents/{context.agent.id}/agent-size",
                json={"agent_size_id": str(standard_id)},
                headers=_auth(admin),
            )

        with then("it is accepted and the Agent reads as too small for its browser"):
            assert_that(override.status_code, equal_to(status.HTTP_200_OK))
            read = context.client.get(f"{_AGENTS}/{context.agent.id}", headers=_auth(owner)).json()
            assert_that(read, has_entries(browser_enabled=True, browser_size_too_small=True))

        with when("the Agent starts"):
            assert_that(
                context.client.post(f"{_AGENTS}/{context.agent.id}/start", headers=_auth(owner)).status_code,
                equal_to(status.HTTP_200_OK),
            )

        with then("it gets no browser"):
            config_map = _started_config_map(context)
            assert_that(config_map, not_(has_key("browser-setup.sh")))
            assert_that(config_map["AGENTS.md"], not_(contains_string("## Browser")))
            assert_that(_stored_agent(context).running_browser, equal_to(False))

        with when("the Owner turns Browser off"):
            off = _set_browser(context, owner, False)

        with then("turning off needs no size, and nothing is pending since it started without one"):
            assert_that(off.status_code, equal_to(status.HTTP_200_OK))
            assert_that(off.json(), has_entries(browser_enabled=False, pending_browser=False))


def test_turning_it_on_needs_a_storage_size_with_enough_room_and_names_it():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        owner = context.access_token
        _on_size(context, _size(context, "Medium"))

        with when("the Agent has the default 1Gi storage, and the Organization can choose nothing bigger"):
            response = _set_browser(context, owner, True)

        with then("it is refused, saying to ask a platform administrator"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
            assert_that(response.json()["detail"], contains_string("storage size of at least 2 GiB"))
            assert_that(response.json()["detail"], contains_string("ask a platform administrator"))
            assert_that(_stored_agent(context).browser_enabled, equal_to(False))

        with when("the Organization may choose Spacious (5Gi) and Roomy (2Gi)"):
            spacious = _storage(context, "Spacious", gib=5)
            roomy = _storage(context, "Roomy")
            _allow_storage(context, spacious, roomy)
            response = _set_browser(context, owner, True)

        with then("the refusal names the smallest that holds a browser"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
            assert_that(response.json()["detail"], contains_string("Choose Roomy or bigger for this agent's storage"))

        with when("the Owner chooses Roomy and tries again"):
            assert_that(_set_storage(context, owner, roomy.id).status_code, equal_to(status.HTTP_200_OK))
            response = _set_browser(context, owner, True)

        with then("Browser is on"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json(), has_entries(browser_enabled=True, browser_storage_too_small=False))


def test_storage_a_platform_administrator_set_is_theirs_to_change():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        _on_size(context, _size(context, "Medium"))
        agent = _stored_agent(context)
        agent.agent_storage_size_set_by_platform = True
        _delegate(context).save(agent)

        response = _set_browser(context, context.access_token, True)

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
        assert_that(response.json()["detail"], contains_string("A platform administrator set this agent's storage"))


def test_while_it_is_on_the_organization_cannot_choose_less_storage_but_the_platform_can():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        owner = context.access_token
        _on_size(context, _size(context, "Medium"))
        roomy = _storage(context, "Roomy")
        _allow_storage(context, roomy)
        assert_that(_set_storage(context, owner, roomy.id).status_code, equal_to(status.HTTP_200_OK))
        assert_that(_set_browser(context, owner, True).status_code, equal_to(status.HTTP_200_OK))

        with when("the Owner goes back to the default storage"):
            response = _set_storage(context, owner, None)

        with then("it is refused, saying to turn Browser off first"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
            assert_that(response.json()["detail"], contains_string("Turn Browser off first"))
            assert_that(_stored_agent(context).agent_storage_size_id, equal_to(roomy.id))

        with when("a Platform Administrator puts it on the default storage instead"):
            admin = _platform_admin(context)
            standard_id = next(size.id for size in _delegate(context).find_all(AgentStorageSize) if size.is_default)
            override = context.client.put(
                f"/api/v1/platform/agents/{context.agent.id}/agent-storage-size",
                json={"agent_storage_size_id": str(standard_id)},
                headers=_auth(admin),
            )

        with then("it is accepted and the Agent reads as short of storage for its browser"):
            assert_that(override.status_code, equal_to(status.HTTP_200_OK))
            read = context.client.get(f"{_AGENTS}/{context.agent.id}", headers=_auth(owner)).json()
            assert_that(read, has_entries(browser_enabled=True, browser_storage_too_small=True))

        with when("the Agent starts"):
            assert_that(
                context.client.post(f"{_AGENTS}/{context.agent.id}/start", headers=_auth(owner)).status_code,
                equal_to(status.HTTP_200_OK),
            )

        with then("it gets no browser"):
            assert_that(_started_config_map(context), not_(has_key("browser-setup.sh")))
            assert_that(_stored_agent(context).running_browser, equal_to(False))


# --- a change applies at the next start ---------------------------------------------


def test_a_running_agent_gets_its_browser_at_its_next_start():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        _ready_for_browser(context)
        owner = context.access_token
        agent_url = f"{_AGENTS}/{context.agent.id}"

        with when("the Agent is started without a browser"):
            assert_that(
                context.client.post(f"{agent_url}/start", headers=_auth(owner)).status_code,
                equal_to(status.HTTP_200_OK),
            )

        with then("its pod has neither the install script nor the instructions"):
            config_map = _started_config_map(context)
            assert_that(config_map, not_(has_key("browser-setup.sh")))
            assert_that(config_map["AGENTS.md"], not_(contains_string("## Browser")))
            assert_that(_stored_agent(context).running_browser, equal_to(False))

        with when("the Owner turns Browser on while it runs"):
            context.injector.get(KubernetesClient).reset_mock()
            response = _set_browser(context, owner, True)

        with then("it keeps running, and a restart is pending"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(
                response.json(),
                has_entries(
                    status=AgentStatus.RUNNING.value,
                    browser_enabled=True,
                    pending_browser=True,
                    restart_reasons=["browser"],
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
                has_entries(agent_id=str(context.agent.id), browser_enabled=True, previous_browser_enabled=False),
            )

        with when("it is turned on again"):
            _set_browser(context, owner, True)

        with then("nothing is recorded"):
            assert_that(_events(context), has_length(1))

        with when("the Agent restarts"):
            context.client.post(f"{agent_url}/stop", headers=_auth(owner))
            assert_that(_stored_agent(context).running_browser, equal_to(None))
            context.client.post(f"{agent_url}/start", headers=_auth(owner))

        with then("its pod installs the browser and is told about it, and nothing is pending"):
            config_map = _started_config_map(context)
            assert_that(config_map["browser-setup.sh"], contains_string('AGENT_BROWSER_VERSION="0.45.0"'))
            assert_that(config_map["AGENTS.md"], contains_string("agent-browser skills get core"))
            assert_that(_stored_agent(context).running_browser, equal_to(True))
            read = context.client.get(agent_url, headers=_auth(owner)).json()
            assert_that(read["pending_browser"], equal_to(False))

        with when("the Owner turns it off while it runs"):
            response = _set_browser(context, owner, False)

        with then("the browser stays until the next start"):
            assert_that(response.json(), has_entries(browser_enabled=False, pending_browser=True))
            assert_that(_events(context)[-1].payload, has_entries(browser_enabled=False, previous_browser_enabled=True))


# --- the rule holds under the row lock -----------------------------------------------


def test_the_size_is_checked_again_under_the_lock():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        repository = context.injector.get(AgentRepository)
        actor = ActorIdentity(type=ActorIdentityType.USER, id=context.user.id, organization_id=context.organization.id)

        with when("Browser is turned on for an Agent whose size shrank after the service's check"):
            agent = _stored_agent(context)

        with then("the write refuses it"):
            with pytest.raises(AgentSizeTooSmallForBrowser):
                repository.set_agent_browser_with_event(agent, True, actor=actor, actor_display="Owner")
            assert_that(_stored_agent(context).browser_enabled, equal_to(False))

        with when("the Agent has Browser on and the Organization's choice of the default arrives afterwards"):
            medium = _size(context, "Medium")
            _on_size(context, medium)
            agent = _stored_agent(context)
            agent.browser_enabled = True
            _delegate(context).save(agent)

        with then("the size write refuses it too"):
            with pytest.raises(AgentSizeTooSmallForBrowser):
                repository.set_agent_size_with_event(_stored_agent(context), None, actor=actor, actor_display="Owner")
            assert_that(_stored_agent(context).agent_size_id, equal_to(medium.id))


def test_the_storage_size_is_checked_again_under_the_lock():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        repository = context.injector.get(AgentRepository)
        actor = ActorIdentity(type=ActorIdentityType.USER, id=context.user.id, organization_id=context.organization.id)
        _on_size(context, _size(context, "Medium"))

        with when("Browser is turned on for an Agent whose storage shrank after the service's check"):
            agent = _stored_agent(context)

        with then("the write refuses it"):
            with pytest.raises(AgentStorageTooSmallForBrowser):
                repository.set_agent_browser_with_event(agent, True, actor=actor, actor_display="Owner")
            assert_that(_stored_agent(context).browser_enabled, equal_to(False))

        with when("the Agent has Browser on and the Organization's choice of the default storage arrives afterwards"):
            roomy = _storage(context, "Roomy")
            _on_storage(context, roomy)
            agent = _stored_agent(context)
            agent.browser_enabled = True
            _delegate(context).save(agent)

        with then("the storage write refuses it too"):
            with pytest.raises(AgentStorageTooSmallForBrowser):
                repository.set_agent_storage_size_with_event(
                    _stored_agent(context), None, actor=actor, actor_display="Owner"
                )
            assert_that(_stored_agent(context).agent_storage_size_id, equal_to(roomy.id))
