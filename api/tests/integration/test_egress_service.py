from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import uuid7

import pytest
from sqlmodel import Session, select

from api.domains.agents.models import AgentStatus
from api.domains.auth.exceptions import ForbiddenException
from api.domains.auth.models import CurrentUserContext
from api.domains.egress import service as egress_service
from api.domains.egress.models import EgressOutcome, EgressRoute, NetworkAccessMode, NetworkAccessUpdate
from api.domains.egress.repository import EgressRepository
from api.domains.egress.service import EgressService
from api.domains.events import OutboxMessage
from api.domains.events.catalog import ORGANIZATION_NETWORK_ACCESS_CHANGED
from api.domains.integrations.repository import IntegrationRepository
from api.domains.rbac.catalog import OrganizationRole
from api.domains.users.models import User
from api.domains.users.organization_users.models import OrganizationUser
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.tests.core.givenpy import given
from api.tests.core.modules import prepare_injector, set_env_variable
from api.tests.steps.agent import (
    TEST_ENCRYPTION_KEY,
    MockK8sModule,
    MockLiteLLMModule,
    there_is_an_agent,
    there_is_an_agent_in_another_org,
)
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.organization import there_is_an_organization

WATCH = NetworkAccessUpdate(mode=NetworkAccessMode.WATCH)

_GIVEN = [
    set_env_variable({"AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY}),
    prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
    database_repo_is_ready(),
    database_is_clean(),
    there_is_an_organization(),
    there_is_an_agent(status=AgentStatus.RUNNING),
]


def _caller(context, role: OrganizationRole = OrganizationRole.OWNER) -> CurrentUserContext:
    user = User(id=uuid7(), email="olivia@example.com", full_name="Olivia Owner", hashed_password="unused")
    membership = OrganizationUser(id=uuid7(), organization_id=context.organization.id, user_id=user.id, role=role)
    return CurrentUserContext(
        user=user,
        organization_ids=[context.organization.id],
        user_organization_map={context.organization.id: membership},
        current_user_organization=membership,
    )


def _service(context) -> EgressService:
    return context.injector.get(EgressService)


def _record(context, host: str, *, agent=None, at: datetime | None = None) -> None:
    agent = agent or context.agent
    context.injector.get(EgressRepository).record_destination(
        agent.id,
        agent.organization_id,
        host,
        route=EgressRoute.PROXY,
        outcome=EgressOutcome.ALLOWED,
        at=at or datetime.now(UTC),
    )


@pytest.mark.parametrize("role", [OrganizationRole.OWNER, OrganizationRole.ADMIN])
def test_owners_and_admins_change_the_mode_and_see_which_agents_to_restart(role):
    with given(_GIVEN) as context:
        context.injector.get(IntegrationRepository).begin(context.agent.id, {})
        caller = _caller(context, role)
        before = _service(context).get_network_access(context.organization.id, caller)

        after = _service(context).update_network_access(context.organization.id, WATCH, caller)

        assert (before.mode, before.can_manage, before.agents_to_restart) == (NetworkAccessMode.OFF, True, [])
        assert after.mode == NetworkAccessMode.WATCH
        assert [agent.id for agent in after.agents_to_restart] == [context.agent.id]
        with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
            event = session.exec(
                select(OutboxMessage).where(OutboxMessage.event_name == ORGANIZATION_NETWORK_ACCESS_CHANGED)
            ).one()
        assert event.payload["actor_display"] == "Olivia Owner"
        assert event.payload["subject_display"] == context.organization.name


def test_a_member_can_neither_read_nor_change_network_access():
    with given(_GIVEN) as context:
        service, organization_id = _service(context), context.organization.id
        member = _caller(context, OrganizationRole.MEMBER)

        for call in (
            lambda: service.get_network_access(organization_id, member),
            lambda: service.update_network_access(organization_id, WATCH, member),
            lambda: service.list_destinations(organization_id, member),
        ):
            with pytest.raises(ForbiddenException):
                call()

        assert context.injector.get(EgressRepository).mode(organization_id) == NetworkAccessMode.OFF


def test_an_owner_cannot_reach_another_organization():
    with given([*_GIVEN, there_is_an_agent_in_another_org()]) as context:
        service, other_id = _service(context), context.other_org_agent.organization_id
        owner = _caller(context)

        for call in (
            lambda: service.get_network_access(other_id, owner),
            lambda: service.update_network_access(other_id, WATCH, owner),
            lambda: service.list_destinations(other_id, owner),
        ):
            with pytest.raises(ForbiddenException):
                call()

        assert context.injector.get(EgressRepository).mode(other_id) == NetworkAccessMode.OFF


def test_destinations_cover_the_last_30_days():
    with given(_GIVEN) as context:
        _record(context, "api.github.com")
        _record(context, "old.example.com", at=datetime.now(UTC) - timedelta(days=31))

        destinations = _service(context).list_destinations(context.organization.id, _caller(context))

        assert [(item.host, item.agent_name) for item in destinations.items] == [("api.github.com", context.agent.name)]
        assert not destinations.truncated


def test_a_list_that_is_too_long_says_so():
    with given(_GIVEN) as context:
        now = datetime.now(UTC)
        _record(context, "newer.example.com", at=now)
        _record(context, "older.example.com", at=now - timedelta(minutes=5))

        with patch.object(egress_service, "MAX_DESTINATIONS", 1):
            destinations = _service(context).list_destinations(context.organization.id, _caller(context))

        assert [item.host for item in destinations.items] == ["newer.example.com"]
        assert destinations.truncated
