"""Idle autostop: running Agents nobody uses are stopped, under rules an Organization sets.

The contract under test:

- a running Agent with no Conversation Message and no model call since it started is
  stopped once its Organization's idle window has passed, and the stop is audited as
  `agent.stopped` by the `idle-autostop` system actor;
- a message either way, or a model call, inside the window keeps it running, and so does
  a start inside the window;
- the policy is the Organization's own choice where it made one, else the platform's
  (saved by a Platform Administrator, else `AGENT_IDLE_AUTOSTOP_ENABLED` /
  `AGENT_IDLE_AUTOSTOP_DAYS`);
- while the platform has it on, its window is the most an Organization gets: an Organization
  cannot turn it off or choose a longer one, and a longer choice made before is held to it;
- an Agent another lifecycle operation holds is left for the next sweep;
- Owners and Admins read and change the policy through Agent Settings, audited like the
  other settings;
- anyone who may read an Agent's activity can read when it would be stopped if nobody uses it.
"""

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

from fastapi import status
from hamcrest import assert_that, equal_to, has_entries, has_length, is_, none
from sqlmodel import Session

from api.domains.agent_settings.models import PlatformIdleAutostopSettings
from api.domains.agents.idle_autostop import IDLE_AUTOSTOP_ACTOR, IdleAutostopService, IdleAutostopSummary
from api.domains.agents.models import Agent, AgentStatus
from api.domains.agents.repository import AgentRepository
from api.domains.agents.service import AgentService
from api.domains.conversations.models import MessageDirection
from api.domains.events.catalog import ORGANIZATION_AGENT_SETTINGS_CHANGED
from api.domains.users.organization_users.models import OrganizationRole
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.tests.core.givenpy import given, then, when
from api.tests.core.modules import set_env_variable
from api.tests.integration.test_agent_settings import _SETTINGS, _auth, _given, _start
from api.tests.integration.test_file_sync_status import _custom_access_without_activity
from api.tests.integration.test_spend_limits import events_named
from api.tests.steps.agent import there_is_an_agent
from api.tests.steps.agent_memory import signed_in_as
from api.tests.steps.conversation import there_is_a_recorded_message
from api.tests.steps.cost import cost_records_are_clean, there_are_cost_records

STOPPED = "agent.stopped"
WEEK = timedelta(days=7)
PLATFORM_OFF = {"AGENT_IDLE_AUTOSTOP_ENABLED": "false"}


def the_platform_idle_autostop(enabled: bool, max_idle_days: int):
    """As after a Platform Administrator saved it."""

    def step(context):
        with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
            session.merge(
                PlatformIdleAutostopSettings(
                    id=1, enabled=enabled, max_idle_days=max_idle_days, updated_at=datetime.now(UTC)
                )
            )
            session.commit()

    return step


def _running(extra_env: dict[str, str] | None = None):
    steps = [*_given(allowed_models=["openrouter/*"]), there_is_an_agent(model=""), cost_records_are_clean()]
    if extra_env:
        steps.insert(0, set_env_variable(extra_env))
    return steps


def _started(context) -> datetime:
    assert_that(_start(context).status_code, equal_to(status.HTTP_200_OK))
    started_at = _stored(context).started_at
    assert started_at is not None, "a start records when it started"
    return started_at


def _stored(context) -> Agent:
    agent = context.injector.get(AgentRepository).get_by_id(context.agent.id)
    assert agent is not None
    return agent


def _sweep(context, at: datetime) -> IdleAutostopSummary:
    return context.injector.get(IdleAutostopService).run(now=at)


def _put(context, **settings):
    return context.client.put(_SETTINGS, json=settings, headers=_auth(context))


# --- the sweep -------------------------------------------------------------------------


def test_a_running_agent_nobody_used_for_its_window_is_stopped_and_audited():
    with given(_running()) as context:
        started_at = _started(context)

        with when("the sweep runs a week after it started"):
            summary = _sweep(context, started_at + WEEK)

        with then("it is stopped, with nothing left recorded as running"):
            assert_that(summary.stopped, equal_to(1))
            agent = _stored(context)
            assert_that(agent.status, equal_to(AgentStatus.STOPPED))
            assert_that(agent.started_at, none())

        with then("the stop is audited as the idle autostop's"):
            (event,) = events_named(context, STOPPED)
            assert_that(event.actor, has_entries(type="SYSTEM", id="idle-autostop"))
            assert_that(event.payload, has_entries(agent_id=str(context.agent.id), new_status="STOPPED", idle_days=7))


def test_an_agent_inside_its_window_keeps_running():
    with given(_running()) as context:
        started_at = _started(context)

        summary = _sweep(context, started_at + WEEK - timedelta(minutes=1))

        assert_that(summary.stopped, equal_to(0))
        assert_that(_stored(context).status, equal_to(AgentStatus.RUNNING))


def test_a_message_inside_the_window_keeps_it_running():
    with given(_running()) as context:
        started_at = _started(context)
        later = started_at + timedelta(days=30)
        there_is_a_recorded_message(occurred_at=later - timedelta(hours=1))(context)

        _sweep(context, later)

        assert_that(_stored(context).status, equal_to(AgentStatus.RUNNING))


def test_an_outbound_message_counts_as_use_too():
    with given(_running()) as context:
        started_at = _started(context)
        later = started_at + timedelta(days=30)
        there_is_a_recorded_message(occurred_at=later - timedelta(hours=1), direction=MessageDirection.OUTBOUND)(
            context
        )

        _sweep(context, later)

        assert_that(_stored(context).status, equal_to(AgentStatus.RUNNING))


def test_a_model_call_inside_the_window_keeps_it_running():
    """An Agent working only on schedules or webhooks writes no message but does call its model."""
    with given(_running()) as context:
        started_at = _started(context)
        later = started_at + timedelta(days=30)
        there_are_cost_records(occurred_at=later - timedelta(hours=1))(context)

        _sweep(context, later)

        assert_that(_stored(context).status, equal_to(AgentStatus.RUNNING))


def test_a_message_older_than_the_window_does_not_keep_it_running():
    with given(_running()) as context:
        started_at = _started(context)
        later = started_at + timedelta(days=30)
        there_is_a_recorded_message(occurred_at=later - WEEK - timedelta(hours=1))(context)

        _sweep(context, later)

        assert_that(_stored(context).status, equal_to(AgentStatus.STOPPED))


def test_an_organization_that_turned_autostop_off_keeps_its_agents_running():
    with given(_running()) as context:
        the_platform_idle_autostop(enabled=False, max_idle_days=7)(context)
        assert_that(_put(context, idle_autostop_enabled=False).status_code, equal_to(status.HTTP_200_OK))
        started_at = _started(context)

        summary = _sweep(context, started_at + timedelta(days=365))

        assert_that(summary.checked, equal_to(0))
        assert_that(_stored(context).status, equal_to(AgentStatus.RUNNING))


def test_an_organizations_own_window_replaces_the_platforms():
    with given(_running()) as context:
        assert_that(_put(context, idle_autostop_days=1).status_code, equal_to(status.HTTP_200_OK))
        started_at = _started(context)

        _sweep(context, started_at + timedelta(hours=25))

        assert_that(_stored(context).status, equal_to(AgentStatus.STOPPED))


def test_the_platform_switch_applies_where_the_organization_has_not_chosen():
    with given(_running(PLATFORM_OFF)) as context:
        started_at = _started(context)

        _sweep(context, started_at + timedelta(days=365))

        assert_that(_stored(context).status, equal_to(AgentStatus.RUNNING))


def test_an_organization_can_turn_autostop_on_where_the_platform_has_it_off():
    with given(_running({"AGENT_IDLE_AUTOSTOP_ENABLED": "false", "AGENT_IDLE_AUTOSTOP_DAYS": "2"})) as context:
        assert_that(_put(context, idle_autostop_enabled=True).status_code, equal_to(status.HTTP_200_OK))
        started_at = _started(context)

        _sweep(context, started_at + timedelta(hours=49))

        assert_that(_stored(context).status, equal_to(AgentStatus.STOPPED))


def test_an_agent_held_by_another_lifecycle_operation_is_left_for_the_next_sweep(monkeypatch):
    with given(_running()) as context:
        started_at = _started(context)

        @contextmanager
        def busy(agent_id):
            yield False

        monkeypatch.setattr(context.injector.get(AgentRepository), "lifecycle_lock", busy)

        summary = _sweep(context, started_at + timedelta(days=30))

        assert_that(summary.busy, equal_to(1))
        assert_that(_stored(context).status, equal_to(AgentStatus.RUNNING))


def test_a_running_agent_whose_start_is_not_recorded_is_left_alone():
    """Agents that started before `started_at` existed are given one by the migration; one
    still without it is never stopped on a guess."""
    with given(_running()) as context:
        _started(context)
        agent = _stored(context)
        agent.started_at = None
        context.injector.get(PostgresRepositoryDelegate).save(agent)

        _sweep(context, datetime.now(UTC) + timedelta(days=365))

        assert_that(_stored(context).status, equal_to(AgentStatus.RUNNING))


def _a_running_bot(context, started_at: datetime) -> Agent:
    """A Bot of `context.agent`, running in its pod since `started_at`; `context.agent` stays the parent."""
    parent = context.agent
    there_is_an_agent(name="Bot", status=AgentStatus.RUNNING, parent_agent_id=parent.id, bot_slot=1)(context)
    bot = context.agent
    context.agent = parent
    bot.started_at = started_at
    context.injector.get(PostgresRepositoryDelegate).save(bot)
    return bot


def test_a_bots_use_keeps_its_parent_running():
    """A parent's Bots run in its pod and stop with it, so their use is the parent's."""
    with given(_running()) as context:
        started_at = _started(context)
        bot = _a_running_bot(context, started_at)
        later = started_at + timedelta(days=30)
        there_are_cost_records(occurred_at=later - timedelta(hours=1), agent_id=bot.id)(context)

        _sweep(context, later)

        assert_that(_stored(context).status, equal_to(AgentStatus.RUNNING))


def test_a_bot_is_never_swept_itself():
    with given(_running()) as context:
        bot = _a_running_bot(context, datetime.now(UTC) - timedelta(days=60))

        summary = _sweep(context, datetime.now(UTC) + timedelta(days=365))

        assert_that(summary.checked, equal_to(0))
        assert_that(context.injector.get(AgentRepository).get_by_id(bot.id).status, equal_to(AgentStatus.RUNNING))
        assert_that(events_named(context, STOPPED), has_length(0))


def test_an_agent_with_a_managed_update_in_flight_is_left_running():
    with given(_running()) as context:
        started_at = _started(context)
        agent = _stored(context)
        agent.managed_update_heartbeat_at = datetime.now(UTC)
        context.injector.get(PostgresRepositoryDelegate).save(agent)

        summary = _sweep(context, started_at + timedelta(days=30))

        assert_that(summary.stopped, equal_to(0))
        assert_that(_stored(context).status, equal_to(AgentStatus.RUNNING))


def test_a_held_agent_is_left_to_the_held_sweep():
    """Suspended or quarantined Agents are stopped by `stop_running_held`, audited as held, not idle."""
    with given(_running()) as context:
        started_at = _started(context)
        agent = _stored(context)
        agent.suspended_at = datetime.now(UTC)
        context.injector.get(PostgresRepositoryDelegate).save(agent)

        summary = _sweep(context, started_at + timedelta(days=30))

        assert_that(summary.checked, equal_to(0))
        assert_that(events_named(context, STOPPED), has_length(0))


def test_an_agent_held_after_the_sweep_chose_it_is_not_stopped_as_idle():
    with given(_running()) as context:
        _started(context)
        agents = context.injector.get(AgentService)
        held_meanwhile = context.injector.get(AgentRepository).get_by_id(context.agent.id)
        assert held_meanwhile is not None
        held_meanwhile.suspended_at = datetime.now(UTC)
        context.injector.get(PostgresRepositoryDelegate).save(held_meanwhile)

        stopped = agents.stop_if_idle(context.agent.id, IDLE_AUTOSTOP_ACTOR, 7, lambda agent: True)

        assert_that(stopped, is_(False))
        assert_that(_stored(context).status, equal_to(AgentStatus.RUNNING))


def test_a_stopped_agent_is_not_touched():
    with given(_running()) as context:
        summary = _sweep(context, datetime.now(UTC) + timedelta(days=365))

        assert_that(summary.checked, equal_to(0))
        assert_that(events_named(context, STOPPED), has_length(0))


def test_a_saved_platform_setting_replaces_the_config():
    with given(_running()) as context:
        the_platform_idle_autostop(enabled=True, max_idle_days=2)(context)
        started_at = _started(context)

        _sweep(context, started_at + timedelta(hours=49))

        assert_that(_stored(context).status, equal_to(AgentStatus.STOPPED))


def test_a_longer_organization_window_is_held_to_the_platforms_once_it_is_lowered():
    with given(_running()) as context:
        with when("the Organization chose 30 days, then the platform lowered its window to 2"):
            the_platform_idle_autostop(enabled=True, max_idle_days=30)(context)
            assert_that(_put(context, idle_autostop_days=30).status_code, equal_to(status.HTTP_200_OK))
            the_platform_idle_autostop(enabled=True, max_idle_days=2)(context)
            started_at = _started(context)
            summary = _sweep(context, started_at + timedelta(hours=49))

        with then("its Agents are stopped after 2, and its choice is kept for if the platform raises it"):
            assert_that(summary.stopped, equal_to(1))
            assert_that(
                context.client.get(_SETTINGS, headers=_auth(context)).json(),
                has_entries(idle_autostop_days=30, effective_idle_autostop_days=2, platform_idle_autostop_days=2),
            )


def test_an_organization_that_turned_it_off_is_stopped_once_the_platform_turns_it_on():
    with given(_running()) as context:
        the_platform_idle_autostop(enabled=False, max_idle_days=7)(context)
        assert_that(_put(context, idle_autostop_enabled=False).status_code, equal_to(status.HTTP_200_OK))
        the_platform_idle_autostop(enabled=True, max_idle_days=7)(context)
        started_at = _started(context)

        _sweep(context, started_at + WEEK)

        assert_that(_stored(context).status, equal_to(AgentStatus.STOPPED))


# --- the settings ----------------------------------------------------------------------


def test_a_new_organization_follows_the_platform_policy():
    with given(_running({"AGENT_IDLE_AUTOSTOP_DAYS": "3"})) as context:
        body = context.client.get(_SETTINGS, headers=_auth(context)).json()

        assert_that(
            body,
            has_entries(
                idle_autostop_enabled=None,
                idle_autostop_days=None,
                effective_idle_autostop_enabled=True,
                effective_idle_autostop_days=3,
                platform_idle_autostop_enabled=True,
                platform_idle_autostop_days=3,
            ),
        )


def test_an_owner_sets_and_clears_the_organizations_policy():
    with given(_running(PLATFORM_OFF)) as context:
        with when("the owner turns autostop off and picks one day"):
            response = _put(context, idle_autostop_enabled=False, idle_autostop_days=1)

        with then("both are the Organization's own and in effect"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
            assert_that(
                response.json(),
                has_entries(
                    idle_autostop_enabled=False,
                    idle_autostop_days=1,
                    effective_idle_autostop_enabled=False,
                    effective_idle_autostop_days=1,
                ),
            )

        with when("the owner clears both"):
            response = _put(context, idle_autostop_enabled=None, idle_autostop_days=None)

        with then("the Organization follows the platform again"):
            assert_that(
                response.json(),
                has_entries(
                    idle_autostop_enabled=None,
                    idle_autostop_days=None,
                    effective_idle_autostop_enabled=False,
                    effective_idle_autostop_days=7,
                ),
            )


def test_each_policy_change_is_audited_once_with_its_values():
    with given(_running(PLATFORM_OFF)) as context:
        _put(context, idle_autostop_enabled=False, idle_autostop_days=1)
        _put(context, idle_autostop_enabled=False, idle_autostop_days=1)

        events = events_named(context, ORGANIZATION_AGENT_SETTINGS_CHANGED)
        changes = {event.payload["setting"]: event.payload for event in events}

        assert_that(events, has_length(2))
        assert_that(changes["idle_autostop_enabled"], has_entries(previous=None, current=False))
        assert_that(changes["idle_autostop_days"], has_entries(previous=None, current=1))
        assert_that(changes["idle_autostop_enabled"]["inheriting_agent_count"], equal_to(1))


def test_a_window_outside_its_bounds_is_refused():
    with given(_running()) as context:
        for days in (0, 91):
            response = _put(context, idle_autostop_days=days)

            assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT), response.text)
        assert_that(
            context.client.get(_SETTINGS, headers=_auth(context)).json()["idle_autostop_days"],
            is_(none()),
        )


def test_while_the_platform_has_it_on_an_organization_cannot_turn_it_off():
    with given(_running()) as context:
        response = _put(context, idle_autostop_enabled=False, idle_autostop_days=1)

        assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST), response.text)
        assert_that(
            response.json()["detail"],
            equal_to("The platform stops idle Agents for every organization, so it can't be turned off here."),
        )
        assert_that(
            context.client.get(_SETTINGS, headers=_auth(context)).json(),
            has_entries(idle_autostop_enabled=None, idle_autostop_days=None),
        )
        assert_that(events_named(context, ORGANIZATION_AGENT_SETTINGS_CHANGED), has_length(0))


def test_while_the_platform_has_it_on_a_longer_window_is_refused_and_a_shorter_one_kept():
    with given(_running()) as context:
        the_platform_idle_autostop(enabled=True, max_idle_days=10)(context)

        longer = _put(context, idle_autostop_days=11)
        shorter = _put(context, idle_autostop_days=3)

        assert_that(longer.status_code, equal_to(status.HTTP_400_BAD_REQUEST), longer.text)
        assert_that(
            longer.json()["detail"],
            equal_to("The platform stops idle Agents after 10 days at most. Choose 10 days or fewer."),
        )
        assert_that(shorter.status_code, equal_to(status.HTTP_200_OK), shorter.text)
        assert_that(shorter.json(), has_entries(idle_autostop_days=3, effective_idle_autostop_days=3))


def test_while_the_platform_has_it_off_any_window_may_be_chosen():
    with given(_running()) as context:
        the_platform_idle_autostop(enabled=False, max_idle_days=10)(context)

        response = _put(context, idle_autostop_enabled=True, idle_autostop_days=60)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        assert_that(
            response.json(),
            has_entries(
                effective_idle_autostop_enabled=True,
                effective_idle_autostop_days=60,
                platform_idle_autostop_enabled=False,
                platform_idle_autostop_days=10,
            ),
        )


# --- the forecast ----------------------------------------------------------------------


def _forecast(context):
    return context.client.get(
        f"/api/v1/organizations/{context.organization.id}/agents/{context.agent.id}/idle-autostop",
        headers=_auth(context),
    )


def test_a_running_agent_nobody_used_stops_a_window_after_its_start():
    with given(_running()) as context:
        started_at = _started(context)

        response = _forecast(context)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        body = response.json()
        assert_that(body, has_entries(enabled=True, idle_days=7))
        assert_that(datetime.fromisoformat(body["last_used_at"]), equal_to(started_at))
        assert_that(datetime.fromisoformat(body["stops_after"]), equal_to(started_at + WEEK))


def test_use_moves_the_stop_as_the_sweep_would():
    with given(_running()) as context:
        started_at = _started(context)
        used_at = started_at + timedelta(days=3)
        there_are_cost_records(occurred_at=used_at)(context)

        body = _forecast(context).json()

        assert_that(datetime.fromisoformat(body["stops_after"]), equal_to(used_at + WEEK))
        with when("the sweep runs a minute before that"):
            _sweep(context, used_at + WEEK - timedelta(minutes=1))
        with then("it keeps running, and stops at it"):
            assert_that(_stored(context).status, equal_to(AgentStatus.RUNNING))
            _sweep(context, used_at + WEEK)
            assert_that(_stored(context).status, equal_to(AgentStatus.STOPPED))


def test_a_stopped_agent_has_no_stop_ahead():
    with given(_running()) as context:
        body = _forecast(context).json()

        assert_that(body, has_entries(enabled=True, last_used_at=none(), stops_after=none()))


def test_where_autostop_is_off_there_is_no_stop_ahead():
    with given(_running(PLATFORM_OFF)) as context:
        _started(context)

        body = _forecast(context).json()

        assert_that(body, has_entries(enabled=False, stops_after=none()))


def test_a_held_agent_has_no_stop_ahead():
    with given(_running()) as context:
        _started(context)
        agent = _stored(context)
        agent.quarantined_at = datetime.now(UTC)
        context.injector.get(PostgresRepositoryDelegate).save(agent)

        assert_that(_forecast(context).json(), has_entries(enabled=True, stops_after=none()))


def test_a_bot_has_no_stop_ahead_of_its_own():
    with given(_running()) as context:
        context.agent = _a_running_bot(context, datetime.now(UTC))

        assert_that(_forecast(context).json(), has_entries(enabled=True, stops_after=none()))


def test_it_needs_activity_read_on_the_agent():
    with given(_running()) as context:
        _started(context)
        signed_in_as(OrganizationRole.MEMBER)(context)
        _custom_access_without_activity(context)

        assert_that(_forecast(context).status_code, equal_to(status.HTTP_403_FORBIDDEN))
