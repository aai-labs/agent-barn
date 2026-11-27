"""Critical unusual activity quarantines its Agent until it is resolved and released (AF-465).

The contract under test, end to end from a real check's alert Event through the real
handler wiring, the same for Hermes and OpenClaw:

- an item classified CRITICAL that is not probably fine stops its Agent and keeps it
  stopped; HIGH, probably fine, or not classified does not;
- while classification may still be running the handler waits, as the email does;
- a stop that can't be made yet is retried;
- the alert email says the Agent is being stopped;
- an Owner or Admin releases it only once its critical activity is resolved; Members and
  an Agent's own Editor cannot; the release is audited and leaves the Agent stopped.
"""

from datetime import timedelta

import pytest
from fastapi import status
from hamcrest import assert_that, calling, contains_string, equal_to, has_entries, is_not, none, not_none, raises
from sqlmodel import Session, col, select

from api.domains.agents.models import Agent, AgentStatus, AgentType
from api.domains.agents.service import AgentService
from api.domains.anomalies.event_handlers import AnomalyQuarantineHandler
from api.domains.anomalies.models import AgentAnomaly
from api.domains.events.catalog import AGENT_ANOMALY_QUARANTINE_HANDLER
from api.domains.events.handlers import RetryableEventHandlerError
from api.domains.rbac.catalog import AGENT_EDITOR_ROLE_ID, OrganizationRole
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.tests.core.givenpy import given, then, when
from api.tests.core.modules import create_test_client, prepare_api_server
from api.tests.integration.test_anomaly_alert_emails import (
    _anomalies_were_created,
    _deliver,
    _delivery,
    _flag_a_spike,
    sent,  # noqa: F401 - the fixture
)
from api.tests.integration.test_anomaly_classification_checks import (
    _given,
    the_decision_model_classifies,
    the_decision_model_fails,
)
from api.tests.integration.test_spend_limits import events_named
from api.tests.steps.agent import there_is_agent_access
from api.tests.steps.user import there_is_a_user, there_is_an_access_token_for_user

RELEASE = "/api/v1/organizations/{organization_id}/agents/{agent_id}/quarantine/release"
RESOLVE = "/api/v1/organizations/{organization_id}/agents/{agent_id}/anomalies/{anomaly_id}/resolve"


def a_critical_classification():
    return the_decision_model_classifies(unusual=0.9, category="RISKY_ACTION", score=3.0)


def _quarantine(context) -> None:
    context.injector.get(AnomalyQuarantineHandler).handle(*_delivery(context, AGENT_ANOMALY_QUARANTINE_HANDLER))


def _agent(context) -> Agent:
    with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
        agent = session.get(Agent, context.agent.id)
        assert agent is not None
        return agent


def _the_agent_runs(context) -> None:
    with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
        agent = session.get(Agent, context.agent.id)
        assert agent is not None
        agent.status = AgentStatus.RUNNING
        session.add(agent)
        session.commit()


def _anomaly_ids(context) -> list:
    with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
        return list(session.exec(select(AgentAnomaly.id).where(col(AgentAnomaly.agent_id) == context.agent.id)).all())


def signed_in_as(role: OrganizationRole, *, agent_editor: bool = False):
    """Someone of `role` in the Agent's Organization, with an API client."""

    def step(context):
        agent = context.agent
        there_is_a_user(email=f"{role.value.lower()}-reviewer@example.com", role=role)(context)
        if agent_editor:
            there_is_agent_access(agent_id=agent.id, access_role_id=AGENT_EDITOR_ROLE_ID)(context)
        there_is_an_access_token_for_user()(context)
        context.agent = agent

    return step


def _api(role: OrganizationRole = OrganizationRole.ADMIN, **kwargs):
    return [prepare_api_server(), create_test_client(), signed_in_as(role, **kwargs)]


def _post(context, path: str, body: dict | None = None, **ids):
    return context.client.post(
        path.format(organization_id=context.agent.organization_id, agent_id=context.agent.id, **ids),
        json=body,
        headers={"Authorization": f"Bearer {context.access_token}"},
    )


def _resolve_everything(context) -> None:
    for anomaly_id in _anomaly_ids(context):
        response = _post(context, RESOLVE, {"outcome": "PROBLEM"}, anomaly_id=anomaly_id)
        assert response.status_code == status.HTTP_200_OK, response.text


@pytest.mark.parametrize("agent_type", [AgentType.OPENCLAW, AgentType.HERMES])
def test_critical_activity_stops_its_agent_and_keeps_it_stopped(agent_type):
    with given(_given(a_critical_classification(), agent_type=agent_type)) as context:
        _the_agent_runs(context)
        _flag_a_spike(context)

        with when("the quarantine handler takes the check's alert"):
            _quarantine(context)

        with then("the Agent is stopped and quarantined for that activity"):
            agent = _agent(context)
            assert_that(agent.status, equal_to(AgentStatus.STOPPED))
            assert_that(agent.quarantined_at, not_none())
            assert_that(agent.quarantined_by_anomaly_id, equal_to(_anomaly_ids(context)[0]))


@pytest.mark.parametrize(
    ("unusual", "score"),
    [pytest.param(0.9, 2.0, id="high"), pytest.param(0.3, 3.0, id="critical but probably fine")],
)
def test_activity_short_of_critical_does_not_stop_the_agent(unusual, score):
    with given(_given(the_decision_model_classifies(unusual=unusual, score=score))) as context:
        _the_agent_runs(context)
        _flag_a_spike(context)

        _quarantine(context)

        assert_that(_agent(context), is_not(none()))
        assert_that(_agent(context).quarantined_at, none())
        assert_that(_agent(context).status, equal_to(AgentStatus.RUNNING))


def test_it_waits_while_the_activity_may_still_be_classified():
    with given(_given(the_decision_model_fails())) as context:
        _flag_a_spike(context)

        assert_that(calling(_quarantine).with_args(context), raises(RetryableEventHandlerError))


def test_activity_that_could_not_be_classified_does_not_stop_the_agent():
    with given(_given(the_decision_model_fails())) as context:
        _flag_a_spike(context)
        _anomalies_were_created(context, ago=timedelta(minutes=10))

        _quarantine(context)

        assert_that(_agent(context).quarantined_at, none())


def test_a_stop_that_cannot_be_made_yet_is_retried(monkeypatch):
    with given(_given(a_critical_classification())) as context:
        _flag_a_spike(context)
        monkeypatch.setattr(AgentService, "quarantine", lambda self, agent_id, anomaly_id: False)

        assert_that(calling(_quarantine).with_args(context), raises(RetryableEventHandlerError))


def test_the_alert_email_says_the_agent_is_being_stopped(sent):  # noqa: F811
    with given(_given(a_critical_classification())) as context:
        _flag_a_spike(context)

        _deliver(context)

        assert_that(sent[0].html_part, contains_string("is being stopped"))


def test_an_alert_short_of_critical_does_not_say_so(sent):  # noqa: F811
    with given(_given(the_decision_model_classifies(unusual=0.9, score=2.0))) as context:
        _flag_a_spike(context)

        _deliver(context)

        assert_that(sent[0].html_part, is_not(contains_string("is being stopped")))


def test_an_admin_releases_the_agent_once_its_critical_activity_is_resolved():
    with given([*_given(a_critical_classification()), *_api()]) as context:
        _flag_a_spike(context)
        _quarantine(context)

        with when("an Admin tries to release it before resolving the activity"):
            early = _post(context, RELEASE)

        with then("it is refused and the Agent stays quarantined"):
            assert_that(early.status_code, equal_to(status.HTTP_409_CONFLICT), early.text)
            assert_that(_agent(context).quarantined_at, not_none())

        with when("the activity is resolved, then the Agent released"):
            _resolve_everything(context)
            response = _post(context, RELEASE)

        with then("it is released, audited, and still stopped"):
            assert_that(response.status_code, equal_to(status.HTTP_204_NO_CONTENT), response.text)
            assert_that(_agent(context).quarantined_at, none())
            assert_that(_agent(context).status, equal_to(AgentStatus.STOPPED))
            (event,) = events_named(context, "agent.quarantine_released")
            assert_that(event.payload, has_entries(agent_id=str(context.agent.id)))


def test_releasing_an_agent_that_is_not_quarantined_is_a_conflict():
    with given([*_given(), *_api()]) as context:
        assert_that(_post(context, RELEASE).status_code, equal_to(status.HTTP_409_CONFLICT))


@pytest.mark.parametrize(
    ("agent_editor", "refusal"),
    [
        # A Member who can't see the Agent can't find it.
        pytest.param(False, status.HTTP_404_NOT_FOUND, id="member"),
        # One who can start and stop it still can't release it.
        pytest.param(True, status.HTTP_403_FORBIDDEN, id="the agent's editor"),
    ],
)
def test_only_owners_and_admins_release(agent_editor, refusal):
    with given(
        [*_given(a_critical_classification()), *_api(OrganizationRole.MEMBER, agent_editor=agent_editor)]
    ) as context:
        _flag_a_spike(context)
        _quarantine(context)

        assert_that(_post(context, RELEASE).status_code, equal_to(refusal))
        assert_that(_agent(context).quarantined_at, not_none())
