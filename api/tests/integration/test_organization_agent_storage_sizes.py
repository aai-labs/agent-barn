"""Integration tests for Organizations choosing an Agent Storage Size (AF-488).

The contract under test, the same as for Agent Sizes:

- a Platform Administrator sets which storage sizes an Organization may choose beyond the
  default; only enabled sizes can be added, and the default is never stored;
- any member reads what the Organization can choose; only Owners and Admins
  (`agent.size.manage`) choose a storage size when hiring or later;
- withdrawing or disabling a size leaves the Agents on it, and a size any Agent row
  references, even a soft-deleted one, cannot be deleted;
- a choice is re-checked under its locks, so a size withdrawn or disabled meanwhile is refused;
- making an allowed size the default puts the old default in its place;
- every change, a size chosen on hire included, leaves one audit Event, and an unchanged save none.

And one rule of its own: a volume claim never shrinks, so a size smaller than the Agent's
volume already is needs its data moved, and is refused unless that was asked for (AF-500;
see test_agent_storage_move_api.py).
"""

from datetime import UTC, datetime
from uuid import UUID, uuid7

import pytest
from fastapi import status
from hamcrest import assert_that, contains_exactly, equal_to, has_entries, has_item, has_length, is_not

from api.domains.agent_storage_sizes.models import (
    GIB,
    STANDARD_STORAGE_SIZE_ID,
    AgentStorageSize,
    OrganizationAgentStorageSize,
)
from api.domains.agents.models import Agent, StorageMoveStep
from api.domains.agents.repository import AgentRepository, AgentStorageSizeTooSmall, AgentStorageSizeUnavailable
from api.domains.agents.storage_move import StorageMoveService
from api.domains.events import ActorIdentity, ActorIdentityType
from api.domains.events.catalog import (
    AGENT_AGENT_STORAGE_SIZE_CHANGED,
    AGENT_CREATED,
    ORGANIZATION_AGENT_STORAGE_SIZES_CHANGED,
    PLATFORM_AGENT_STORAGE_SIZE_CHANGED,
)
from api.domains.events.models import EventScope, OutboxMessage
from api.domains.rbac.catalog import AGENT_EDITOR_ROLE_ID, AGENT_OWNER_ROLE_ID, PERMISSION_ID_BY_KEY, PermissionKey
from api.domains.rbac.models import AgentAccessRole, AgentAccessRolePermission
from api.domains.users.organization_users.models import OrganizationRole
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
from api.tests.steps.organization import there_is_an_organization, there_is_an_organization_with_user_and_access_token
from api.tests.steps.template import there_is_a_template
from api.tests.steps.user import there_is_a_user, there_is_an_access_token_for_user

_AGENTS = "/api/v1/organizations/{organization_id}/agents"
_ORG_SIZES = "/api/v1/organizations/{organization_id}/agent-storage-sizes"
_PLATFORM_ORG = "/api/v1/platform/organizations/{organization_id}"
_CATALOG = "/api/v1/platform/agent-storage-sizes"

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
    there_is_an_organization_with_user_and_access_token(email="storage-sizes-owner@example.com"),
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


def _allow(context, *sizes: AgentStorageSize, organization_id: UUID | None = None) -> None:
    for size in sizes:
        _delegate(context).save(
            OrganizationAgentStorageSize(
                organization_id=organization_id or context.organization.id, agent_storage_size_id=size.id
            )
        )


def _disable(context, size: AgentStorageSize) -> None:
    size.enabled = False
    _delegate(context).save(size)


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


def _set_allowed(context, token: str, size_ids: list, organization_id: UUID | None = None):
    url = f"{_PLATFORM_ORG}/agent-storage-sizes".format(organization_id=organization_id or context.organization.id)
    return context.client.put(
        url, json={"agent_storage_size_ids": [str(size_id) for size_id in size_ids]}, headers=_auth(token)
    )


def _stored_allowed(context, token: str, organization_id: UUID | None = None) -> list[str]:
    url = _PLATFORM_ORG.format(organization_id=organization_id or context.organization.id)
    return context.client.get(url, headers=_auth(token)).json()["agent_storage_size_ids"]


def _choosable(context, token: str):
    return context.client.get(_ORG_SIZES, headers=_auth(token))


def _set_size(context, token: str, size_id, agent_id: UUID | None = None):
    url = f"{_AGENTS}/{agent_id or context.agent.id}/agent-storage-size"
    return context.client.put(
        url, json={"agent_storage_size_id": str(size_id) if size_id is not None else None}, headers=_auth(token)
    )


def _hire(context, token: str, **extra):
    body = {"name": "Stored Agent", "template_key": "test-template", **extra}
    return context.client.post(_AGENTS, json=body, headers=_auth(token))


def _events(context, name: str) -> list[OutboxMessage]:
    return [message for message in _delegate(context).find_all(OutboxMessage) if message.event_name == name]


def _stored_agent(context, agent_id: UUID | None = None) -> Agent:
    agent = _delegate(context).find_by_id(Agent, agent_id or context.agent.id)
    assert agent is not None
    return agent


def _give_volume(context, gibibytes: int, agent_id: UUID | None = None) -> None:
    """As if the Agent had started on a volume of this size."""
    agent = _stored_agent(context, agent_id)
    agent.provisioned_storage_bytes = gibibytes * GIB
    _delegate(context).save(agent)


# --- the platform decides the allowed set ---------------------------------------


def test_a_platform_administrator_sets_the_allowed_set_and_it_is_audited_once():
    with given(_GIVEN) as context:
        large = _size(context, "Large")
        admin = _platform_admin(context)

        with when("the administrator allows Large, sending the default along with it"):
            response = _set_allowed(context, admin, [large.id, STANDARD_STORAGE_SIZE_ID])

        with then("only Large is stored, since the default is always choosable"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json()["agent_storage_size_ids"], equal_to([str(large.id)]))
            assert_that(_stored_allowed(context, admin), equal_to([str(large.id)]))

        with then("one Organization-scoped Event records the before and after"):
            [event] = _events(context, ORGANIZATION_AGENT_STORAGE_SIZES_CHANGED)
            assert_that(event.event_scope, equal_to(EventScope.ORGANIZATION))
            assert_that(event.organization_id, equal_to(context.organization.id))
            assert_that(
                event.payload,
                has_entries(
                    agent_storage_size_ids=[str(large.id)],
                    agent_storage_size_names=["Large"],
                    previous_agent_storage_size_ids=[],
                    previous_agent_storage_size_names=[],
                ),
            )

        with when("the same set is saved again"):
            again = _set_allowed(context, admin, [large.id])

        with then("nothing changed, so nothing is recorded"):
            assert_that(again.status_code, equal_to(status.HTTP_200_OK))
            assert_that(_events(context, ORGANIZATION_AGENT_STORAGE_SIZES_CHANGED), has_length(1))


def test_only_enabled_sizes_can_be_added_but_one_disabled_since_may_stay():
    with given(_GIVEN) as context:
        large, retired = _size(context, "Large"), _size(context, "Retired", 30, enabled=False)
        admin = _platform_admin(context)

        with then("a disabled or unknown size cannot be allowed"):
            assert_that(_set_allowed(context, admin, [retired.id]).status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(_set_allowed(context, admin, [uuid7()]).status_code, equal_to(status.HTTP_400_BAD_REQUEST))

        with when("Large is allowed and then disabled"):
            _set_allowed(context, admin, [large.id])
            _disable(context, large)

        with then("re-saving the set that still holds it is accepted"):
            assert_that(_set_allowed(context, admin, [large.id]).status_code, equal_to(status.HTTP_200_OK))


@pytest.mark.parametrize("role", [OrganizationRole.OWNER, OrganizationRole.ADMIN, OrganizationRole.MEMBER])
def test_an_organization_cannot_set_its_own_allowed_set(role):
    with given(_GIVEN) as context:
        large = _size(context, "Large")
        token = context.access_token if role is OrganizationRole.OWNER else _member(context, role)[0]

        assert_that(_set_allowed(context, token, [large.id]).status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_an_unknown_organization_is_not_found():
    with given(_GIVEN) as context:
        admin = _platform_admin(context)

        assert_that(
            _set_allowed(context, admin, [], organization_id=uuid7()).status_code,
            equal_to(status.HTTP_404_NOT_FOUND),
        )


# --- what an Organization can choose --------------------------------------------


def test_any_member_reads_what_the_organization_can_choose():
    with given(_GIVEN) as context:
        large, huge, retired = _size(context, "Large"), _size(context, "Huge", 100), _size(context, "Retired", 50)
        member, _ = _member(context, OrganizationRole.MEMBER)

        with then("with nothing allowed, only the default is offered"):
            body = _choosable(context, member).json()
            assert_that(body["can_choose"], equal_to(False))
            assert_that([size["name"] for size in body["sizes"]], contains_exactly("Standard"))

        with when("Large, Huge and Retired are allowed, and Retired is then disabled"):
            _allow(context, large, huge, retired)
            _disable(context, retired)

        with then("the default comes first, then the enabled allowed sizes in catalog order"):
            for token in (member, context.access_token):
                body = _choosable(context, token).json()
                assert_that(body["can_choose"], equal_to(True))
                assert_that([size["name"] for size in body["sizes"]], contains_exactly("Standard", "Large", "Huge"))
                assert_that(body["sizes"][0], has_entries(is_default=True, storage_bytes=1 * GIB))


def test_someone_from_another_organization_cannot_read_the_choice():
    with given(_GIVEN) as context:
        organization = context.organization
        outsider, _ = _member(context, OrganizationRole.OWNER, organization_id=uuid7())
        context.organization = organization

        assert_that(_choosable(context, outsider).status_code, equal_to(status.HTTP_403_FORBIDDEN))


# --- choosing when hiring ------------------------------------------------------


def test_an_owner_hires_on_an_allowed_size_and_choosing_the_default_follows_it():
    with given(_GIVEN) as context:
        large = _size(context, "Large")
        _allow(context, large)

        with when("the Owner hires one Agent on Large and one on the default, named"):
            on_large = _hire(context, context.access_token, agent_storage_size_id=str(large.id))
            on_default = _hire(
                context, context.access_token, name="Default Agent", agent_storage_size_id=str(STANDARD_STORAGE_SIZE_ID)
            )

        with then("the first is on Large; the second stores no choice, so it follows the default"):
            assert_that(on_large.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(on_large.json(), has_entries(agent_storage_size_id=str(large.id)))
            assert_that(
                on_large.json()["agent_storage_size"],
                has_entries(name="Large", storage_bytes=20 * GIB, is_default=False),
            )
            assert_that(on_default.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(on_default.json(), has_entries(agent_storage_size_id=None))
            assert_that(on_default.json()["agent_storage_size"], has_entries(name="Standard", is_default=True))


def test_a_member_hires_only_on_the_default():
    with given(_GIVEN) as context:
        large = _size(context, "Large")
        _allow(context, large)
        member, _ = _member(context, OrganizationRole.MEMBER)

        with then("naming a storage size is refused, even the default"):
            for size_id in (large.id, STANDARD_STORAGE_SIZE_ID):
                response = _hire(context, member, agent_storage_size_id=str(size_id))
                assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))

        with then("naming none hires on the default"):
            response = _hire(context, member)
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(response.json()["agent_storage_size"], has_entries(name="Standard"))


def test_a_size_the_organization_may_not_choose_is_refused_when_hiring():
    with given(_GIVEN) as context:
        not_allowed, disabled = _size(context, "Large"), _size(context, "Retired", 30)
        _allow(context, disabled)
        _disable(context, disabled)

        for size_id in (not_allowed.id, disabled.id, uuid7()):
            response = _hire(context, context.access_token, agent_storage_size_id=str(size_id))
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))


def test_a_size_chosen_on_hire_is_audited_and_the_default_is_not():
    with given(_GIVEN) as context:
        large = _size(context, "Large")
        _allow(context, large)

        with when("the Owner hires one Agent on Large and one naming the default"):
            on_large = _hire(context, context.access_token, agent_storage_size_id=str(large.id)).json()
            _hire(
                context, context.access_token, name="Default Agent", agent_storage_size_id=str(STANDARD_STORAGE_SIZE_ID)
            )

        with then("only the first records the choice, from the default, in its creation's correlation"):
            [event] = _events(context, AGENT_AGENT_STORAGE_SIZE_CHANGED)
            assert_that(
                event.payload,
                has_entries(
                    agent_id=on_large["id"],
                    agent_storage_size_id=str(large.id),
                    agent_storage_size_name="Large",
                    previous_agent_storage_size_id=None,
                    previous_agent_storage_size_name=None,
                    by_platform=False,
                ),
            )
            created = next(
                event for event in _events(context, AGENT_CREATED) if event.payload["agent_id"] == on_large["id"]
            )
            assert_that(event.correlation_id, equal_to(created.correlation_id))


# --- who may change an Agent's storage size --------------------------------------


def _with_agent_role(role_id):
    def persona(context):
        token, membership = _member(context, OrganizationRole.MEMBER)
        there_is_agent_access(membership_id=membership.id, access_role_id=role_id)(context)
        return token

    return persona


def _with_custom_agent_role_that_may_size(context):
    """A Member whose custom Agent role grants the size permission: an Agent-level grant only."""
    role = AgentAccessRole(organization_id=context.organization.id, name=f"CUSTOM-{uuid7().hex}", is_system=False)
    _delegate(context).save(role)
    for permission in (PermissionKey.AGENT_READ, PermissionKey.AGENT_SIZE_MANAGE):
        _delegate(context).save(
            AgentAccessRolePermission(role_id=role.id, permission_id=PERMISSION_ID_BY_KEY[permission])
        )
    return _with_agent_role(role.id)(context)


@pytest.mark.parametrize(
    ("persona", "expected"),
    [
        (lambda context: context.access_token, status.HTTP_200_OK),
        (lambda context: _member(context, OrganizationRole.ADMIN)[0], status.HTTP_200_OK),
        (_with_agent_role(AGENT_OWNER_ROLE_ID), status.HTTP_403_FORBIDDEN),
        (_with_agent_role(AGENT_EDITOR_ROLE_ID), status.HTTP_403_FORBIDDEN),
        (_with_custom_agent_role_that_may_size, status.HTTP_403_FORBIDDEN),
        (lambda context: _member(context, OrganizationRole.MEMBER)[0], status.HTTP_404_NOT_FOUND),
        (_platform_admin, status.HTTP_403_FORBIDDEN),
    ],
    ids=["owner", "admin", "agent-owner", "agent-editor", "agent-role-with-size", "unassigned", "platform-admin"],
)
def test_only_owners_and_admins_change_an_agents_storage_size(persona, expected):
    with given([*_GIVEN, there_is_an_agent()]) as context:
        large = _size(context, "Large")
        _allow(context, large)
        token = persona(context)

        response = _set_size(context, token, large.id)

        assert_that(response.status_code, equal_to(expected))
        stored = _stored_agent(context).agent_storage_size_id
        assert_that(stored, equal_to(large.id if expected == status.HTTP_200_OK else None))


@pytest.mark.parametrize(
    ("persona", "expected"),
    [
        (lambda context: context.access_token, status.HTTP_202_ACCEPTED),
        (lambda context: _member(context, OrganizationRole.ADMIN)[0], status.HTTP_202_ACCEPTED),
        (_with_agent_role(AGENT_OWNER_ROLE_ID), status.HTTP_403_FORBIDDEN),
        (_with_agent_role(AGENT_EDITOR_ROLE_ID), status.HTTP_403_FORBIDDEN),
        (_with_custom_agent_role_that_may_size, status.HTTP_403_FORBIDDEN),
        (lambda context: _member(context, OrganizationRole.MEMBER)[0], status.HTTP_404_NOT_FOUND),
        (_platform_admin, status.HTTP_403_FORBIDDEN),
    ],
    ids=["owner", "admin", "agent-owner", "agent-editor", "agent-role-with-size", "unassigned", "platform-admin"],
)
def test_only_owners_and_admins_finish_an_interrupted_storage_move(persona, expected):
    with given([*_GIVEN, there_is_an_agent()]) as context:
        agent = _stored_agent(context)
        agent.storage_move_step = StorageMoveStep.RESTORING
        agent.storage_move_heartbeat_at = None
        _delegate(context).save(agent)
        resumed: list[UUID] = []
        context.injector.get(StorageMoveService).run = lambda agent_id, *_: resumed.append(agent_id)
        token = persona(context)

        response = context.client.post(
            f"/api/v1/organizations/{context.organization.id}/agents/{context.agent.id}/storage-move/finish",
            headers=_auth(token),
        )

        assert_that(response.status_code, equal_to(expected))
        assert_that(resumed, equal_to([context.agent.id] if expected == status.HTTP_202_ACCEPTED else []))


def test_an_agent_in_another_organization_or_deleted_is_not_found():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        large = _size(context, "Large")
        _allow(context, large)
        home_agent = context.agent

        with when("an Owner of another Organization names this Agent under their own"):
            organization = context.organization
            outsider_org = uuid7()
            outsider, _ = _member(context, OrganizationRole.OWNER, organization_id=outsider_org)
            response = context.client.put(
                f"/api/v1/organizations/{outsider_org}/agents/{home_agent.id}/agent-storage-size",
                json={"agent_storage_size_id": str(large.id)},
                headers=_auth(outsider),
            )
            context.organization = organization

        with then("it is not found"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))

        with when("the Agent is soft-deleted"):
            deleted = _stored_agent(context)
            deleted.deleted_at = datetime.now(UTC)
            _delegate(context).save(deleted)

        with then("its own Owner cannot change it either"):
            assert_that(
                _set_size(context, context.access_token, large.id).status_code, equal_to(status.HTTP_404_NOT_FOUND)
            )


# --- a choice and its audit --------------------------------------------------------


def test_choosing_a_size_records_it_once_and_going_back_follows_the_default():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        large = _size(context, "Large")
        _allow(context, large)
        owner = context.access_token

        with when("the Owner chooses Large"):
            response = _set_size(context, owner, large.id)

        with then("it is stored and recorded once, naming both sizes"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json(), has_entries(agent_storage_size_id=str(large.id)))
            assert_that(response.json()["agent_storage_size"], has_entries(name="Large"))
            [event] = _events(context, AGENT_AGENT_STORAGE_SIZE_CHANGED)
            assert_that(event.event_scope, equal_to(EventScope.ORGANIZATION))
            assert_that(
                event.payload,
                has_entries(
                    agent_id=str(context.agent.id),
                    agent_storage_size_id=str(large.id),
                    agent_storage_size_name="Large",
                    previous_agent_storage_size_id=None,
                ),
            )

        with when("the same size is chosen again"):
            _set_size(context, owner, large.id)

        with then("nothing is recorded"):
            assert_that(_events(context, AGENT_AGENT_STORAGE_SIZE_CHANGED), has_length(1))

        with when("the Owner goes back to the default"):
            back = _set_size(context, owner, None)

        with then("the Agent follows the default again"):
            assert_that(back.status_code, equal_to(status.HTTP_200_OK))
            assert_that(back.json(), has_entries(agent_storage_size_id=None))
            assert_that(back.json()["agent_storage_size"], has_entries(name="Standard"))
            assert_that(
                _events(context, AGENT_AGENT_STORAGE_SIZE_CHANGED)[-1].payload,
                has_entries(agent_storage_size_id=None, previous_agent_storage_size_name="Large"),
            )


# --- a smaller size needs the data moved ------------------------------------------------


def test_a_size_smaller_than_the_agents_volume_is_refused_unless_the_data_moves():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        medium, large = _size(context, "Medium", 10), _size(context, "Large", 20)
        _allow(context, medium, large)
        owner = context.access_token
        _set_size(context, owner, large.id)
        _give_volume(context, 20)

        with then("the Agent reports the volume it has"):
            read = context.client.get(f"{_AGENTS}/{context.agent.id}", headers=_auth(owner)).json()
            assert_that(read, has_entries(provisioned_storage_bytes=20 * GIB))

        with then("a smaller size, the default included, needs the data moved, and nothing changes"):
            for size_id in (medium.id, None):
                response = _set_size(context, owner, size_id)
                assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
                assert_that(
                    response.json()["detail"],
                    has_entries(code="STORAGE_MOVE_REQUIRED", provisioned_storage_bytes=20 * GIB),
                )
            assert_that(_stored_agent(context).agent_storage_size_id, equal_to(large.id))
            assert_that(_events(context, AGENT_AGENT_STORAGE_SIZE_CHANGED), has_length(1))

        with then("an Agent whose volume is no bigger than the size may take it"):
            _give_volume(context, 10)
            assert_that(_set_size(context, owner, medium.id).status_code, equal_to(status.HTTP_200_OK))


def test_a_smaller_size_is_refused_under_the_lock_too():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        medium = _size(context, "Medium", 10)
        _allow(context, medium)
        _give_volume(context, 20)
        repository = context.injector.get(AgentRepository)
        actor = ActorIdentity(type=ActorIdentityType.USER, id=context.user.id)

        with then("writing it, as if the service had checked before the volume grew, is refused"):
            with pytest.raises(AgentStorageSizeTooSmall):
                repository.set_agent_storage_size_with_event(
                    context.agent, medium.id, actor=actor, actor_display="Owner"
                )
            assert_that(_stored_agent(context).agent_storage_size_id, equal_to(None))


# --- withdrawing, disabling and deleting sizes -----------------------------------


def test_withdrawing_or_disabling_a_size_keeps_the_agents_on_it_but_offers_it_no_more():
    with given([*_GIVEN, there_is_an_agent(name="On Large")]) as context:
        large = _size(context, "Large")
        admin = _platform_admin(context)
        _set_allowed(context, admin, [large.id])
        on_large = context.agent
        _set_size(context, context.access_token, large.id)
        there_is_an_agent(name="Another")(context)
        another = context.agent

        with when("the platform withdraws Large"):
            _set_allowed(context, admin, [])

        with then("the Agent stays on it, re-sending it is a no-op, and no other Agent can take it"):
            assert_that(_stored_agent(context, on_large.id).agent_storage_size_id, equal_to(large.id))
            assert_that(
                _set_size(context, context.access_token, large.id, agent_id=on_large.id).status_code,
                equal_to(status.HTTP_200_OK),
            )
            assert_that(
                _set_size(context, context.access_token, large.id, agent_id=another.id).status_code,
                equal_to(status.HTTP_400_BAD_REQUEST),
            )

        with when("it is allowed again but disabled"):
            _set_allowed(context, admin, [large.id])
            _disable(context, large)

        with then("the Agent still reads Large, and nobody can choose it"):
            read = context.client.get(f"{_AGENTS}/{on_large.id}", headers=_auth(context.access_token)).json()
            assert_that(read["agent_storage_size"], has_entries(name="Large"))
            assert_that(
                _set_size(context, context.access_token, large.id, agent_id=another.id).status_code,
                equal_to(status.HTTP_400_BAD_REQUEST),
            )


def test_a_size_any_agent_row_is_on_cannot_be_deleted_even_once_the_agent_is():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        large, unused = _size(context, "Large"), _size(context, "Unused", 30)
        _allow(context, large, unused)
        _set_size(context, context.access_token, large.id)
        admin = _platform_admin(context)

        def delete(size):
            return context.client.delete(f"{_CATALOG}/{size.id}", headers=_auth(admin))

        with then("a size an Agent is on is refused"):
            assert_that(delete(large).status_code, equal_to(status.HTTP_409_CONFLICT))

        with when("the Agent is soft-deleted"):
            agent = _stored_agent(context)
            agent.deleted_at = datetime.now(UTC)
            _delegate(context).save(agent)

        with then("it is still refused, since the row still references it"):
            assert_that(delete(large).status_code, equal_to(status.HTTP_409_CONFLICT))

        with then("a size only Organizations were allowed is deleted, and withdrawn from them"):
            assert_that(delete(unused).status_code, equal_to(status.HTTP_204_NO_CONTENT))
            assert_that(_stored_allowed(context, admin), equal_to([str(large.id)]))


def test_a_size_an_agent_is_moving_to_cannot_be_deleted():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        small = _size(context, "Small", 5)
        agent = _stored_agent(context)
        agent.storage_move_target_size_id = small.id
        agent.storage_move_step = StorageMoveStep.CAPTURING
        _delegate(context).save(agent)
        admin = _platform_admin(context)

        with when("a Platform Administrator deletes the size the Agent's data is moving to"):
            response = context.client.delete(f"{_CATALOG}/{small.id}", headers=_auth(admin))

        with then("it is refused, like a size an Agent is on"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))


def test_a_size_withdrawn_or_disabled_after_the_check_is_refused_under_the_lock():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        withdrawn, disabled = _size(context, "Large"), _size(context, "Retired", 30)
        _allow(context, disabled)
        _disable(context, disabled)
        repository = context.injector.get(AgentRepository)
        actor = ActorIdentity(type=ActorIdentityType.USER, id=context.user.id)

        with then("writing either, as if the service had checked before the change, is refused"):
            for size in (withdrawn, disabled):
                with pytest.raises(AgentStorageSizeUnavailable):
                    repository.set_agent_storage_size_with_event(
                        context.agent, size.id, actor=actor, actor_display="Owner"
                    )
                with pytest.raises(AgentStorageSizeUnavailable):
                    repository.create_with_creator_access(
                        Agent(
                            organization_id=context.organization.id,
                            created_by_user_id=context.user.id,
                            name="Raced",
                            agent_storage_size_id=size.id,
                        ),
                        None,
                        actor=actor,
                        actor_display="Owner",
                    )

        with then("the Agent stays on the default, no Agent was hired, and nothing is recorded"):
            assert_that(_stored_agent(context).agent_storage_size_id, equal_to(None))
            assert_that([agent.name for agent in _delegate(context).find_all(Agent)], is_not(has_item("Raced")))
            assert_that(_events(context, AGENT_AGENT_STORAGE_SIZE_CHANGED), has_length(0))


def test_making_a_size_the_default_keeps_every_choice_an_organization_had():
    with given(_GIVEN) as context:
        large, medium = _size(context, "Large"), _size(context, "Medium", 10)
        admin = _platform_admin(context)
        _set_allowed(context, admin, [large.id])
        home = context.organization
        there_is_an_organization(name="Medium Only", id=uuid7())(context)
        medium_only = context.organization
        there_is_an_organization(name="Cannot Choose", id=uuid7())(context)
        cannot_choose = context.organization
        context.organization = home
        _set_allowed(context, admin, [medium.id], organization_id=medium_only.id)

        with when("the administrator makes Large the default"):
            response = context.client.patch(f"{_CATALOG}/{large.id}", json={"is_default": True}, headers=_auth(admin))

        with then("the Organization allowed Large can still choose both, with Standard now the stored one"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            choosable = _choosable(context, context.access_token).json()
            assert_that([size["name"] for size in choosable["sizes"]], contains_exactly("Large", "Standard"))
            assert_that(_stored_allowed(context, admin, home.id), equal_to([str(STANDARD_STORAGE_SIZE_ID)]))

        with then("the one allowed only Medium keeps Standard beside it, and one that cannot choose still cannot"):
            assert_that(
                _stored_allowed(context, admin, medium_only.id),
                equal_to(sorted([str(STANDARD_STORAGE_SIZE_ID), str(medium.id)])),
            )
            assert_that(_stored_allowed(context, admin, cannot_choose.id), equal_to([]))

        with then("each swap is recorded for its Organization in the default switch's correlation"):
            switch = {message.correlation_id for message in _events(context, PLATFORM_AGENT_STORAGE_SIZE_CHANGED)}
            assert_that(switch, has_length(1))
            swaps = {
                message.organization_id: message
                for message in _events(context, ORGANIZATION_AGENT_STORAGE_SIZES_CHANGED)
                if message.correlation_id in switch
            }
            assert_that(set(swaps), equal_to({home.id, medium_only.id}))
            assert_that(
                swaps[home.id].payload,
                has_entries(
                    agent_storage_size_names=["Standard"],
                    previous_agent_storage_size_names=["Large"],
                ),
            )


def test_the_catalog_counts_the_agents_on_each_size_and_those_following_the_default():
    with given([*_GIVEN, there_is_an_agent(name="On Large")]) as context:
        large = _size(context, "Large")
        _allow(context, large)
        _set_size(context, context.access_token, large.id)
        there_is_an_agent(name="Follows")(context)
        # A Bot shares its parent's volume, so it is no Agent on a size.
        there_is_an_agent(name="Its Bot", parent_agent_id=context.agent.id, bot_slot=1)(context)
        there_is_an_agent(name="Gone")(context)
        gone = _stored_agent(context)
        gone.deleted_at = datetime.now(UTC)
        _delegate(context).save(gone)
        admin = _platform_admin(context)

        def counts(**params):
            sizes = context.client.get(_CATALOG, params=params, headers=_auth(admin)).json()
            return {size["name"]: (size["agent_count"], size["following_agent_count"]) for size in sizes}

        with then("live Agents count: one stored on Large, one following Standard"):
            assert_that(counts(), has_entries(Large=(1, 0), Standard=(0, 1)))

        with then("scoped to another Organization, there are none; to this one, they are its own"):
            assert_that(counts(organization_id=str(uuid7())), has_entries(Large=(0, 0), Standard=(0, 0)))
            assert_that(
                counts(organization_id=str(context.organization.id)), has_entries(Large=(1, 0), Standard=(0, 1))
            )


# --- whether the storage holds Agents to their size ------------------------------


@pytest.mark.parametrize(("setting", "enforced"), [(None, False), ("false", False), ("true", True)])
def test_both_reads_say_whether_storage_holds_agents_to_their_size(setting, enforced):
    env = [set_env_variable({"STORAGE_ENFORCES_SIZE": setting})] if setting is not None else []
    with given([*env, *_GIVEN]) as context:
        admin = _platform_admin(context)

        assert_that(_choosable(context, context.access_token).json(), has_entries(sizes_enforced=enforced))
        platform = context.client.get(f"{_CATALOG}/enforcement", headers=_auth(admin))
        assert_that(platform.status_code, equal_to(status.HTTP_200_OK))
        assert_that(platform.json(), equal_to({"sizes_enforced": enforced}))
        assert_that(
            context.client.get(f"{_CATALOG}/enforcement", headers=_auth(context.access_token)).status_code,
            equal_to(status.HTTP_403_FORBIDDEN),
        )
