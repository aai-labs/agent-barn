"""The idle autostop decision: when a running Agent counts as unused."""

from datetime import UTC, datetime, timedelta

import pytest
from hamcrest import assert_that, equal_to, is_, none

from api.domains.agent_settings.models import IdleAutostopPolicy
from api.domains.agents.idle_autostop import IdleAutostopSummary, is_idle, last_used_at, stops_after

NOW = datetime(2026, 12, 8, 12, tzinfo=UTC)
WEEK = IdleAutostopPolicy(enabled=True, idle_days=7)


def _ago(hours: float) -> datetime:
    return NOW - timedelta(hours=hours)


def test_the_latest_of_start_message_and_model_call_is_the_last_use():
    assert_that(last_used_at(_ago(200), [_ago(50), None], [_ago(10)]), equal_to(_ago(10)))
    assert_that(last_used_at(_ago(5), [_ago(50)], []), equal_to(_ago(5)))


def test_an_agent_whose_start_is_not_known_has_no_last_use():
    assert_that(last_used_at(None, [_ago(1)], [_ago(1)]), none())


@pytest.mark.parametrize(
    ("hours_since_use", "idle"),
    [(167.9, False), (168, True), (500, True)],
)
def test_an_agent_is_idle_once_its_window_has_passed(hours_since_use, idle):
    assert_that(is_idle(_ago(hours_since_use), WEEK, NOW), is_(idle))


def test_a_disabled_policy_never_stops_an_agent():
    assert_that(is_idle(_ago(10_000), IdleAutostopPolicy(enabled=False, idle_days=1), NOW), is_(False))


def test_an_agent_whose_start_is_not_known_is_never_idle():
    assert_that(is_idle(None, WEEK, NOW), is_(False))


def test_the_organizations_window_decides():
    day = IdleAutostopPolicy(enabled=True, idle_days=1)
    assert_that(is_idle(_ago(25), day, NOW), is_(True))
    assert_that(is_idle(_ago(25), WEEK, NOW), is_(False))


def test_an_agent_stops_its_window_after_its_last_use():
    assert_that(stops_after(_ago(10), WEEK), equal_to(_ago(10) + timedelta(days=7)))


def test_there_is_no_stop_ahead_when_the_policy_is_off_or_the_start_unknown():
    assert_that(stops_after(_ago(10), IdleAutostopPolicy(enabled=False, idle_days=7)), none())
    assert_that(stops_after(None, WEEK), none())


@pytest.mark.parametrize(
    ("stopped", "failures", "failed"),
    [(0, 0, False), (2, 1, False), (0, 3, True)],
)
def test_a_run_fails_only_when_nothing_could_be_stopped_and_something_failed(stopped, failures, failed):
    summary = IdleAutostopSummary(checked=5, stopped=stopped, busy=0, failures=failures)
    assert_that(summary.failed, is_(failed))
