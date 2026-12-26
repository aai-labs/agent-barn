from datetime import UTC, datetime, timedelta
from uuid import UUID

from hamcrest import assert_that, empty, equal_to, none, not_none

from api.domains.agents.health_check import AgentHealthCheckService
from api.domains.agents.models import AgentStatus
from api.domains.agents.repository import AgentRepository
from api.domains.communications.delivery_repository import CommunicationDeliveryRepository
from api.domains.communications.models import (
    CommunicationConnection,
    CommunicationDelivery,
    CommunicationSender,
    ConversationLocation,
    NormalizedCommunicationEnvelope,
)
from api.domains.events.catalog import AGENT_CRASHED
from api.infrastructure.kubernetes.client import PodHealth
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.tests.core.givenpy import given
from api.tests.integration.test_agent_bots import _GIVEN, _k8s, _parent_with_bots, _stored
from api.tests.integration.test_agent_failure_events import _change, _events, _session
from api.tests.integration.test_agent_model_cutoff import _restoring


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
        with _restoring(context, context.parent.id):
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


def _web_messages(context, agent_id) -> tuple[UUID, UUID]:
    delegate = context.injector.get(PostgresRepositoryDelegate)
    connection = CommunicationConnection(
        organization_id=context.parent.organization_id,
        agent_id=agent_id,
        platform_key="web",
        display_name="Web Chat",
        credentials_encrypted="unused",
    )
    delegate.save(connection)
    repository = context.injector.get(CommunicationDeliveryRepository)
    answered, waiting = (
        repository.accept_inbound(
            connection_id=connection.id,
            envelope=NormalizedCommunicationEnvelope(
                provider_message_id=f"{agent_id}-{number}",
                occurred_at=_now(),
                location=ConversationLocation(id="user", type="DM", thread_id="main"),
                sender=CommunicationSender(id="user"),
                text="hello",
            ),
        ).delivery_id
        for number in range(2)
    )
    repository.claim_next_inbound(agent_id=agent_id)
    return answered, waiting


def _age(context, *delivery_ids: UUID) -> None:
    with _session(context) as session:
        for delivery_id in delivery_ids:
            delivery = session.get_one(CommunicationDelivery, delivery_id)
            delivery.created_at = _now() - timedelta(minutes=4)
            session.add(delivery)
        session.commit()


def _codes(context, *delivery_ids: UUID) -> list[str | None]:
    with _session(context) as session:
        return [session.get_one(CommunicationDelivery, delivery_id).last_error_code for delivery_id in delivery_ids]


_DOWN_CODES = ["AGENT_INTERRUPTED", "AGENT_DOWN"]


def test_web_chat_messages_end_once_the_agent_has_been_down_long_enough():
    with given([*_GIVEN, _parent_with_bots()]) as context:
        _running(context)
        messages = _web_messages(context, context.parent.id)
        down = PodHealth(ready=False)

        _change(context, context.parent.id, unready_since=_now() - timedelta(minutes=11))
        _check(context, down)
        assert_that(_codes(context, *messages), equal_to([None, None]))

        _age(context, *messages)
        _check(context, PodHealth(ready=True))
        assert_that(_codes(context, *messages), equal_to([None, None]))

        _change(context, context.parent.id, unready_since=_now() - timedelta(minutes=4), crashed_since=None)
        _check(context, down)
        assert_that(_codes(context, *messages), equal_to([None, None]))

        _change(context, context.parent.id, crashed_since=_now() - timedelta(minutes=4))
        _check(context, down)
        assert_that(_codes(context, *messages), equal_to(_DOWN_CODES))


def test_web_chat_messages_of_an_agent_that_is_not_running_end_unless_it_is_being_changed():
    with given([*_GIVEN, _parent_with_bots()]) as context:
        _running(context)
        messages = _web_messages(context, context.parent.id)
        _age(context, *messages)
        down = PodHealth(ready=False)
        stopped_at = _now() - timedelta(minutes=4)
        _change(context, context.parent.id, status=AgentStatus.ERROR, managed_update_heartbeat_at=_now())
        _change(context, context.parent.id, updated_at=stopped_at)
        _check(context, down)
        assert_that(_codes(context, *messages), equal_to([None, None]))

        _change(context, context.parent.id, managed_update_heartbeat_at=None)
        _check(context, down)
        assert_that(_codes(context, *messages), equal_to([None, None]))

        _change(context, context.parent.id, updated_at=stopped_at)
        with context.injector.get(AgentRepository).lifecycle_lock(context.parent.id):
            _check(context, down)
        with _restoring(context, context.parent.id):
            _check(context, down)
        assert_that(_codes(context, *messages), equal_to([None, None]))

        _check(context, down)
        assert_that(_codes(context, *messages), equal_to(_DOWN_CODES))


def test_web_chat_messages_stay_when_the_agent_came_back_during_the_pass():
    with given([*_GIVEN, _parent_with_bots()]) as context:
        _running(context)
        messages = _web_messages(context, context.parent.id)
        _age(context, *messages)
        long_ago = _now() - timedelta(minutes=11)
        _change(context, context.parent.id, unready_since=long_ago, crashed_since=long_ago)
        looks = [PodHealth(ready=False)]
        k8s = _k8s(context)
        k8s.get_pods_health.side_effect = lambda names, namespace: dict.fromkeys(
            names, looks.pop() if looks else PodHealth(ready=True)
        )

        context.injector.get(AgentHealthCheckService).check()

        assert_that((looks, _codes(context, *messages)), equal_to(([], [None, None])))


def test_web_chat_messages_of_a_bot_its_pod_does_not_serve_end():
    with given([*_GIVEN, _parent_with_bots(1, 2)]) as context:
        _running(context)
        served, missing = context.bots
        kept, ended = (_web_messages(context, bot.id) for bot in (served, missing))
        _age(context, *kept, *ended)
        _change(context, missing.id, crashed_since=_now() - timedelta(minutes=4))

        _check(context, PodHealth(ready=True), [str(served.id)])

        assert_that(_codes(context, *kept), equal_to([None, None]))
        assert_that(_codes(context, *ended), equal_to(_DOWN_CODES))
