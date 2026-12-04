"""Critical unusual activity quarantines its Agent until it is resolved and released (AF-465).

The contract under test, end to end from a real check's alert Event through the real
handler wiring, the same for Hermes and OpenClaw:

- an item classified CRITICAL that is not probably fine stops its Agent and keeps it
  stopped; HIGH, probably fine, or not classified does not;
- while the check is still classifying the handler waits, as the email does;
- a stop that can't be made yet is retried;
- the alert email says the Agent is being stopped;
- an Owner or Admin releases it only once its critical activity is resolved, including
  activity flagged while the release is under way; Members and an Agent's own Editor
  cannot; the release is audited and leaves the Agent stopped;
- resolved activity never quarantines, even from a delivery replayed or racing the
  resolution; another critical item of the same check still does.
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi import status
from hamcrest import assert_that, calling, contains_string, equal_to, has_entries, is_not, none, not_none, raises
from sqlmodel import Session, col, select

from api.domains.agents.models import Agent, AgentStatus, AgentType
from api.domains.agents.repository import AgentRepository
from api.domains.agents.service import AgentService
from api.domains.anomalies.event_handlers import AnomalyQuarantineHandler
from api.domains.anomalies.models import AgentAnomaly, PlatformAnomalySettings
from api.domains.anomalies.repository import AnomalyRepository
from api.domains.events.catalog import AGENT_ANOMALY_QUARANTINE_HANDLER
from api.domains.events.handlers import RetryableEventHandlerError
from api.domains.rbac.catalog import AGENT_EDITOR_ROLE_ID, OrganizationRole
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.tests.core.givenpy import given, then, when
from api.tests.core.modules import create_test_client, prepare_api_server
from api.tests.integration.test_anomaly_alert_emails import (
    _deliver,
    _delivery,
    _flag_a_spike,
    _still_being_classified,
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
ANOMALIES = "/api/v1/organizations/{organization_id}/agents/{agent_id}/anomalies"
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


def _more_critical_activity(context, *, same_check: bool = False) -> None:
    """Another critical item for the Agent, as a check flagging it now would leave it, or
    as the check that flagged the first one found alongside it."""
    with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
        flagged = session.exec(select(AgentAnomaly).where(col(AgentAnomaly.agent_id) == context.agent.id)).first()
        assert flagged is not None
        session.add(
            AgentAnomaly(
                **flagged.model_dump(
                    exclude={
                        "id",
                        "subject",
                        "check_id",
                        "resolved_at",
                        "resolved_by_user_id",
                        "resolved_by_display",
                        "resolution_outcome",
                        "resolution_note",
                    }
                ),
                subject="another",
                check_id=flagged.check_id if same_check else uuid4(),
            )
        )
        session.commit()


def _resolve(context, anomaly_id) -> None:
    response = _post(context, RESOLVE, {"outcome": "PROBLEM"}, anomaly_id=anomaly_id)
    assert response.status_code == status.HTTP_200_OK, response.text


def _resolve_everything(context) -> None:
    for anomaly_id in _anomaly_ids(context):
        _resolve(context, anomaly_id)


def _items_of_the_check(context) -> list:
    """The check's items in the order the handler considers them."""
    with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
        (check_id,) = set(
            session.exec(select(AgentAnomaly.check_id).where(col(AgentAnomaly.agent_id) == context.agent.id)).all()
        )
    assert check_id is not None
    return [anomaly.id for anomaly in context.injector.get(AnomalyRepository).anomalies_of_check(check_id)]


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


def test_it_waits_while_the_check_is_still_classifying():
    with given(_given(the_decision_model_fails())) as context:
        _flag_a_spike(context)
        _still_being_classified(context, flagged_ago=timedelta(hours=1))

        assert_that(calling(_quarantine).with_args(context), raises(RetryableEventHandlerError))


def test_activity_that_could_not_be_classified_does_not_stop_the_agent():
    with given(_given(the_decision_model_fails())) as context:
        _flag_a_spike(context)

        _quarantine(context)

        assert_that(_agent(context).quarantined_at, none())


def test_a_stop_that_cannot_be_made_yet_is_retried(monkeypatch):
    with given(_given(a_critical_classification())) as context:
        _flag_a_spike(context)
        monkeypatch.setattr(AgentService, "quarantine", lambda self, agent_id, choose: False)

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


def test_a_quarantined_agent_is_resolved_and_released_while_detection_is_off_for_the_platform():
    with given([*_given(a_critical_classification()), *_api()]) as context:
        _flag_a_spike(context)
        _quarantine(context)

        with when("detection is turned off for the platform"):
            with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
                session.merge(PlatformAnomalySettings(id=1, enabled=False, updated_at=datetime.now(UTC)))
                session.commit()

        with then("an Admin still sees what stopped the Agent, resolves it and releases the Agent"):
            listed = context.client.get(
                ANOMALIES.format(organization_id=context.organization.id, agent_id=context.agent.id),
                headers={"Authorization": f"Bearer {context.access_token}"},
            )
            assert_that(listed.status_code, equal_to(status.HTTP_200_OK), listed.text)
            _resolve_everything(context)
            assert_that(_post(context, RELEASE).status_code, equal_to(status.HTTP_204_NO_CONTENT))
            assert_that(_agent(context).quarantined_at, none())

        with then("once released it has nothing here any more, like every other Agent"):
            again = context.client.get(
                ANOMALIES.format(organization_id=context.organization.id, agent_id=context.agent.id),
                headers={"Authorization": f"Bearer {context.access_token}"},
            )
            assert_that(again.status_code, equal_to(status.HTTP_404_NOT_FOUND))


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


def test_a_release_is_refused_for_critical_activity_flagged_as_it_is_made(monkeypatch):
    with given([*_given(a_critical_classification()), *_api()]) as context:
        _flag_a_spike(context)
        _quarantine(context)
        _resolve_everything(context)
        release = AgentRepository.release_quarantine_with_event

        def flagged_just_before(self, *args, **kwargs):
            _more_critical_activity(context)
            return release(self, *args, **kwargs)

        monkeypatch.setattr(AgentRepository, "release_quarantine_with_event", flagged_just_before)

        response = _post(context, RELEASE)

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT), response.text)
        assert_that(_agent(context).quarantined_at, not_none())


def test_a_replayed_alert_does_not_quarantine_an_agent_again_once_released():
    with given([*_given(a_critical_classification()), *_api()]) as context:
        _flag_a_spike(context)
        _quarantine(context)
        _resolve_everything(context)
        assert_that(_post(context, RELEASE).status_code, equal_to(status.HTTP_204_NO_CONTENT))

        with when("the same alert is delivered again"):
            _quarantine(context)

        with then("the Agent stays released"):
            assert_that(_agent(context).quarantined_at, none())


def test_activity_resolved_while_the_handler_runs_does_not_quarantine(monkeypatch):
    with given([*_given(a_critical_classification()), *_api()]) as context:
        _the_agent_runs(context)
        _flag_a_spike(context)
        quarantine = AgentRepository.quarantine_with_event

        def resolved_just_before(self, *args, **kwargs):
            _resolve_everything(context)
            return quarantine(self, *args, **kwargs)

        monkeypatch.setattr(AgentRepository, "quarantine_with_event", resolved_just_before)

        _quarantine(context)

        assert_that(_agent(context).quarantined_at, none())
        assert_that(_agent(context).status, equal_to(AgentStatus.RUNNING))


@pytest.mark.parametrize("agent_type", [AgentType.OPENCLAW, AgentType.HERMES])
def test_a_check_with_more_critical_activity_quarantines_for_what_is_still_unresolved(monkeypatch, agent_type):
    with given([*_given(a_critical_classification(), agent_type=agent_type), *_api()]) as context:
        _the_agent_runs(context)
        _flag_a_spike(context)
        _more_critical_activity(context, same_check=True)
        first, second = _items_of_the_check(context)
        quarantine = AgentRepository.quarantine_with_event

        def first_resolved_just_before(self, *args, **kwargs):
            _resolve(context, first)
            return quarantine(self, *args, **kwargs)

        monkeypatch.setattr(AgentRepository, "quarantine_with_event", first_resolved_just_before)

        _quarantine(context)

        assert_that(_agent(context).quarantined_by_anomaly_id, equal_to(second))
        assert_that(_agent(context).status, equal_to(AgentStatus.STOPPED))


def test_a_check_whose_critical_activity_is_all_resolved_meanwhile_does_not_quarantine(monkeypatch):
    with given([*_given(a_critical_classification()), *_api()]) as context:
        _the_agent_runs(context)
        _flag_a_spike(context)
        _more_critical_activity(context, same_check=True)
        quarantine = AgentRepository.quarantine_with_event

        def all_resolved_just_before(self, *args, **kwargs):
            _resolve_everything(context)
            return quarantine(self, *args, **kwargs)

        monkeypatch.setattr(AgentRepository, "quarantine_with_event", all_resolved_just_before)

        _quarantine(context)

        assert_that(_agent(context).quarantined_at, none())
        assert_that(_agent(context).status, equal_to(AgentStatus.RUNNING))
