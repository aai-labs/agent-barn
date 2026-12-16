from datetime import UTC, datetime, timedelta

from hamcrest import assert_that, empty, equal_to, none, not_none

from api.domains.agents.health_check import AgentHealthCheckService
from api.domains.agents.models import AgentStatus
from api.domains.agents.repository import AgentRepository
from api.domains.events.catalog import AGENT_CRASHED
from api.infrastructure.kubernetes.client import PodHealth
from api.tests.core.givenpy import given
from api.tests.integration.test_agent_bots import _GIVEN, _k8s, _parent_with_bots, _stored
from api.tests.integration.test_agent_failure_events import _change, _events


def _now() -> datetime:
    return datetime.now(UTC)


def _check(context, pod: PodHealth, served: list[str] | None = None) -> list[tuple[str, str, bool]]:
    k8s = _k8s(context)
    k8s.get_pods_health.side_effect = lambda names, namespace: dict.fromkeys(names, pod)
    k8s.fetch_agent_healthz.return_value = {"status": "ok"} if served is None else {"served_bots": served}
    context.injector.get(AgentHealthCheckService).check()
    return [
        (event.payload["agent_id"], event.payload["crash_reason"], event.payload["send_email"])
        for event in _events(context, AGENT_CRASHED)
    ]


def _running(context) -> str:
    for agent in (context.parent, *context.bots):
        _change(context, agent.id, status=AgentStatus.RUNNING, exits_seen_until=_now() - timedelta(hours=1))
    return str(context.parent.id)


def _exit(minutes: int = 1) -> PodHealth:
    return PodHealth(ready=True, exited_at=_now() - timedelta(minutes=minutes), exit_code=1, exit_reason="Error")


def test_a_crash_is_reported_once_and_leaves_the_agent_running():
    with given([*_GIVEN, _parent_with_bots()]) as context:
        agent_id = _running(context)
        before = _stored(context, agent_id)
        pod = _exit()

        assert_that(_check(context, pod), equal_to([(agent_id, "exited", True)]))
        assert_that(len(_check(context, pod)), equal_to(1))

        stored = _stored(context, agent_id)
        assert_that((stored.status, stored.updated_at), equal_to((AgentStatus.RUNNING, before.updated_at)))
        assert_that(stored.crashed_since, not_none())
        assert_that(stored.failure_emailed_at, not_none())


def test_a_crash_within_the_hour_of_a_failure_email_is_not_emailed():
    with given([*_GIVEN, _parent_with_bots()]) as context:
        agent_id = _running(context)
        _change(context, context.parent.id, failure_emailed_at=_now() - timedelta(minutes=30))

        assert_that(_check(context, _exit()), equal_to([(agent_id, "exited", False)]))


def test_agents_stopped_updated_or_locked_are_left_alone():
    with given([*_GIVEN, _parent_with_bots()]) as context:
        agent_id = _running(context)
        with context.injector.get(AgentRepository).lifecycle_lock(context.parent.id):
            assert_that(_check(context, _exit()), empty())
        _change(context, context.parent.id, managed_update_heartbeat_at=_now())
        assert_that(_check(context, _exit()), empty())

        context.injector.get(AgentRepository).release_managed_update(context.parent.id)
        assert_that(_check(context, _exit()), empty())

        _change(context, context.parent.id, status=AgentStatus.STOPPED)
        assert_that(_check(context, PodHealth(waiting_reason="CrashLoopBackOff")), empty())
        assert_that(_stored(context, agent_id).crashed_since, none())


def test_only_the_bot_its_ready_pod_does_not_serve_is_reported():
    with given([*_GIVEN, _parent_with_bots(1, 2)]) as context:
        _running(context)
        served, missing = (str(bot.id) for bot in context.bots)

        assert_that(_check(context, PodHealth(ready=True)), empty())
        assert_that(_check(context, PodHealth(ready=True), [served]), equal_to([(missing, "bot_not_running", True)]))
