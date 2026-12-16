from datetime import UTC, datetime
from types import SimpleNamespace
from typing import cast
from unittest.mock import Mock
from uuid import uuid4

import pytest
from hamcrest import assert_that, contains_string, empty, equal_to, is_not

from api.core.config import Config
from api.domains.agents.event_handlers import AgentFailureEmailHandler, AgentLifecycleEmailHandler
from api.domains.agents.models import AgentStatus
from api.domains.agents.repository import AgentLifecycleEmailRecipient, AgentRepository
from api.domains.events.catalog import AGENT_CRASHED, AGENT_FAILED, AGENT_FAILURE_EMAIL_HANDLER, AGENT_STOPPED
from api.domains.events.handlers import (
    EventDeliveryContext,
    RetryableEventHandlerError,
    TerminalEventHandlerError,
)
from api.domains.events.models import (
    ActorIdentity,
    ActorIdentityType,
    DomainEventEnvelope,
    EventScope,
    SubjectIdentity,
    SubjectIdentityType,
)
from api.infrastructure.email.client import EmailClient
from api.infrastructure.email.exceptions import RetryableEmailSendingException, TerminalEmailSendingException
from api.infrastructure.email.models import Email
from api.infrastructure.email.service import EmailService

ORG_ID = uuid4()
AGENT_ID = uuid4()
AGENT_LINK = f"https://app.test/dashboard/{ORG_ID}/agents/{AGENT_ID}"
CONFIG = cast(
    Config,
    SimpleNamespace(
        web_app_url="https://app.test",
        is_email_delivery_enabled=True,
        email_from_name="Agent Barn",
        sender_email="agents@example.com",
    ),
)
OWNER = AgentLifecycleEmailRecipient(email="owner@example.com", full_name="Olive Owner")
BOT_OWNER = AgentLifecycleEmailRecipient(email="bot@example.com", full_name=None, through_bot=True)


class _Repository:
    def __init__(self, *recipients: AgentLifecycleEmailRecipient, failures_only: bool = True):
        self.recipients = list(recipients)
        self.failures_only = failures_only
        self.notified: set[str] = set()

    def find_lifecycle_email_recipients(self, agent_id, organization_id, *, can_read=None):
        return self.recipients if can_read is not None or not self.failures_only else []

    def find_notified_lifecycle_email_recipients(self, delivery_id):
        return set(self.notified)

    def record_lifecycle_email_recipient_notified(self, delivery_id, recipient_email):
        self.notified.add(recipient_email)


class _Client:
    def __init__(self, failures: dict[str, Exception] | None = None):
        self.failures = failures or {}
        self.sent: list[Email] = []

    def send(self, email: Email) -> Email:
        if email.to_email in self.failures:
            raise self.failures[email.to_email]
        self.sent.append(email)
        return email


def _handler(repository: _Repository, client: _Client) -> AgentFailureEmailHandler:
    return AgentFailureEmailHandler(
        repository=cast(AgentRepository, repository),
        authorization=Mock(),
        email_service=EmailService(config=CONFIG, client=cast(EmailClient, client)),
        config=CONFIG,
    )


def _event(event_name: str = AGENT_FAILED, **payload) -> tuple[DomainEventEnvelope, EventDeliveryContext]:
    event = DomainEventEnvelope(
        event_name=event_name,
        schema_version=1,
        event_scope=EventScope.ORGANIZATION,
        organization_id=ORG_ID,
        occurred_at=datetime.now(UTC),
        actor=ActorIdentity(type=ActorIdentityType.SYSTEM, id="agent-failures"),
        subject=SubjectIdentity(type=SubjectIdentityType.AGENT, id=AGENT_ID, organization_id=ORG_ID),
        correlation_id=uuid4(),
        payload={
            "organization_id": str(ORG_ID),
            "agent_id": str(AGENT_ID),
            "agent_name": "Ada",
            "runtime": "hermes",
            "failure_code": "QUOTA_EXHAUSTED",
            "send_email": True,
            **payload,
        },
    )
    context = EventDeliveryContext(
        delivery_id=uuid4(),
        event_id=event.event_id,
        handler_name=AGENT_FAILURE_EMAIL_HANDLER,
        attempt_count=1,
        correlation_id=event.correlation_id,
        organization_id=ORG_ID,
    )
    return event, context


def test_a_crash_is_its_own_email_and_does_not_say_the_agent_is_still_down():
    client = _Client()

    _handler(_Repository(OWNER), client).handle(*_event(AGENT_CRASHED, crash_reason="out_of_memory"))

    (email,) = client.sent
    assert_that(email.subject, equal_to("Ada ran out of memory"))
    assert_that(email.html_part, contains_string("may already be running again"))


def test_the_owner_is_told_why_the_agent_is_down_with_a_link_to_it():
    client = _Client()

    _handler(_Repository(OWNER), client).handle(*_event())

    (email,) = client.sent
    html = email.html_part
    assert_that((email.to_email, email.subject), equal_to((OWNER.email, "Ada isn't running")))
    assert_that(html, contains_string("run out of resource quota"))
    assert_that(html, contains_string(AGENT_LINK))
    assert_that(html, contains_string("You received this because you own Ada."))


def test_a_bot_owner_is_told_their_bot_is_affected_without_a_link_they_may_not_open():
    client = _Client()

    _handler(_Repository(BOT_OWNER), client).handle(*_event())

    (email,) = client.sent
    html = email.html_part
    assert_that(html, contains_string("You received this because you own a Bot that runs in Ada."))
    assert_that(html, is_not(contains_string(AGENT_LINK)))


def test_a_failure_inside_the_hour_sends_nothing():
    client = _Client()

    _handler(_Repository(OWNER), client).handle(*_event(send_email=False))

    assert_that(client.sent, empty())


@pytest.mark.parametrize(
    ("failure", "raised"),
    [
        (RetryableEmailSendingException("429", email=OWNER.email), RetryableEventHandlerError),
        (TerminalEmailSendingException("400", email=OWNER.email), TerminalEventHandlerError),
        (RuntimeError("unexpected"), RetryableEventHandlerError),
    ],
)
def test_a_retry_emails_only_the_people_the_first_try_missed(failure, raised):
    repository = _Repository(OWNER, BOT_OWNER)
    client = _Client({OWNER.email: failure})
    event, context = _event()

    with pytest.raises(raised):
        _handler(repository, client).handle(event, context)
    client.failures = {}
    _handler(repository, client).handle(event, context)

    assert_that([email.to_email for email in client.sent], equal_to([BOT_OWNER.email, OWNER.email]))


def test_a_stop_caused_by_a_failure_sends_no_stopped_email():
    client = _Client()
    repository = _Repository(OWNER, failures_only=False)
    handler = AgentLifecycleEmailHandler(
        repository=cast(AgentRepository, repository),
        email_service=EmailService(config=CONFIG, client=cast(EmailClient, client)),
        config=CONFIG,
    )

    handler.handle(*_event(AGENT_STOPPED, new_status=AgentStatus.ERROR.value))
    assert_that(client.sent, empty())

    handler.handle(*_event(AGENT_STOPPED, new_status=AgentStatus.STOPPED.value))
    assert_that([email.subject for email in client.sent], equal_to(["Agent Ada stopped"]))
