"""Agent volume alerts (AF-543): each Agent's volume is recorded on every pass, and a
volume reaching a higher level than last alerted is published once.

The figures come from environment health's own measurement, so the levels (75% and 90%)
and what counts as not measured are the page's; these tests cover what is recorded and
when an alert goes out.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import cast
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
from hamcrest import assert_that, contains_exactly, contains_string, equal_to, has_length, none, not_none

from api.domains.agents.event_handlers import AgentVolumeEmailHandler, _format_size
from api.domains.agents.models import AgentStatus
from api.domains.agents.repository import AgentRepository
from api.domains.agents.volume_alerts import AgentVolumeAlertService, VolumeAlertPassError
from api.domains.environment_health.models import (
    AgentRefRead,
    NotMeasuredReason,
    VolumeGroup,
    VolumeUsageLevel,
    VolumeUsageRead,
    VolumeUsageSource,
)
from api.domains.events.catalog import AGENT_VOLUME_NEARLY_FULL
from api.domains.events.handlers import RetryableEventHandlerError, TerminalEventHandlerError
from api.domains.rbac.catalog import PermissionKey
from api.infrastructure.email.exceptions import RetryableEmailSendingException

_GiB = 1024**3
_ORGANIZATION_ID = uuid4()


@dataclass
class FakeAgentRepository:
    """The read and the one write per Agent the pass makes: its figures and, with them, its alert."""

    agents: list[SimpleNamespace]
    writes: list[tuple[UUID, dict]] = field(default_factory=list)
    events: list = field(default_factory=list)
    # Agent ids whose next write fails, as a database error would.
    failing: set[UUID] = field(default_factory=set)
    # Agent ids whose volume was replaced since the pass read them.
    moved: set[UUID] = field(default_factory=set)

    def list_volume_alert_targets(self) -> list[SimpleNamespace]:
        return self.agents

    def record_volume_state(self, agent_id: UUID, *, as_of=None, event=None, **values) -> list[UUID] | None:
        if agent_id in self.failing:
            self.failing.discard(agent_id)
            raise RuntimeError("connection reset")
        if as_of is not None and agent_id in self.moved:
            return None
        self.writes.append((agent_id, values))
        agent = next(agent for agent in self.agents if agent.id == agent_id)
        for name, value in values.items():
            setattr(agent, name, value)
        if event is None:
            return []
        self.events.append(event)
        return [uuid4()]


def _agent(status: AgentStatus = AgentStatus.RUNNING, alerted: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid4(),
        organization_id=_ORGANIZATION_ID,
        name="Ada",
        status=status,
        volume_used_bytes=None,
        volume_available_bytes=None,
        volume_measured_at=None,
        volume_not_measured=None,
        volume_alerted_level=alerted,
    )


def _measured(agent, ratio: float, *, last_measured_at: datetime | None = None) -> VolumeUsageRead:
    used = int(ratio * _GiB)
    level = (
        VolumeUsageLevel.CRITICAL
        if ratio >= 0.9
        else VolumeUsageLevel.WARNING
        if ratio >= 0.75
        else VolumeUsageLevel.OK
    )
    return VolumeUsageRead(
        name=f"agent-{agent.id}",
        group=VolumeGroup.STOPPED_AGENTS if last_measured_at else VolumeGroup.ACTIVE_AGENTS,
        agent=AgentRefRead(agent_id=agent.id, organization_id=agent.organization_id),
        size_bytes=_GiB,
        used_bytes=used,
        available_bytes=_GiB - used,
        used_ratio=ratio,
        level=level,
        source=VolumeUsageSource.AGENT,
        last_measured_at=last_measured_at,
    )


def _not_measured(agent, reason: NotMeasuredReason) -> VolumeUsageRead:
    return VolumeUsageRead(
        name=f"agent-{agent.id}",
        group=VolumeGroup.ACTIVE_AGENTS,
        agent=AgentRefRead(agent_id=agent.id, organization_id=agent.organization_id),
        level=VolumeUsageLevel.NOT_MEASURED,
        not_measured=reason,
    )


def _service(agents, *readings) -> tuple[AgentVolumeAlertService, FakeAgentRepository]:
    """A pass per reading: each is what environment health measures on that pass."""
    repository = FakeAgentRepository(agents)
    environment_health = MagicMock()
    environment_health.agent_volume_usage.side_effect = list(readings)
    service = AgentVolumeAlertService(
        repository=cast(AgentRepository, repository),
        environment_health=environment_health,
        event_delivery_dispatcher=MagicMock(),
    )
    return service, repository


def _levels(crossings) -> list[str]:
    return [crossing.level for crossing in crossings]


def test_a_volume_close_to_full_is_alerted_once_and_its_figures_recorded():
    ada = _agent()
    service, _ = _service([ada], {ada.id: _measured(ada, 0.8)}, {ada.id: _measured(ada, 0.8)})
    first = service.check_volume_alerts()
    second = service.check_volume_alerts()
    assert_that(_levels(first), contains_exactly("warning"))
    assert_that(second, equal_to([]))
    assert_that(ada.volume_alerted_level, equal_to("warning"))
    assert_that(ada.volume_used_bytes, equal_to(int(0.8 * _GiB)))
    assert_that(ada.volume_available_bytes, equal_to(_GiB - int(0.8 * _GiB)))
    assert_that(ada.volume_measured_at, not_none())
    assert_that(ada.volume_not_measured, none())


def test_filling_further_alerts_again_at_the_critical_level():
    ada = _agent()
    service, _ = _service([ada], {ada.id: _measured(ada, 0.8)}, {ada.id: _measured(ada, 0.95)})
    assert_that(_levels(service.check_volume_alerts()), contains_exactly("warning"))
    assert_that(_levels(service.check_volume_alerts()), contains_exactly("critical"))


def test_a_volume_straight_to_critical_is_alerted_once_at_critical():
    ada = _agent()
    service, _ = _service([ada], {ada.id: _measured(ada, 0.95)}, {ada.id: _measured(ada, 0.8)})
    assert_that(_levels(service.check_volume_alerts()), contains_exactly("critical"))
    # Easing back to the warning level is not news.
    assert_that(service.check_volume_alerts(), equal_to([]))


def test_dropping_back_below_70_percent_rearms_the_alert():
    ada = _agent()
    service, _ = _service(
        [ada], {ada.id: _measured(ada, 0.8)}, {ada.id: _measured(ada, 0.5)}, {ada.id: _measured(ada, 0.8)}
    )
    assert_that(_levels(service.check_volume_alerts()), contains_exactly("warning"))
    assert_that(service.check_volume_alerts(), equal_to([]))
    assert_that(ada.volume_alerted_level, none())
    assert_that(_levels(service.check_volume_alerts()), contains_exactly("warning"))


def test_a_volume_hovering_around_the_warning_level_is_alerted_once():
    # Re-arming only below 70% keeps a volume going 75.1% -> 74.9% -> 75.1% from emailing each time.
    ada = _agent()
    service, _ = _service([ada], *({ada.id: _measured(ada, ratio)} for ratio in (0.751, 0.749, 0.751, 0.72, 0.751)))
    fired = [crossing for _ in range(5) for crossing in service.check_volume_alerts()]
    assert_that(_levels(fired), contains_exactly("warning"))
    assert_that(ada.volume_alerted_level, equal_to("warning"))


def test_a_volume_replaced_while_the_pass_ran_is_neither_recorded_nor_alerted():
    # A storage move that finished mid-pass forgot the old volume; its figures must not come back.
    ada = _agent()
    service, repository = _service([ada], {ada.id: _measured(ada, 0.95)})
    repository.moved.add(ada.id)
    assert_that(service.check_volume_alerts(), equal_to([]))
    assert_that(repository.events, equal_to([]))
    assert_that(ada.volume_alerted_level, none())


def test_a_volume_that_cannot_be_measured_is_recorded_as_such_and_never_rearms():
    ada = _agent()
    service, _ = _service(
        [ada],
        {ada.id: _measured(ada, 0.8)},
        {ada.id: _not_measured(ada, NotMeasuredReason.SIZE_NOT_ENFORCED)},
        {ada.id: _measured(ada, 0.8)},
    )
    service.check_volume_alerts()
    assert_that(service.check_volume_alerts(), equal_to([]))
    assert_that(ada.volume_not_measured, equal_to("size_not_enforced"))
    assert_that(ada.volume_used_bytes, none())
    assert_that(ada.volume_alerted_level, equal_to("warning"))
    assert_that(service.check_volume_alerts(), equal_to([]))


def test_an_agent_with_no_volume_reading_is_recorded_as_not_mounted():
    ada = _agent()
    service, _ = _service([ada], {})
    service.check_volume_alerts()
    assert_that(ada.volume_not_measured, equal_to("not_mounted"))
    assert_that(ada.volume_measured_at, none())


def test_a_stopped_agents_last_figure_is_recorded_with_its_time_but_never_alerts():
    # Nothing fills a stopped Agent's volume, so its last figure is not news.
    cy = _agent(status=AgentStatus.STOPPED)
    taken = datetime(2026, 12, 6, 9, 30, tzinfo=UTC)
    service, repository = _service([cy], {cy.id: _measured(cy, 0.95, last_measured_at=taken)})
    assert_that(service.check_volume_alerts(), equal_to([]))
    assert_that(repository.events, equal_to([]))
    assert_that(cy.volume_measured_at, equal_to(taken))
    assert_that(cy.volume_used_bytes, equal_to(int(0.95 * _GiB)))
    assert_that(cy.volume_alerted_level, none())


def test_a_failed_write_records_neither_the_alert_nor_its_level_and_both_go_out_on_the_next_pass():
    # The alert and its level are one write: neither is kept without the other, so a
    # failure can delay an alert but never send it twice.
    ada = _agent()
    service, repository = _service([ada], {ada.id: _measured(ada, 0.8)}, {ada.id: _measured(ada, 0.8)})
    repository.failing.add(ada.id)
    with pytest.raises(VolumeAlertPassError):
        service.check_volume_alerts()
    assert_that((ada.volume_alerted_level, repository.events), equal_to((None, [])))
    assert_that(_levels(service.check_volume_alerts()), contains_exactly("warning"))
    assert_that(repository.events, has_length(1))


def test_one_agent_that_cannot_be_written_does_not_stop_the_others():
    ada, bo = _agent(), _agent()
    service, repository = _service([ada, bo], {ada.id: _measured(ada, 0.8), bo.id: _measured(bo, 0.95)})
    repository.failing.add(ada.id)
    with pytest.raises(VolumeAlertPassError):
        service.check_volume_alerts()
    assert_that(bo.volume_alerted_level, equal_to("critical"))
    assert_that(repository.events, has_length(1))


def test_a_failed_measurement_records_nothing():
    ada = _agent(alerted="warning")
    repository = FakeAgentRepository([ada])
    environment_health = MagicMock()
    environment_health.agent_volume_usage.side_effect = RuntimeError("Prometheus request failed")
    service = AgentVolumeAlertService(
        repository=cast(AgentRepository, repository),
        environment_health=environment_health,
        event_delivery_dispatcher=MagicMock(),
    )
    with pytest.raises(RuntimeError):
        service.check_volume_alerts()
    assert_that(repository.writes, equal_to([]))
    assert_that(ada.volume_alerted_level, equal_to("warning"))


def test_the_alert_carries_the_agent_and_its_figures():
    ada = _agent()
    service, repository = _service([ada], {ada.id: _measured(ada, 0.92)})
    (crossing,) = service.check_volume_alerts()
    (event,) = repository.events
    assert_that(event.event_name, equal_to(AGENT_VOLUME_NEARLY_FULL))
    assert_that(event.organization_id, equal_to(_ORGANIZATION_ID))
    assert_that(event.payload["level"], equal_to("critical"))
    assert_that(crossing.agent_id, equal_to(ada.id))
    assert_that(crossing.organization_id, equal_to(_ORGANIZATION_ID))
    assert_that(crossing.agent_name, equal_to("Ada"))
    assert_that(crossing.used_bytes, equal_to(int(0.92 * _GiB)))
    assert_that(crossing.used_ratio, equal_to(0.92))


# --- the email -------------------------------------------------------------------------


def _handler(*, recipients=(("owner@example.com", "Olu"), ("admin@example.com", None)), deleted=False, already=()):
    repository = MagicMock()
    repository.get_by_id.return_value = None if deleted else SimpleNamespace(id=uuid4(), name="Ada")
    repository.find_notified_lifecycle_email_recipients.return_value = set(already)
    organizations = MagicMock()
    organizations.get_name.return_value = "Acme"
    organizations.recipients_with_permission.return_value = list(recipients)
    config = MagicMock(web_app_url="https://app.example.com")
    return AgentVolumeEmailHandler(
        repository=repository,
        email_service=MagicMock(),
        organization_lookup=organizations,
        config=config,
    )


def _event(level="warning", used=int(0.8 * 20 * _GiB), size=20 * _GiB):
    return MagicMock(
        event_name=AGENT_VOLUME_NEARLY_FULL,
        organization_id=_ORGANIZATION_ID,
        payload={
            "organization_id": str(_ORGANIZATION_ID),
            "agent_id": "01a0a1ce-0000-7000-8000-00000000a9e7",
            "level": level,
            "used_bytes": used,
            "available_bytes": size - used,
            "used_ratio": used / size,
            "subject_display": "Ada",
        },
    )


def _sent(handler) -> list[dict]:
    return [call.kwargs for call in handler.email_service.send_agent_volume_email.call_args_list]


def test_those_who_can_change_its_storage_are_told_an_agent_is_running_low():
    handler = _handler()
    handler.handle(_event(), MagicMock())
    handler.organization_lookup.recipients_with_permission.assert_called_once_with(
        _ORGANIZATION_ID, PermissionKey.AGENT_SIZE_MANAGE
    )
    emails = _sent(handler)
    assert_that([email["receiver_email"] for email in emails], equal_to(["owner@example.com", "admin@example.com"]))
    assert_that(emails[0]["headline"], equal_to("Ada is running low on storage"))
    assert_that(
        emails[0]["body"],
        equal_to(
            "Ada in Acme has used 80% of its storage (16 GiB of 20 GiB). "
            "Once it's full, Ada can't save anything new. You can give it more storage in its settings."
        ),
    )
    assert_that(
        emails[0]["link"],
        equal_to(
            f"https://app.example.com/dashboard/{_ORGANIZATION_ID}/agents/"
            "01a0a1ce-0000-7000-8000-00000000a9e7/configuration?section=profile"
        ),
    )
    assert_that(emails[0]["reason"], equal_to("You received this because you can change Agents' storage in Acme."))


def test_a_nearly_full_volume_says_so_and_rounds_small_figures_to_mib():
    handler = _handler()
    handler.handle(_event("critical", used=int(0.95 * _GiB), size=_GiB), MagicMock())
    (email, _) = _sent(handler)
    assert_that(email["headline"], equal_to("Ada is almost out of storage"))
    assert_that(email["body"].startswith("Ada in Acme has used 95% of its storage (973 MiB of 1 GiB)."), equal_to(True))


def test_an_agent_deleted_since_is_not_emailed_about():
    handler = _handler(deleted=True)
    handler.handle(_event(), MagicMock())
    assert_that(_sent(handler), equal_to([]))


def test_a_retry_skips_whoever_was_already_emailed():
    handler = _handler(already=["owner@example.com"])
    handler.handle(_event(), MagicMock())
    assert_that([email["receiver_email"] for email in _sent(handler)], equal_to(["admin@example.com"]))


def test_a_send_that_may_succeed_later_is_retried_and_the_rest_still_sent():
    handler = _handler()
    handler.email_service.send_agent_volume_email.side_effect = [
        RetryableEmailSendingException("busy", email="owner@example.com"),
        None,
    ]
    with pytest.raises(RetryableEventHandlerError):
        handler.handle(_event(), MagicMock())
    handler.repository.record_lifecycle_email_recipient_notified.assert_called_once()
    assert_that(
        handler.repository.record_lifecycle_email_recipient_notified.call_args.args[1], equal_to("admin@example.com")
    )


def test_an_event_without_an_organization_cannot_be_delivered():
    event = _event()
    event.organization_id = None
    with pytest.raises(TerminalEventHandlerError):
        _handler().handle(event, MagicMock())


def test_a_receipt_that_cannot_be_written_still_lets_the_others_be_emailed_and_retries():
    handler = _handler()
    handler.repository.record_lifecycle_email_recipient_notified.side_effect = [RuntimeError("db down"), None]

    with pytest.raises(RetryableEventHandlerError):
        handler.handle(_event(), MagicMock())

    assert_that([email["receiver_email"] for email in _sent(handler)], has_length(2))


def test_a_warning_never_reads_as_the_critical_figure():
    handler = _handler()
    handler.handle(_event(level="warning", used=int(0.897 * 20 * _GiB)), MagicMock())
    assert_that(_sent(handler)[0]["body"], contains_string("has used 89% of its storage"))


def test_a_size_just_under_a_gibibyte_reads_as_one():
    assert_that(_format_size(1024**3 - 512 * 1024), equal_to("1 GiB"))
