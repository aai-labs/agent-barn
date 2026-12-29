from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid7

import pytest
from hamcrest import assert_that, calling, contains_exactly, empty, equal_to, has_properties, none, not_none, raises
from sqlalchemy.exc import IntegrityError

from api.domains.agents.models import AgentStatus
from api.domains.agents.repository import AgentRepository
from api.domains.egress.models import EgressOutcome, EgressRoute, NetworkAccessMode
from api.domains.egress.repository import EgressRepository
from api.domains.integrations.repository import IntegrationRepository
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

NOON = datetime(2026, 12, 29, 12, 10, tzinfo=UTC)
LONG_AGO = NOON - timedelta(days=30)

_GIVEN = [
    set_env_variable({"AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY}),
    prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
    database_repo_is_ready(),
    database_is_clean(),
    there_is_an_organization(),
]


def _start(context, agent, mode: NetworkAccessMode | None) -> str:
    runtime = context.injector.get(IntegrationRepository).begin(agent.id, {})
    token_hash = uuid7().hex
    if mode is not None:
        context.injector.get(EgressRepository).set_token(
            agent.id, agent.organization_id, token_hash, runtime.generation, mode
        )
    return token_hash


def _record(context, host="api.github.com", *, agent=None, organization_id: UUID | None = None, **changes) -> None:
    agent = agent or context.agent
    values = {"route": EgressRoute.PROXY, "outcome": EgressOutcome.ALLOWED, "at": NOON} | changes
    context.injector.get(EgressRepository).record_destination(
        agent.id, organization_id or agent.organization_id, host, **values
    )


def test_the_mode_is_off_until_set_and_belongs_to_one_organization():
    with given([*_GIVEN, there_is_an_agent_in_another_org()]) as context:
        repository = context.injector.get(EgressRepository)
        organization_id = context.organization.id
        assert_that(repository.mode(organization_id), equal_to(NetworkAccessMode.OFF))

        assert_that(repository.set_mode(organization_id, NetworkAccessMode.WATCH), equal_to(NetworkAccessMode.OFF))
        assert_that(repository.mode(organization_id), equal_to(NetworkAccessMode.WATCH))
        assert_that(repository.mode(context.other_org_agent.organization_id), equal_to(NetworkAccessMode.OFF))

        assert_that(repository.set_mode(organization_id, NetworkAccessMode.OFF), equal_to(NetworkAccessMode.WATCH))
        assert_that(repository.mode(organization_id), equal_to(NetworkAccessMode.OFF))


@pytest.mark.parametrize("state", ["preparing", "provisioned", "ready", "stopping"])
def test_a_token_identifies_its_agent_from_start_to_stop(state):
    with given([*_GIVEN, there_is_an_agent()]) as context:
        token_hash = _start(context, context.agent, NetworkAccessMode.WATCH)
        context.injector.get(IntegrationRepository).set_state(context.agent.id, state)

        assert_that(
            context.injector.get(EgressRepository).authorize_token(token_hash),
            has_properties(
                agent_id=context.agent.id,
                organization_id=context.organization.id,
                mode=NetworkAccessMode.WATCH.value,
            ),
        )


@pytest.mark.parametrize("state", ["stopped", "failed"])
def test_a_stopped_or_failed_agents_token_is_refused(state):
    with given([*_GIVEN, there_is_an_agent()]) as context:
        token_hash = _start(context, context.agent, NetworkAccessMode.WATCH)
        context.injector.get(IntegrationRepository).set_state(context.agent.id, state)

        assert_that(context.injector.get(EgressRepository).authorize_token(token_hash), none())


def test_an_unknown_or_replaced_token_is_refused():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        repository = context.injector.get(EgressRepository)
        first = _start(context, context.agent, NetworkAccessMode.WATCH)
        second = _start(context, context.agent, NetworkAccessMode.WATCH)

        assert_that(repository.authorize_token("unknown"), none())
        assert_that(repository.authorize_token(first), none())
        assert_that(repository.authorize_token(second), not_none())

        _start(context, context.agent, None)
        assert_that(repository.authorize_token(second), none())


def test_a_deleted_agents_token_is_refused():
    with given([*_GIVEN, there_is_an_agent(deleted=True)]) as context:
        token_hash = _start(context, context.agent, NetworkAccessMode.WATCH)

        assert_that(context.injector.get(EgressRepository).authorize_token(token_hash), none())


def test_only_running_agents_started_in_another_mode_need_a_restart():
    with given([*_GIVEN, there_is_an_agent_in_another_org()]) as context:
        repository = context.injector.get(EgressRepository)
        agents = {}
        for name, status, mode in (
            ("Before the feature", AgentStatus.RUNNING, "never"),
            ("Started off", AgentStatus.RUNNING, None),
            ("Started watched", AgentStatus.RUNNING, NetworkAccessMode.WATCH),
            ("Stopped", AgentStatus.STOPPED, None),
        ):
            there_is_an_agent(name=name, status=status)(context)
            agents[name] = context.agent
            if mode != "never":
                _start(context, context.agent, mode)
        parent = agents["Started off"]
        there_is_an_agent(name="Bot", status=AgentStatus.RUNNING, parent_agent_id=parent.id, bot_slot=1)(context)
        other = context.other_org_agent
        other.status = AgentStatus.RUNNING
        context.injector.get(AgentRepository).save(other)

        def names() -> list[str]:
            return [agent.name for agent in repository.agents_to_restart(context.organization.id)]

        assert_that(names(), equal_to(["Started watched"]))
        repository.set_mode(context.organization.id, NetworkAccessMode.WATCH)
        assert_that(names(), equal_to(["Before the feature", "Started off"]))

        _start(context, agents["Started watched"], None)
        assert_that(names(), equal_to(["Before the feature", "Started off", "Started watched"]))


def test_connections_are_counted_per_hour_and_summed_per_host():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        repository = context.injector.get(EgressRepository)
        _record(context, "API.GitHub.com.", at=NOON + timedelta(minutes=5))
        _record(context, at=NOON)
        _record(context, at=NOON + timedelta(hours=2))
        _record(context, outcome=EgressOutcome.REFUSED, at=NOON + timedelta(hours=1))
        _record(context, provider="github", route=EgressRoute.GATEWAY, at=NOON - timedelta(hours=1))

        assert_that(
            repository.destinations(context.organization.id, since=LONG_AGO, limit=10),
            contains_exactly(
                has_properties(
                    agent_id=context.agent.id,
                    agent_name="Test Agent",
                    host="api.github.com",
                    provider=None,
                    route=EgressRoute.PROXY,
                    outcome=EgressOutcome.ALLOWED,
                    connections=3,
                    first_seen_at=NOON,
                    last_seen_at=NOON + timedelta(hours=2),
                ),
                has_properties(outcome=EgressOutcome.REFUSED, connections=1),
                has_properties(provider="github", route=EgressRoute.GATEWAY, connections=1),
            ),
        )


def test_destinations_stay_inside_their_organization():
    with given([*_GIVEN, there_is_an_agent_in_another_org(), there_is_an_agent()]) as context:
        repository = context.injector.get(EgressRepository)
        _record(context, "other.example.com", agent=context.other_org_agent)

        assert_that(repository.destinations(context.organization.id, since=LONG_AGO, limit=10), empty())
        assert_that(
            calling(_record).with_args(context, agent=context.other_org_agent, organization_id=context.organization.id),
            raises(IntegrityError),
        )


def test_destinations_are_limited_by_age_and_number():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        repository = context.injector.get(EgressRepository)
        for days, host in enumerate(("today.example.com", "yesterday.example.com", "earlier.example.com")):
            _record(context, host, at=NOON - timedelta(days=days))

        def hosts(since: datetime, limit: int) -> list[str]:
            return [row.host for row in repository.destinations(context.organization.id, since=since, limit=limit)]

        assert_that(hosts(NOON - timedelta(days=1), 10), equal_to(["today.example.com", "yesterday.example.com"]))
        assert_that(hosts(LONG_AGO, 1), equal_to(["today.example.com"]))
