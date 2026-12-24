from datetime import UTC, datetime, timedelta
from types import SimpleNamespace as NS
from typing import Any

import pytest
from hamcrest import assert_that, equal_to, none

from api.domains.agents.error_messages import AgentCrashReason, friendly_pod_reason
from api.domains.agents.health_check import judge_bot, judge_pod
from api.domains.agents.models import Agent
from api.infrastructure.kubernetes.client import KubernetesClient, PodHealth

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
READY = PodHealth(ready=True)


def _ago(minutes: float) -> datetime:
    return NOW - timedelta(minutes=minutes)


def _agent(**values) -> Agent:
    fields: dict[str, Any] = {"exits_seen_until": _ago(60), "unready_since": None, "crashed_since": None, **values}
    return Agent(**fields)


def _exited(minutes: float, *, code: int = 1, reason: str = "Error", **values) -> PodHealth:
    return PodHealth(exited_at=_ago(minutes), exit_code=code, exit_reason=reason, **values)


@pytest.mark.parametrize(
    ("agent", "pod", "crash"),
    [
        ({}, READY, None),
        ({}, _exited(1, ready=True), AgentCrashReason.EXITED),
        ({}, _exited(1, code=137, reason="OOMKilled"), AgentCrashReason.OUT_OF_MEMORY),
        ({}, _exited(1, code=75), None),
        ({}, _exited(1, code=75, waiting_reason="CrashLoopBackOff"), None),
        ({"exits_seen_until": _ago(1)}, _exited(2, ready=True), None),
        ({"exits_seen_until": _ago(1)}, _exited(2, waiting_reason="CrashLoopBackOff"), AgentCrashReason.EXITED),
        ({}, PodHealth(waiting_reason="CreateContainerConfigError"), AgentCrashReason.CANNOT_START),
        ({"unready_since": _ago(2)}, PodHealth(waiting_reason="ErrImagePull"), None),
        ({"unready_since": _ago(3)}, PodHealth(waiting_reason="ImagePullBackOff"), AgentCrashReason.IMAGE_UNAVAILABLE),
        ({"unready_since": _ago(9)}, PodHealth(), None),
        ({"unready_since": _ago(10)}, PodHealth(), AgentCrashReason.NOT_READY),
        ({"crashed_since": _ago(5)}, _exited(1, ready=True), None),
    ],
)
def test_what_counts_as_a_crash(agent, pod, crash):
    assert_that(judge_pod(_agent(**agent), pod, NOW).crash, equal_to(crash))


def test_the_clock_starts_at_the_first_unready_look_and_stops_when_ready():
    assert_that(judge_pod(_agent(), PodHealth(), NOW).values, equal_to({"unready_since": NOW}))
    assert_that(judge_pod(_agent(unready_since=_ago(4)), READY, NOW).values, equal_to({"unready_since": None}))


@pytest.mark.parametrize(("minutes", "closed"), [(9, False), (10, True)])
def test_an_episode_closes_once_ready_without_an_exit_for_ten_minutes(minutes, closed):
    agent = _agent(crashed_since=_ago(minutes), exits_seen_until=_ago(minutes))

    values = judge_pod(agent, _exited(minutes, ready=True), NOW).values

    assert_that(values, equal_to({"crashed_since": None} if closed else {}))


def test_a_bot_its_pod_does_not_serve_is_one_crash_until_it_is_served():
    crash = judge_bot(_agent(), served=False, now=NOW)

    assert_that((crash.crash, crash.values), equal_to((AgentCrashReason.BOT_NOT_RUNNING, {"crashed_since": NOW})))
    assert_that(judge_bot(_agent(crashed_since=_ago(1)), served=False, now=NOW).crash, none())
    assert_that(
        judge_bot(_agent(crashed_since=_ago(1)), served=True, now=NOW).values, equal_to({"crashed_since": None})
    )


def _ended(minutes: float, reason: str):
    return NS(waiting=None, terminated=NS(finished_at=_ago(minutes), reason=reason, exit_code=137))


def _pod(phase: str = "Running", reason: str | None = None, *containers, ready: bool = True):
    return NS(
        status=NS(
            phase=phase,
            reason=reason,
            init_container_statuses=None,
            container_statuses=list(containers),
            conditions=[NS(type="Ready", status=str(ready))],
        )
    )


def test_a_restarted_container_still_shows_its_last_exit():
    running = NS(state=NS(waiting=None, terminated=None), last_state=_ended(3, "OOMKilled"))

    assert_that(
        KubernetesClient._health_of(_pod("Running", None, running)),
        equal_to(PodHealth(ready=True, exited_at=_ago(3), exit_reason="OOMKilled", exit_code=137)),
    )


def test_an_evicted_or_missing_pod_is_only_not_ready():
    stopped = NS(state=_ended(1, "Error"), last_state=None)

    assert_that(KubernetesClient._health_of(_pod("Failed", "Evicted", stopped, ready=False)), equal_to(PodHealth()))
    assert_that(KubernetesClient._health_of(None), equal_to(PodHealth()))


def test_a_memory_crash_loop_says_so_and_unknown_reasons_stay_private():
    looping = NS(state=NS(waiting=NS(reason="CrashLoopBackOff"), terminated=None), last_state=_ended(1, "OOMKilled"))
    client = KubernetesClient.__new__(KubernetesClient)

    _, reason = client._readiness_of(_pod("Running", None, looping, ready=False))

    assert_that(friendly_pod_reason(reason), equal_to("Agent keeps crashing because it runs out of memory."))
    assert_that(friendly_pod_reason("secret-name"), equal_to("Agent stopped for an unexpected reason."))
