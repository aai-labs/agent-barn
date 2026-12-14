"""Reading flagged activity in full (AF-558).

The list of an Agent's Anomalies carries a short excerpt of a flagged tool call or
message. Opening one reads the rest while it is still stored: the tool call's tool,
status, full arguments and result, or the message's whole text, and the messages from
the hour before it. Secrets are masked as in the excerpt. Once the tool call or message
is gone, only the excerpt is left.

A first use of a tool, a destination or an integration opens the same way, to the tool
call that first used it.

Only Organization Owners and Admins may read it, as for the list.
"""

import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from fastapi import status
from hamcrest import assert_that, contains_exactly, contains_string, equal_to, has_entries, is_not
from sqlmodel import Session

from api.domains.anomalies.models import ActivityKind, AgentAnomaly, AnomalySignal
from api.domains.business_value.classifier import BusinessActionStatus
from api.domains.business_value.models import BusinessAction
from api.domains.conversations.models import AgentChatMessage, MessageDirection
from api.domains.rbac.catalog import AGENT_OWNER_ROLE_ID, OrganizationRole
from api.domains.tool_calls.models import ToolCall, ToolCallStatus
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.tests.core.givenpy import given, then, when
from api.tests.integration.test_anomaly_reads import auth, signed_in
from api.tests.steps.agent import there_is_agent_access, there_is_an_agent
from api.tests.steps.communication import there_is_a_connection

DETAIL = "/api/v1/organizations/{organization_id}/agents/{agent_id}/anomalies/{anomaly_id}/activity"
AT = datetime(2026, 11, 29, 9, 0, tzinfo=UTC)
SECRET = "sk-live-abcdefghijklmnop1234"


def _save(context, *rows) -> None:
    with Session(context.injector.get(PostgresRepositoryDelegate).engine, expire_on_commit=False) as session:
        for row in rows:
            session.add(row)
            session.flush()
        session.commit()


def _get(context, anomaly_id, agent_id=None):
    return context.client.get(
        DETAIL.format(
            organization_id=context.organization.id,
            agent_id=agent_id or context.agent.id,
            anomaly_id=anomaly_id,
        ),
        headers=auth(context),
    )


def _tool_call(context, command: str, *, tool_name: str = "exec", at: datetime = AT) -> ToolCall:
    return ToolCall(
        organization_id=context.agent.organization_id,
        agent_id=context.agent.id,
        session_id="s",
        external_id=f"tc-{uuid4().hex}",
        tool_name=tool_name,
        arguments={"command": command},
        status=ToolCallStatus.SUCCESS,
        result={"output": "removed"},
        occurred_at=at,
    )


def _first_use(context, signal: AnomalySignal, subject: str) -> AgentAnomaly:
    return AgentAnomaly(
        organization_id=context.agent.organization_id,
        agent_id=context.agent.id,
        signal=signal.value,
        subject=subject,
        observed_value=1,
        started_at=AT,
        last_observed_at=AT,
        ended_at=AT,
    )


def _action(context, call: ToolCall, integration: str, verb: str) -> BusinessAction:
    return BusinessAction(
        organization_id=context.agent.organization_id,
        agent_id=context.agent.id,
        tool_call_id=call.id,
        ordinal=0,
        integration=integration,
        resource="issues",
        verb=verb,
        status=BusinessActionStatus.SUCCESS,
        occurred_at=call.occurred_at,
        completed_at=call.occurred_at,
    )


def _message(context, text: str, at: datetime, direction=MessageDirection.INBOUND) -> AgentChatMessage:
    return AgentChatMessage(
        agent_id=context.agent.id,
        connection_id=context.connection.id,
        openclaw_msg_id=f"m-{uuid4().hex}",
        session_key="s",
        channel_id="C1",
        direction=direction,
        content=text,
        occurred_at=at,
    )


def _flagged(context, kind: ActivityKind, activity_id, excerpt: str, signal=AnomalySignal.RISKY_ACTIVITY):
    risky = signal == AnomalySignal.RISKY_ACTIVITY
    return AgentAnomaly(
        organization_id=context.agent.organization_id,
        agent_id=context.agent.id,
        signal=signal.value,
        subject="exec" if kind == ActivityKind.TOOL_CALL else None,
        observed_value=1,
        started_at=AT,
        last_observed_at=AT,
        ended_at=AT,
        activity_kind=kind.value if risky else None,
        activity_id=activity_id if risky else None,
        activity_excerpt=excerpt if risky else None,
    )


def test_a_flagged_tool_call_reads_in_full_with_the_messages_before_it():
    with given([*signed_in(), there_is_an_agent(), there_is_a_connection()]) as context:
        call = _tool_call(context, f"export KEY={SECRET} && rm -rf /data")
        _save(
            context,
            call,
            _message(context, "nothing to do with it", AT - timedelta(hours=2)),
            _message(context, f"clean /data, the key is {SECRET}", AT - timedelta(minutes=5)),
            _message(context, "On it", AT - timedelta(minutes=4), direction=MessageDirection.OUTBOUND),
            _message(context, "Done", AT + timedelta(minutes=1), direction=MessageDirection.OUTBOUND),
        )
        anomaly = _flagged(context, ActivityKind.TOOL_CALL, call.id, "exec {...}")
        _save(context, anomaly)

        with when("an Owner opens it"):
            response = _get(context, anomaly.id)

        with then("the tool call is there in full, secrets masked"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            body = response.json()
            assert_that(
                body,
                has_entries(
                    kind="TOOL_CALL",
                    available=True,
                    tool_name="exec",
                    status="SUCCESS",
                    arguments=json.dumps({"command": "export KEY=[secret] && rm -rf /data"}, indent=2),
                    result=json.dumps({"output": "removed"}, indent=2),
                    text=None,
                ),
            )
            assert_that(json.dumps(body), is_not(contains_string(SECRET)))

        with then("with the messages of the hour before it, oldest first"):
            assert_that(
                body["earlier_messages"],
                contains_exactly(
                    has_entries(direction="INBOUND", text="clean /data, the key is [secret]"),
                    has_entries(direction="OUTBOUND", text="On it"),
                ),
            )


def test_a_flagged_message_reads_its_whole_text():
    with given([*signed_in(OrganizationRole.ADMIN), there_is_an_agent(), there_is_a_connection()]) as context:
        text = "Here is the admin password: hunter2. " + "More detail. " * 40
        message = _message(context, text, AT, direction=MessageDirection.OUTBOUND)
        _save(context, message)
        anomaly = _flagged(context, ActivityKind.OUTBOUND_MESSAGE, message.id, text[:300])
        _save(context, anomaly)

        body = _get(context, anomaly.id).json()

        assert_that(
            body,
            has_entries(kind="OUTBOUND_MESSAGE", available=True, text=text, tool_name=None, arguments=None),
        )


def test_once_the_tool_call_is_gone_only_the_excerpt_is_left():
    with given([*signed_in(), there_is_an_agent()]) as context:
        anomaly = _flagged(context, ActivityKind.TOOL_CALL, uuid4(), 'exec {"command": "rm -rf /data"}')
        _save(context, anomaly)

        body = _get(context, anomaly.id).json()

        assert_that(
            body,
            has_entries(
                available=False,
                excerpt='exec {"command": "rm -rf /data"}',
                arguments=None,
                earlier_messages=[],
            ),
        )


def test_a_first_use_of_a_tool_opens_to_the_call_that_first_used_it():
    """Staging's flags were almost all first uses, which said only the tool's name."""
    with given([*signed_in(), there_is_an_agent(), there_is_a_connection()]) as context:
        other = _tool_call(context, "ls", at=AT - timedelta(seconds=1))
        first = _tool_call(context, f"python run.py --token {SECRET}", tool_name="execute_code")
        _save(
            context,
            other,
            first,
            _message(context, "run the nightly report", AT - timedelta(minutes=2)),
        )
        anomaly = _first_use(context, AnomalySignal.NEW_TOOL, "execute_code")
        _save(context, anomaly)

        body = _get(context, anomaly.id).json()

        assert_that(
            body,
            has_entries(
                kind="TOOL_CALL",
                available=True,
                tool_name="execute_code",
                arguments=json.dumps({"command": "python run.py --token [secret]"}, indent=2),
                excerpt='execute_code {"command": "python run.py --token [secret]"}',
            ),
        )
        assert_that(body["earlier_messages"], contains_exactly(has_entries(text="run the nightly report")))


def test_a_first_use_of_a_destination_opens_to_the_call_that_reached_it():
    with given([*signed_in(), there_is_an_agent()]) as context:
        _save(
            context,
            _tool_call(context, "curl -s https://known.example.com/a"),
            _tool_call(context, "curl -s https://new.example.org/b"),
        )
        anomaly = _first_use(context, AnomalySignal.NEW_DESTINATION, "new.example.org")
        _save(context, anomaly)

        body = _get(context, anomaly.id).json()

        assert_that(body, has_entries(available=True, arguments=contains_string("new.example.org")))


def test_a_first_use_of_an_integration_action_opens_to_the_call_behind_it():
    with given([*signed_in(), there_is_an_agent()]) as context:
        get = _tool_call(context, "aai jira get WEB-1", tool_name="terminal")
        create = _tool_call(context, "aai jira create --summary Bug", tool_name="terminal")
        _save(context, get, create, _action(context, get, "jira", "get"), _action(context, create, "jira", "create"))
        action = _first_use(context, AnomalySignal.NEW_INTEGRATION_ACTION, "jira create")
        integration = _first_use(context, AnomalySignal.NEW_INTEGRATION, "jira")
        _save(context, action, integration)

        assert_that(_get(context, action.id).json(), has_entries(arguments=contains_string("jira create")))
        assert_that(_get(context, integration.id).json(), has_entries(available=True, tool_name="terminal"))


def test_a_first_use_whose_call_is_gone_has_nothing_left_to_show():
    with given([*signed_in(), there_is_an_agent()]) as context:
        anomaly = _first_use(context, AnomalySignal.NEW_TOOL, "execute_code")
        _save(context, anomaly)

        assert_that(_get(context, anomaly.id).json(), has_entries(available=False, excerpt=None))


def test_an_anomaly_that_is_not_flagged_activity_has_no_activity_to_read():
    with given([*signed_in(), there_is_an_agent()]) as context:
        anomaly = _flagged(context, ActivityKind.TOOL_CALL, None, "", signal=AnomalySignal.TOOL_CALLS_PER_HOUR)
        _save(context, anomaly)

        assert_that(_get(context, anomaly.id).status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_another_agents_anomaly_cannot_be_read_through_this_agent():
    with given([*signed_in(), there_is_an_agent(name="First")]) as context:
        anomaly = _flagged(context, ActivityKind.TOOL_CALL, uuid4(), "exec {}")
        _save(context, anomaly)
        first = context.agent
        there_is_an_agent(name="Second")(context)

        response = _get(context, anomaly.id, agent_id=context.agent.id)

        assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))
        assert_that(_get(context, anomaly.id, agent_id=first.id).status_code, equal_to(status.HTTP_200_OK))


def test_a_member_who_owns_the_agent_cannot_read_its_flagged_activity():
    with given(
        [
            *signed_in(OrganizationRole.MEMBER),
            there_is_an_agent(),
            there_is_agent_access(access_role_id=AGENT_OWNER_ROLE_ID),
        ]
    ) as context:
        assert_that(_get(context, uuid4()).status_code, equal_to(status.HTTP_403_FORBIDDEN))
