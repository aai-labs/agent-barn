"""Integration tests for a Platform Administrator overriding one Agent's storage size (AF-488).

As the Agent Size override: any enabled size, whether or not the Organization may choose
it; setting one locks the storage size for the Organization until it is cleared; the
Platform Agents list shows it. And, as for every choice, a size smaller than the volume
needs the data moved (AF-500).
"""

from uuid import UUID, uuid7

import pytest
from fastapi import status
from hamcrest import assert_that, equal_to, has_entries, has_length

from api.domains.agent_storage_sizes.models import GIB, AgentStorageSize, OrganizationAgentStorageSize
from api.domains.agents.models import Agent
from api.domains.agents.repository import AgentRepository, AgentStorageSizeSetByPlatform
from api.domains.events import ActorIdentity, ActorIdentityType
from api.domains.events.catalog import AGENT_AGENT_STORAGE_SIZE_CHANGED
from api.domains.events.models import EventScope, OutboxMessage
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
from api.tests.steps.template import there_is_a_template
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
            "API_EXTERNAL_URL": "https://api.test.com",
            "SKIP_SLACK_TOKEN_VALIDATION": "true",
        }
    ),
    prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
    prepare_api_server(),
    create_test_client(),
    database_repo_is_ready(),
    database_is_clean(),
    there_is_an_organization_with_user_and_access_token(email="platform-storage-owner@example.com"),
    use_org_for_auth(),
    there_is_a_template(),
]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _delegate(context) -> PostgresRepositoryDelegate:
    return context.injector.get(PostgresRepositoryDelegate)


def _size(context, name: str, gibibytes: int = 20, *, enabled: bool = True) -> AgentStorageSize:
    size = AgentStorageSize(name=name, storage_bytes=gibibytes * GIB, enabled=enabled, sort_order=gibibytes)
    _delegate(context).save(size)
    return size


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


def _override(context, token: str, size_id, agent_id: UUID | None = None):
    url = f"{_PLATFORM_AGENTS}/{agent_id or context.agent.id}/agent-storage-size"
    return context.client.put(
        url, json={"agent_storage_size_id": str(size_id) if size_id is not None else None}, headers=_auth(token)
    )


def _org_set_size(context, token: str, size_id):
    url = f"{_AGENTS}/{context.agent.id}/agent-storage-size".format(organization_id=context.organization.id)
    return context.client.put(
        url, json={"agent_storage_size_id": str(size_id) if size_id is not None else None}, headers=_auth(token)
    )


def _events(context) -> list[OutboxMessage]:
    return [
        message
        for message in _delegate(context).find_all(OutboxMessage)
        if message.event_name == AGENT_AGENT_STORAGE_SIZE_CHANGED
    ]


def _stored_agent(context) -> Agent:
    agent = _delegate(context).find_by_id(Agent, context.agent.id)
    assert agent is not None
    return agent


def test_only_a_platform_administrator_with_a_writable_credential_overrides():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        large = _size(context, "Large")
        admin = _platform_admin(context)
        read_only = context.client.post(
            "/api/v1/auth/me/api-keys", json={"name": "Automation", "access_mode": "READ_ONLY"}, headers=_auth(admin)
        ).json()["token"]

        for token in (context.access_token, read_only):
            assert_that(_override(context, token, large.id).status_code, equal_to(status.HTTP_403_FORBIDDEN))
        assert_that(_stored_agent(context).agent_storage_size_id, equal_to(None))


def test_an_override_gives_a_size_the_organization_cannot_choose_and_locks_it_until_cleared():
    with given([*_GIVEN, there_is_an_agent(name="Sally")]) as context:
        large, medium = _size(context, "Large"), _size(context, "Medium", 5)
        _delegate(context).save(
            OrganizationAgentStorageSize(organization_id=context.organization.id, agent_storage_size_id=medium.id)
        )
        admin = _platform_admin(context)

        with when("the administrator gives Sally Large, which her Organization may not choose"):
            response = _override(context, admin, large.id)

        with then("Sally gets Large, locked, recorded once as the platform's"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(
                response.json(),
                has_entries(
                    agent_storage_size_id=str(large.id),
                    agent_storage_size_set_by_platform=True,
                    agent_storage_size=has_entries(name="Large", storage_bytes=20 * GIB),
                ),
            )
            [event] = _events(context)
            assert_that(event.event_scope, equal_to(EventScope.ORGANIZATION))
            assert_that(event.payload, has_entries(agent_storage_size_name="Large", by_platform=True))

        with then("the Organization sees the lock and cannot change it"):
            agent = context.client.get(
                f"{_AGENTS}/{context.agent.id}".format(organization_id=context.organization.id),
                headers=_auth(context.access_token),
            ).json()
            assert_that(agent, has_entries(agent_storage_size_set_by_platform=True))
            refused = _org_set_size(context, context.access_token, medium.id)
            assert_that(refused.status_code, equal_to(status.HTTP_409_CONFLICT))

        with when("the administrator clears the override"):
            cleared = _override(context, admin, None)

        with then("the Agent follows the default again, unlocked, and the Owner may choose"):
            assert_that(
                cleared.json(),
                has_entries(
                    agent_storage_size_id=None,
                    agent_storage_size_set_by_platform=False,
                    agent_storage_size=has_entries(name="Standard"),
                ),
            )
            assert_that(
                _org_set_size(context, context.access_token, medium.id).status_code, equal_to(status.HTTP_200_OK)
            )


def test_resending_the_same_override_records_nothing():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        large = _size(context, "Large")
        admin = _platform_admin(context)

        _override(context, admin, large.id)
        assert_that(_override(context, admin, large.id).status_code, equal_to(status.HTTP_200_OK))

        assert_that(_events(context), has_length(1))


def test_a_disabled_or_unknown_size_is_refused_and_an_unknown_agent_is_not_found():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        retired = _size(context, "Retired", 30, enabled=False)
        admin = _platform_admin(context)

        for size_id in (retired.id, uuid7()):
            assert_that(_override(context, admin, size_id).status_code, equal_to(status.HTTP_400_BAD_REQUEST))
        assert_that(_override(context, admin, None, agent_id=uuid7()).status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_an_override_smaller_than_the_volume_is_refused_unless_the_data_moves():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        medium = _size(context, "Medium", 5)
        agent = _stored_agent(context)
        agent.provisioned_storage_bytes = 20 * GIB
        _delegate(context).save(agent)
        admin = _platform_admin(context)

        response = _override(context, admin, medium.id)

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
        assert_that(
            response.json()["detail"],
            has_entries(code="STORAGE_MOVE_REQUIRED", provisioned_storage_bytes=20 * GIB),
        )
        assert_that(_stored_agent(context).agent_storage_size_id, equal_to(None))


def test_an_override_can_be_cleared_after_the_agent_grew_past_the_default():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        large = _size(context, "Large")
        admin = _platform_admin(context)
        _override(context, admin, large.id)
        agent = _stored_agent(context)
        agent.provisioned_storage_bytes = 20 * GIB
        _delegate(context).save(agent)

        with when("the administrator clears the override of an Agent whose volume is larger than the default"):
            cleared = _override(context, admin, None)

        with then("the lock comes off and the Agent follows the default, keeping its volume"):
            assert_that(cleared.status_code, equal_to(status.HTTP_200_OK))
            assert_that(
                cleared.json(),
                has_entries(
                    agent_storage_size_id=None,
                    agent_storage_size_set_by_platform=False,
                    provisioned_storage_bytes=20 * GIB,
                ),
            )


def test_clearing_an_agent_with_no_override_changes_nothing():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        large = _size(context, "Large")
        agent = _stored_agent(context)
        agent.agent_storage_size_id = large.id
        _delegate(context).save(agent)
        admin = _platform_admin(context)

        with when("an administrator clears the override of an Agent whose Organization chose Large"):
            response = _override(context, admin, None)

        with then("the Agent stays on Large and nothing is recorded"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(_stored_agent(context).agent_storage_size_id, equal_to(large.id))
            assert_that(_events(context), has_length(0))


def test_an_override_set_after_the_organizations_check_still_locks_it_out():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        large, medium = _size(context, "Large"), _size(context, "Medium", 10)
        agent = _stored_agent(context)
        agent.agent_storage_size_id = large.id
        agent.agent_storage_size_set_by_platform = True
        _delegate(context).save(agent)
        repository = context.injector.get(AgentRepository)
        actor = ActorIdentity(type=ActorIdentityType.USER, id=context.user.id)

        with then("writing the Organization's choice, as if its check came before the override, is refused"):
            with pytest.raises(AgentStorageSizeSetByPlatform):
                repository.set_agent_storage_size_with_event(
                    context.agent, medium.id, actor=actor, actor_display="Owner"
                )
            assert_that(_stored_agent(context).agent_storage_size_id, equal_to(large.id))


def test_the_platform_list_shows_each_agents_storage():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        large = _size(context, "Large")
        admin = _platform_admin(context)
        _override(context, admin, large.id)
        agent = _stored_agent(context)
        agent.provisioned_storage_bytes = 1 * GIB
        _delegate(context).save(agent)

        [row] = context.client.get(_PLATFORM_AGENTS, headers=_auth(admin)).json()["items"]

        assert_that(
            row,
            has_entries(
                agent_storage_size_id=str(large.id),
                agent_storage_size=has_entries(name="Large"),
                agent_storage_size_set_by_platform=True,
                provisioned_storage_bytes=1 * GIB,
            ),
        )
