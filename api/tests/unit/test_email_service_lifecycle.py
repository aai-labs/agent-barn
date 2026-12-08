from types import SimpleNamespace
from typing import cast
from unittest.mock import patch

from hamcrest import assert_that, calling, contains_string, equal_to, is_not, raises

from api.core.config import Config
from api.infrastructure.email.client import EmailClient
from api.infrastructure.email.exceptions import TerminalEmailSendingException
from api.infrastructure.email.service import EmailService


def _service() -> EmailService:
    return EmailService(
        config=cast(
            Config,
            SimpleNamespace(email_from_name="Agent Barn", is_email_delivery_enabled=True),
        ),
        client=cast(EmailClient, SimpleNamespace(send=lambda email: email)),
    )


def _send():
    return _service().send_agent_lifecycle_email(
        receiver_email="a@example.com",
        receiver_name="A",
        agent_name="watcher",
        lifecycle_action="started",
    )


def test_missing_template_file_is_terminal():
    with patch(
        "api.infrastructure.email.service.read_template",
        side_effect=FileNotFoundError("agent-lifecycle-template.mjml"),
    ):
        assert_that(calling(_send), raises(TerminalEmailSendingException))


def test_malformed_template_syntax_is_terminal():
    with patch("api.infrastructure.email.service.read_template", return_value="{% if %}"):
        assert_that(calling(_send), raises(TerminalEmailSendingException))


def test_mjml_rendering_failure_is_terminal():
    with patch("api.infrastructure.email.service.mjml_to_html", side_effect=ValueError("bad mjml")):
        assert_that(calling(_send), raises(TerminalEmailSendingException))


def _sent(**kwargs):
    sent = []
    service = EmailService(
        config=cast(Config, SimpleNamespace(email_from_name="Agent Barn", is_email_delivery_enabled=True)),
        client=cast(EmailClient, SimpleNamespace(send=sent.append)),
    )
    service.send_agent_lifecycle_email(
        receiver_email="a@example.com", receiver_name="A", agent_name="watcher", lifecycle_action="stopped", **kwargs
    )
    (email,) = sent
    return email


def test_an_idle_stop_says_why_and_links_to_the_agent():
    email = _sent(idle_days=7, link="https://app.test/dashboard/org/agents/agent")

    assert_that(email.subject, equal_to("Agent watcher stopped after 7 days unused"))
    assert_that(email.html_part, contains_string("nobody had used it for 7 days"))
    assert_that(email.html_part, contains_string("won't answer messages or run its schedules"))
    assert_that(email.html_part, contains_string('href="https://app.test/dashboard/org/agents/agent"'))


def test_a_one_day_window_reads_as_one_day():
    email = _sent(idle_days=1, link="https://app.test/a")

    assert_that(email.subject, equal_to("Agent watcher stopped after 1 day unused"))
    assert_that(email.html_part, contains_string("nobody had used it for 1 day."))


def test_any_other_stop_keeps_the_plain_email():
    email = _sent()

    assert_that(email.subject, equal_to("Agent watcher stopped"))
    assert_that(email.html_part, contains_string("has stopped."))
    assert_that(email.html_part, is_not(contains_string("nobody had used it")))
    assert_that(email.html_part, is_not(contains_string("Open agent")))
