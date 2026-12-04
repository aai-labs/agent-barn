"""The scheduled check raises an alert Event for what it newly flags (AF-464).

The contract under test:

- a check that starts Anomalies for an Agent records one alert Event naming the check,
  in the same transaction as the Anomalies, so an alert can't be lost to a crash after
  that transaction commits; the Anomalies carry the check, so however many it starts the
  Event stays small and never stops the check recording them;
- the Event goes out only after the check has classified them, so the alert can say
  how they were classified, and goes out even when classifying fails unexpectedly;
- an ongoing Anomaly raises no further Event, and neither does a check that flags
  nothing new;
- Hermes and OpenClaw Agents are alike.

Whether an Event becomes an email (severity, probably fine) is the handler's call.
"""

from datetime import timedelta
from unittest.mock import patch

import pytest
from hamcrest import assert_that, empty, equal_to, has_length, not_none

from api.domains.agents.models import AgentType
from api.domains.anomalies.models import AnomalySignal
from api.domains.events import EventDeliveryDispatcher, OutboxMessage
from api.domains.events.catalog import AGENT_ANOMALY_FLAGGED
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.tests.core.givenpy import given
from api.tests.integration.test_anomaly_checks import LATER, NOW, _anomalies, _check, _save, _tool_call
from api.tests.integration.test_anomaly_classification_checks import (
    _a_tool_call_spike,
    _given,
    the_decision_model_classifies,
)

# Enough that naming each Anomaly in the Event went over its payload limit.
DESTINATIONS = 420


def _flagged_events(context) -> list[OutboxMessage]:
    messages = context.injector.get(PostgresRepositoryDelegate).find_all(OutboxMessage)
    return [message for message in messages if message.event_name == AGENT_ANOMALY_FLAGGED]


@pytest.mark.parametrize("agent_type", [AgentType.OPENCLAW, AgentType.HERMES])
def test_a_newly_flagged_anomaly_raises_one_alert_event_naming_its_check(agent_type):
    with given(_given(the_decision_model_classifies(), agent_type=agent_type)) as context:
        _a_tool_call_spike(context)

        _check(context)

        (anomaly,) = _anomalies(context)
        assert_that(anomaly.check_id, not_none())
        events = _flagged_events(context)
        assert_that(events, has_length(1))
        assert_that(
            events[0].payload,
            equal_to(
                {
                    "organization_id": str(context.agent.organization_id),
                    "agent_id": str(context.agent.id),
                    "check_id": str(anomaly.check_id),
                }
            ),
        )
        assert_that(events[0].organization_id, equal_to(context.agent.organization_id))


def test_a_check_that_flags_hundreds_of_new_destinations_records_them_all_with_one_event():
    """Naming every Anomaly in the Event once pushed it over the payload limit and
    rolled the whole check back."""
    with given(_given(the_decision_model_classifies())) as context:
        _check(context)
        at = NOW + timedelta(minutes=1)
        _save(
            context,
            *[
                _tool_call(context.agent, at, arguments={"url": f"https://host-{index}.example.org/"})
                for index in range(DESTINATIONS)
            ],
        )

        summary = _check(context, LATER)

        assert_that(summary.failures, equal_to(0))
        destinations = _anomalies(context, AnomalySignal.NEW_DESTINATION)
        assert_that(destinations, has_length(DESTINATIONS))
        assert_that({anomaly.check_id for anomaly in destinations}, has_length(1))
        assert_that(_flagged_events(context), has_length(1))


def test_an_ongoing_anomaly_raises_no_further_alert_event():
    with given(_given(the_decision_model_classifies())) as context:
        _a_tool_call_spike(context)
        _check(context)

        _check(context, LATER)

        assert_that(_flagged_events(context), has_length(1))


def test_a_check_that_flags_nothing_new_raises_no_alert_event():
    with given(_given(the_decision_model_classifies())) as context:
        _check(context)

        assert_that(_anomalies(context), empty())
        assert_that(_flagged_events(context), empty())


def test_the_alert_event_goes_out_only_after_classification():
    with given(_given(the_decision_model_classifies())) as context:
        _a_tool_call_spike(context)
        classified_when_enqueued: list[bool] = []

        def enqueue(_self, delivery_ids):
            if delivery_ids:
                classified_when_enqueued.append(context.decide.called)

        with patch.object(EventDeliveryDispatcher, "enqueue_immediate", autospec=True, side_effect=enqueue):
            _check(context)

        assert_that(classified_when_enqueued, equal_to([True]))


def test_an_error_while_classifying_still_sends_the_alert():
    with given(_given(the_decision_model_classifies())) as context:
        _a_tool_call_spike(context)
        # Not a DecisionError, which the check expects: something unforeseen.
        context.decide.side_effect = RuntimeError("unexpected")

        with patch.object(EventDeliveryDispatcher, "enqueue_immediate") as enqueue:
            _check(context)

        assert_that(_anomalies(context), has_length(1))
        assert_that([call.args[0] for call in enqueue.call_args_list if call.args[0]], has_length(1))


def test_the_alert_event_survives_a_crash_after_the_anomaly_is_recorded():
    with given(_given(the_decision_model_classifies())) as context:
        _a_tool_call_spike(context)

        # The worker dies just as it would send: reconciliation picks the delivery up.
        with patch.object(EventDeliveryDispatcher, "enqueue_immediate", side_effect=RuntimeError("worker killed")):
            _check(context)

        assert_that(_anomalies(context), has_length(1))
        assert_that(_flagged_events(context), has_length(1))
