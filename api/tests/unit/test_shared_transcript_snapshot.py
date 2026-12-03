from datetime import UTC, datetime
from uuid import uuid4

import pytest
from hamcrest import assert_that, equal_to

from api.domains.conversations.models import AgentChatMessage, MessageDirection
from api.domains.events.catalog import EVENT_REGISTRY, SECURITY_AUDIT_HANDLER
from api.domains.shared_transcripts.rate_limit import PER_LINK_BURST, PublicReadRateLimiter
from api.domains.shared_transcripts.service import default_title, snapshot_messages


def _message(direction: MessageDirection, sender_id: str | None, content: str = "hi") -> AgentChatMessage:
    return AgentChatMessage(
        agent_id=uuid4(),
        connection_id=uuid4(),
        openclaw_msg_id=str(uuid4()),
        session_key="s",
        channel_id="c",
        direction=direction,
        sender_id=sender_id,
        sender_name=f"name-{sender_id}" if sender_id else None,
        content=content,
        occurred_at=datetime.now(UTC),
    )


def test_senders_are_numbered_by_first_appearance_and_the_agent_is_not_numbered():
    messages = [
        _message(MessageDirection.INBOUND, "bob"),
        _message(MessageDirection.OUTBOUND, None),
        _message(MessageDirection.INBOUND, "alice"),
        _message(MessageDirection.INBOUND, "bob"),
    ]

    labels = [(m.from_agent, m.sender_label) for m in snapshot_messages(messages)]

    assert_that(
        labels,
        equal_to([(False, "Participant 1"), (True, ""), (False, "Participant 2"), (False, "Participant 1")]),
    )


def test_only_the_chosen_sender_shows_their_name():
    messages = [_message(MessageDirection.INBOUND, "me"), _message(MessageDirection.INBOUND, "other")]

    labels = [m.sender_label for m in snapshot_messages(messages, shown_sender_id="me", shown_sender_name="Ada")]

    assert_that(labels, equal_to(["Ada", "Participant 1"]))


def test_the_default_title_is_the_first_message_collapsed_and_shortened():
    assert_that(default_title("  hello\n\n world "), equal_to("hello world"))
    assert_that(default_title("x" * 200), equal_to("x" * 80 + "…"))


def test_a_link_is_limited_to_its_burst_and_then_refills():
    limiter = PublicReadRateLimiter()
    waits = [limiter.take_link("hash", now=0.0) for _ in range(int(PER_LINK_BURST) + 1)]

    assert_that(waits[:-1], equal_to([0.0] * int(PER_LINK_BURST)))
    assert_that(waits[-1] > 0, equal_to(True))
    assert_that(limiter.take_link("hash", now=1.0), equal_to(0.0))
    assert_that(limiter.take_link("other", now=0.0), equal_to(0.0))


@pytest.mark.parametrize("event_name", ["shared_transcript.created", "shared_transcript.revoked"])
def test_shared_transcript_events_reach_only_the_security_audit(event_name):
    handler_names = {d.event_name: d.handler_names for d in EVENT_REGISTRY.list_definitions() if d.schema_version == 1}

    assert_that(handler_names.get(event_name), equal_to((SECURITY_AUDIT_HANDLER,)))
