"""Agent volume alerts (AF-543): each Agent's volume is recorded on every pass, and a
volume reaching a higher level than last alerted is published once.

The figures come from environment health's own measurement, so the levels (75% and 90%)
and what counts as not measured are the page's; these tests cover what is recorded and
when an alert goes out.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

import pytest
from hamcrest import assert_that, contains_exactly, equal_to, none, not_none

from api.domains.agents.models import AgentStatus
from api.domains.agents.volume_alerts import AgentVolumeAlertService
from api.domains.environment_health.models import (
    AgentRefRead,
    NotMeasuredReason,
    VolumeGroup,
    VolumeUsageLevel,
    VolumeUsageRead,
    VolumeUsageSource,
)

_GiB = 1024**3
_ORGANIZATION_ID = uuid4()


@dataclass
class FakeAgentRepository:
    """The two reads and the one targeted write the pass makes."""

    agents: list[SimpleNamespace]
    writes: list[tuple[UUID, dict]] = field(default_factory=list)

    def list_volume_alert_targets(self) -> list[SimpleNamespace]:
        return self.agents

    def record_volume_state(self, agent_id: UUID, **values) -> None:
        self.writes.append((agent_id, values))
        agent = next(agent for agent in self.agents if agent.id == agent_id)
        for name, value in values.items():
            setattr(agent, name, value)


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
        repository=repository,
        environment_health=environment_health,
        event_delivery_dispatcher=MagicMock(),
    )
    return service, repository


def _levels(crossings) -> list[str]:
    return [crossing.level for crossing in crossings]


def test_a_volume_close_to_full_is_alerted_once_and_its_figures_recorded():
    ada = _agent()
    service, _ = _service([ada], {ada.id: _measured(ada, 0.8)}, {ada.id: _measured(ada, 0.8)})
    with patch.object(service, "_publish", return_value=True):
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
    with patch.object(service, "_publish", return_value=True):
        assert_that(_levels(service.check_volume_alerts()), contains_exactly("warning"))
        assert_that(_levels(service.check_volume_alerts()), contains_exactly("critical"))


def test_a_volume_straight_to_critical_is_alerted_once_at_critical():
    ada = _agent()
    service, _ = _service([ada], {ada.id: _measured(ada, 0.95)}, {ada.id: _measured(ada, 0.8)})
    with patch.object(service, "_publish", return_value=True):
        assert_that(_levels(service.check_volume_alerts()), contains_exactly("critical"))
        # Easing back to the warning level is not news.
        assert_that(service.check_volume_alerts(), equal_to([]))


def test_dropping_back_below_the_warning_level_rearms_the_alert():
    ada = _agent()
    service, _ = _service(
        [ada], {ada.id: _measured(ada, 0.8)}, {ada.id: _measured(ada, 0.5)}, {ada.id: _measured(ada, 0.8)}
    )
    with patch.object(service, "_publish", return_value=True):
        assert_that(_levels(service.check_volume_alerts()), contains_exactly("warning"))
        assert_that(service.check_volume_alerts(), equal_to([]))
        assert_that(ada.volume_alerted_level, none())
        assert_that(_levels(service.check_volume_alerts()), contains_exactly("warning"))


def test_a_volume_that_cannot_be_measured_is_recorded_as_such_and_never_rearms():
    ada = _agent()
    service, _ = _service(
        [ada],
        {ada.id: _measured(ada, 0.8)},
        {ada.id: _not_measured(ada, NotMeasuredReason.SIZE_NOT_ENFORCED)},
        {ada.id: _measured(ada, 0.8)},
    )
    with patch.object(service, "_publish", return_value=True):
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
    service, _ = _service([cy], {cy.id: _measured(cy, 0.95, last_measured_at=taken)})
    with patch.object(service, "_publish", return_value=True) as publish:
        assert_that(service.check_volume_alerts(), equal_to([]))
    publish.assert_not_called()
    assert_that(cy.volume_measured_at, equal_to(taken))
    assert_that(cy.volume_used_bytes, equal_to(int(0.95 * _GiB)))
    assert_that(cy.volume_alerted_level, none())


def test_a_failed_publish_is_not_recorded_and_goes_out_on_the_next_pass():
    ada = _agent()
    service, _ = _service([ada], {ada.id: _measured(ada, 0.8)}, {ada.id: _measured(ada, 0.8)})
    with patch.object(service, "_publish", side_effect=[False, True]):
        assert_that(service.check_volume_alerts(), equal_to([]))
        assert_that(ada.volume_alerted_level, none())
        assert_that(_levels(service.check_volume_alerts()), contains_exactly("warning"))


def test_a_failed_measurement_records_nothing():
    ada = _agent(alerted="warning")
    repository = FakeAgentRepository([ada])
    environment_health = MagicMock()
    environment_health.agent_volume_usage.side_effect = RuntimeError("Prometheus request failed")
    service = AgentVolumeAlertService(
        repository=repository, environment_health=environment_health, event_delivery_dispatcher=MagicMock()
    )
    with pytest.raises(RuntimeError):
        service.check_volume_alerts()
    assert_that(repository.writes, equal_to([]))
    assert_that(ada.volume_alerted_level, equal_to("warning"))


def test_the_alert_carries_the_agent_and_its_figures():
    ada = _agent()
    service, _ = _service([ada], {ada.id: _measured(ada, 0.92)})
    with patch.object(service, "_publish", return_value=True):
        (crossing,) = service.check_volume_alerts()
    assert_that(crossing.agent_id, equal_to(ada.id))
    assert_that(crossing.organization_id, equal_to(_ORGANIZATION_ID))
    assert_that(crossing.agent_name, equal_to("Ada"))
    assert_that(crossing.used_bytes, equal_to(int(0.92 * _GiB)))
    assert_that(crossing.used_ratio, equal_to(0.92))
