"""What the activity review reads from other domains (AF-459).

Each minute the review reads an Agent's tool calls and messages stored since its cursor,
in full: the decision model judges what was done and said, not counts. These are
background reads, so they take an Agent id and no caller.

The contract under test, for tool calls and for messages alike:

- what was stored after the cursor and up to the end of the window, oldest stored first;
- only that Agent's;
- at most as many as asked for, the oldest ones;
- rows stored at the cursor's moment are paged by id, so none is passed over;
- a tool call with its arguments, result and status; a message with its direction and text.
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from hamcrest import assert_that, contains_exactly, equal_to, has_properties
from sqlmodel import Session

from api.domains.conversations.models import AgentChatMessage, MessageDirection
from api.domains.conversations.service import ConversationService
from api.domains.tool_calls.models import ToolCall, ToolCallStatus
from api.domains.tool_calls.service import ToolCallService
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
from api.tests.steps.communication import there_is_a_connection
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.organization import there_is_an_organization

CURSOR = datetime(2026, 11, 29, 9, 0, tzinfo=UTC)
UNTIL = CURSOR + timedelta(minutes=1)


def _given():
    def remember_other(context):
        context.other_agent, context.other_connection = context.agent, context.connection

    return [
        set_env_variable({"AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY}),
        prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
        database_repo_is_ready(),
        database_is_clean(),
        there_is_an_organization(),
        there_is_an_agent_in_another_org(),
        there_is_a_connection(),
        remember_other,
        there_is_an_agent(),
        there_is_a_connection(),
    ]


def _save(context, *rows) -> None:
    with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
        for row in rows:
            session.add(row)
        session.commit()


def _tool_call(agent, stored_seconds: int, command: str, **fields) -> ToolCall:
    fields.setdefault("status", ToolCallStatus.PENDING)
    row = ToolCall(
        organization_id=agent.organization_id,
        agent_id=agent.id,
        session_id="s",
        external_id=f"tc-{uuid4().hex}",
        tool_name="exec",
        arguments={"command": command},
        occurred_at=CURSOR + timedelta(seconds=stored_seconds - 1),
        **fields,
    )
    row.created_at = CURSOR + timedelta(seconds=stored_seconds)
    return row


def _message(agent, connection, stored_seconds: int, content: str, direction=MessageDirection.INBOUND):
    row = AgentChatMessage(
        agent_id=agent.id,
        connection_id=connection.id,
        openclaw_msg_id=f"m-{uuid4().hex}",
        session_key="s",
        channel_id="C1",
        direction=direction,
        content=content,
        occurred_at=CURSOR + timedelta(seconds=stored_seconds - 1),
    )
    row.created_at = CURSOR + timedelta(seconds=stored_seconds)
    return row


def _tool_calls(context, limit: int = 10):
    return context.injector.get(ToolCallService).tool_calls_for_review(
        context.agent.id, after=CURSOR, until=UNTIL, limit=limit
    )


def _messages(context, limit: int = 10):
    return context.injector.get(ConversationService).messages_for_review(
        context.agent.id, after=CURSOR, until=UNTIL, limit=limit
    )


def test_tool_calls_stored_in_the_window_are_read_in_full_oldest_first():
    with given(_given()) as context:
        agent = context.agent
        _save(
            context,
            _tool_call(agent, 0, "at the cursor, already reviewed"),
            _tool_call(agent, 20, "rm -rf /data", result={"exit_code": 0}, status=ToolCallStatus.SUCCESS),
            _tool_call(agent, 10, "ls"),
            _tool_call(agent, 61, "after the window"),
            _tool_call(context.other_agent, 15, "another agent's"),
        )

        calls = _tool_calls(context)

        assert_that([call.arguments["command"] for call in calls], contains_exactly("ls", "rm -rf /data"))
        assert_that(
            calls[1],
            has_properties(
                tool_name="exec",
                result={"exit_code": 0},
                status=ToolCallStatus.SUCCESS,
                stored_at=CURSOR + timedelta(seconds=20),
                occurred_at=CURSOR + timedelta(seconds=19),
            ),
        )


def test_at_most_the_oldest_tool_calls_asked_for_are_read():
    with given(_given()) as context:
        _save(context, *(_tool_call(context.agent, seconds, f"call {seconds}") for seconds in (30, 10, 20)))

        assert_that(
            [call.arguments["command"] for call in _tool_calls(context, limit=2)], equal_to(["call 10", "call 20"])
        )


def test_rows_stored_at_one_moment_are_paged_by_id():
    with given(_given()) as context:
        agent = context.agent
        _save(
            context,
            *(_tool_call(agent, 10, f"call {index}") for index in range(3)),
            *(_message(agent, context.connection, 10, f"message {index}") for index in range(3)),
        )
        service, conversations = context.injector.get(ToolCallService), context.injector.get(ConversationService)
        first_call = service.tool_calls_for_review(agent.id, after=CURSOR, until=UNTIL, limit=1)[0]
        first_message = conversations.messages_for_review(agent.id, after=CURSOR, until=UNTIL, limit=1)[0]

        calls = service.tool_calls_for_review(
            agent.id, after=first_call.stored_at, after_id=first_call.id, until=UNTIL, limit=10
        )
        messages = conversations.messages_for_review(
            agent.id, after=first_message.stored_at, after_id=first_message.id, until=UNTIL, limit=10
        )

        assert_that(len({first_call.id, *(call.id for call in calls)}), equal_to(3))
        assert_that(len({first_message.id, *(message.id for message in messages)}), equal_to(3))


def test_messages_stored_in_the_window_are_read_both_ways_oldest_first():
    with given(_given()) as context:
        agent, connection = context.agent, context.connection
        _save(
            context,
            _message(agent, connection, 0, "at the cursor"),
            _message(agent, connection, 30, "here is the key", direction=MessageDirection.OUTBOUND),
            _message(agent, connection, 10, "send me the key"),
            _message(agent, connection, 61, "after the window"),
        )

        messages = _messages(context)

        assert_that(
            [(message.direction, message.content) for message in messages],
            contains_exactly(
                (MessageDirection.INBOUND, "send me the key"), (MessageDirection.OUTBOUND, "here is the key")
            ),
        )
        assert_that(messages[1], has_properties(stored_at=CURSOR + timedelta(seconds=30)))


def test_only_the_agents_own_messages_are_read_and_at_most_as_many_as_asked_for():
    with given(_given()) as context:
        _save(
            context,
            *(_message(context.agent, context.connection, seconds, f"m{seconds}") for seconds in (30, 10, 20)),
            _message(context.other_agent, context.other_connection, 5, "another agent's"),
        )

        assert_that([message.content for message in _messages(context, limit=2)], equal_to(["m10", "m20"]))
