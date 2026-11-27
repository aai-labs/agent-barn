"""Quarantining an Agent for critical unusual activity, and releasing it (AF-465).

The contract under test, the same for Hermes and OpenClaw:

- quarantining stops a running Agent and keeps it stopped: no start gets past it, an
  Owner's included, and one that lands while the Agent starts stops it once started;
- a quarantined Bot leaves its parent running without it;
- it is recorded once, and audited with the activity that caused it;
- releasing lifts it and is audited, but leaves the Agent stopped until someone starts it;
- a stop that can't be made yet (another lifecycle operation is running) says so, so
  the caller can try again.
"""

from contextlib import contextmanager
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from fastapi import status
from hamcrest import assert_that, empty, equal_to, has_entries, has_length, is_, none, not_none

from api.domains.agents.models import AgentStatus, AgentType
from api.domains.agents.repository import AgentRepository
from api.domains.agents.service import AgentService
from api.domains.events import ActorIdentity, ActorIdentityType
from api.tests.core.givenpy import given, then, when
from api.tests.integration.test_agent_bots import _GIVEN, _parent_with_bots, _served, _start, _stored
from api.tests.integration.test_spend_limits import events_named

QUARANTINED = "agent.quarantined"
RELEASED = "agent.quarantine_released"
OWNER = ActorIdentity(type=ActorIdentityType.USER, id=uuid4())


def _quarantine(context, agent=None, anomaly_id=None) -> bool:
    context.anomaly_id = anomaly_id or uuid4()
    return context.injector.get(AgentService).quarantine((agent or context.parent).id, context.anomaly_id)


def _release(context, agent=None) -> bool:
    return context.injector.get(AgentService).release_quarantine(
        (agent or context.parent).id, OWNER, actor_display="Olive Owner"
    )


@pytest.mark.parametrize("agent_type", [AgentType.HERMES, AgentType.OPENCLAW])
def test_quarantining_a_running_agent_stops_it_and_is_audited(agent_type):
    with given([*_GIVEN, _parent_with_bots(agent_type=agent_type)]) as context:
        _start(context)

        with when("the Agent is quarantined for critical activity"):
            done = _quarantine(context)

        with then("it is stopped, marked quarantined for that activity, and audited"):
            assert_that(done, is_(True))
            agent = _stored(context, context.parent.id)
            assert_that(agent.status, equal_to(AgentStatus.STOPPED))
            assert_that(agent.quarantined_at, not_none())
            assert_that(agent.quarantined_by_anomaly_id, equal_to(context.anomaly_id))
            (event,) = events_named(context, QUARANTINED)
            assert_that(
                event.payload,
                has_entries(
                    agent_id=str(context.parent.id), anomaly_id=str(context.anomaly_id), subject_display="Parent"
                ),
            )


@pytest.mark.parametrize("agent_type", [AgentType.HERMES, AgentType.OPENCLAW])
def test_a_quarantined_agent_cannot_be_started_even_by_its_owner(agent_type):
    with given([*_GIVEN, _parent_with_bots(agent_type=agent_type)]) as context:
        _quarantine(context)

        response = _start(context)

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT), response.text)
        assert_that(response.json()["detail"], has_entries(code="AGENT_QUARANTINED"))
        assert_that(_stored(context, context.parent.id).status, equal_to(AgentStatus.STOPPED))


def test_a_quarantine_is_recorded_once():
    with given([*_GIVEN, _parent_with_bots()]) as context:
        first = uuid4()
        _quarantine(context, anomaly_id=first)

        _quarantine(context)

        assert_that(events_named(context, QUARANTINED), has_length(1))
        assert_that(_stored(context, context.parent.id).quarantined_by_anomaly_id, equal_to(first))


def test_a_quarantine_that_lands_while_the_agent_starts_stops_it_once_started(monkeypatch):
    with given([*_GIVEN, _parent_with_bots()]) as context:
        service = context.injector.get(AgentService)
        provision = service._provision_and_start

        def quarantined_while_provisioning(agent, preflight=False):
            started = provision(agent, preflight=preflight)
            if not preflight:
                repository = context.injector.get(AgentRepository)
                stored = repository.get_by_id(agent.id)
                stored.quarantined_at = datetime.now(UTC)
                repository.save(stored)
            return started

        monkeypatch.setattr(service, "_provision_and_start", quarantined_while_provisioning)

        response = _start(context)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        assert_that(_stored(context, context.parent.id).status, equal_to(AgentStatus.STOPPED))


def test_quarantining_a_running_bot_restarts_its_parent_without_it():
    with given([*_GIVEN, _parent_with_bots(1, 2)]) as context:
        quarantined, kept = context.bots
        _start(context)

        _quarantine(context, quarantined)

        assert_that(_served(context), equal_to([str(kept.id)]))
        assert_that(_stored(context, quarantined.id).status, equal_to(AgentStatus.STOPPED))
        assert_that(_stored(context, context.parent.id).status, equal_to(AgentStatus.RUNNING))


def test_a_quarantined_bot_is_not_served_at_its_parents_start():
    with given([*_GIVEN, _parent_with_bots(1, 2)]) as context:
        quarantined, kept = context.bots
        _quarantine(context, quarantined)

        _start(context)

        assert_that(_served(context), equal_to([str(kept.id)]))


def test_a_stop_that_cannot_be_made_yet_says_so(monkeypatch):
    with given([*_GIVEN, _parent_with_bots()]) as context:
        _start(context)

        @contextmanager
        def busy(agent_id):
            yield False

        monkeypatch.setattr(context.injector.get(AgentRepository), "lifecycle_lock", busy)

        assert_that(_quarantine(context), is_(False))
        assert_that(_stored(context, context.parent.id).quarantined_at, not_none())


def test_a_deleted_agent_is_not_quarantined():
    with given([*_GIVEN, _parent_with_bots()]) as context:
        agent = _stored(context, context.parent.id)
        agent.deleted_at = datetime.now(UTC)
        context.injector.get(AgentRepository).save(agent)

        assert_that(_quarantine(context), is_(True))
        assert_that(events_named(context, QUARANTINED), empty())


@pytest.mark.parametrize("agent_type", [AgentType.HERMES, AgentType.OPENCLAW])
def test_releasing_lifts_the_quarantine_but_leaves_the_agent_stopped(agent_type):
    with given([*_GIVEN, _parent_with_bots(agent_type=agent_type)]) as context:
        _start(context)
        _quarantine(context)

        with when("an Owner releases it"):
            released = _release(context)

        with then("it is no longer quarantined, still stopped, audited, and can be started again"):
            assert_that(released, is_(True))
            agent = _stored(context, context.parent.id)
            assert_that(agent.quarantined_at, none())
            assert_that(agent.quarantined_by_anomaly_id, none())
            assert_that(agent.status, equal_to(AgentStatus.STOPPED))
            (event,) = events_named(context, RELEASED)
            assert_that(event.payload, has_entries(actor_display="Olive Owner", agent_id=str(context.parent.id)))
            assert_that(_start(context).status_code, equal_to(status.HTTP_200_OK))


def test_releasing_an_agent_that_is_not_quarantined_records_nothing():
    with given([*_GIVEN, _parent_with_bots()]) as context:
        assert_that(_release(context), is_(False))
        assert_that(events_named(context, RELEASED), empty())
