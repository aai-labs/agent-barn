"""Agent volume alerts (AF-543): record how full each Agent's volume is, and tell its
Organization once it reaches a level it has not been alerted at.

Run by the volume alerts CronJob. Each Agent's volume is measured by environment health, as its
page measures it, so the levels (warning at 75%, critical at 90%) and what counts as not
measured are the page's own. Slack hears of the same volumes from the monitoring chart's
`AgentVolumeNearlyFull` rule; this pass is the Organization's side. The same CronJob then runs
the platform's pass (environment_health/volume_alerts.py, AF-544): see `run_volume_alerts`.
"""

import argparse
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

from injector import Injector, inject, singleton

from api.core.utils import create_injector
from api.domains.agents.models import Agent
from api.domains.agents.repository import AgentRepository
from api.domains.environment_health.models import NotMeasuredReason, VolumeUsageLevel, VolumeUsageRead
from api.domains.environment_health.service import EnvironmentHealthService
from api.domains.environment_health.volume_alerts import PlatformVolumeAlertService
from api.domains.events import (
    ActorIdentity,
    ActorIdentityType,
    EventDeliveryDispatcher,
    SubjectIdentity,
    SubjectIdentityType,
)
from api.domains.events.catalog import AGENT_VOLUME_NEARLY_FULL, EVENT_REGISTRY
from api.domains.events.models import DomainEventEnvelope

logger = logging.getLogger(__name__)

# The CronJob's interval, and the local `--watch` loop's.
WATCH_INTERVAL_SECONDS = 600

# Higher is fuller; an alert goes out only for a level above the one last alerted.
_RANK = {None: 0, VolumeUsageLevel.WARNING.value: 1, VolumeUsageLevel.CRITICAL.value: 2}

# An alerted volume re-arms only once it is back under 70%, below the warning level (75%), so
# one hovering around 75% isn't emailed about on every pass that it edges over.
REARM_BELOW_RATIO = 0.70


@dataclass(frozen=True)
class AgentVolumeCrossing:
    agent_id: UUID
    organization_id: UUID
    agent_name: str
    level: str
    used_bytes: int
    available_bytes: int
    used_ratio: float


class VolumeAlertPassError(RuntimeError):
    """Some Agents could not be recorded; the rest were. The Job fails so it shows."""


@inject
@singleton
@dataclass
class AgentVolumeAlertService:
    repository: AgentRepository
    # Composed as services, never through their repositories.
    environment_health: EnvironmentHealthService
    event_delivery_dispatcher: EventDeliveryDispatcher

    def check_volume_alerts(self) -> list[AgentVolumeCrossing]:
        """Record every live Agent's volume, and publish each that reached a higher level.

        A failed measurement raises before anything is recorded: read as "not measured" it
        would clear every figure at once. Each Agent's figures, its alert and the level it was
        alerted at are one write, so a failure can delay an alert but never send it twice; a
        failure on one Agent leaves the others recorded, and the pass fails afterwards.
        """
        usage = self.environment_health.agent_volume_usage()
        now = datetime.now(UTC)
        fired: list[AgentVolumeCrossing] = []
        failed = 0
        for agent in self.repository.list_volume_alert_targets():
            try:
                crossing = self._record(agent, usage.get(agent.id), now)
            except Exception:
                logger.exception("Failed to record the volume of Agent %s", agent.id)
                failed += 1
                continue
            if crossing is not None:
                fired.append(crossing)
        if fired:
            logger.info("Agent volumes reached a new level: %s", len(fired))
        if failed:
            raise VolumeAlertPassError(f"{failed} Agent volume(s) could not be recorded")
        return fired

    def _record(self, agent: Agent, row: VolumeUsageRead | None, now: datetime) -> AgentVolumeCrossing | None:
        values = _figures(row, now)
        if row is not None and _rearms(row):
            values["volume_alerted_level"] = None
        crossing = _crossing(agent, row)
        event = None
        if crossing is not None:
            values["volume_alerted_level"] = crossing.level
            event = _event(crossing)
        delivery_ids = self.repository.record_volume_state(agent.id, as_of=agent, event=event, **values)
        if delivery_ids is None:
            logger.info("Agent %s's volume was replaced during the pass; measured afresh next time", agent.id)
            return None
        if delivery_ids:
            self.event_delivery_dispatcher.enqueue_immediate(delivery_ids)
        return crossing


def _event(crossing: AgentVolumeCrossing) -> DomainEventEnvelope:
    return EVENT_REGISTRY.build_event(
        event_name=AGENT_VOLUME_NEARLY_FULL,
        schema_version=1,
        occurred_at=datetime.now(UTC),
        organization_id=crossing.organization_id,
        actor=ActorIdentity(type=ActorIdentityType.SYSTEM, id="volume-alerts"),
        subject=SubjectIdentity(
            type=SubjectIdentityType.AGENT, id=crossing.agent_id, organization_id=crossing.organization_id
        ),
        correlation_id=uuid4(),
        payload={
            "organization_id": crossing.organization_id,
            "agent_id": crossing.agent_id,
            "level": crossing.level,
            "used_bytes": crossing.used_bytes,
            "available_bytes": crossing.available_bytes,
            "used_ratio": crossing.used_ratio,
            "subject_display": crossing.agent_name,
        },
    )


def _is_current(row: VolumeUsageRead) -> bool:
    """A reading of now, not a stopped Agent's last figure: only that one can be filling."""
    return row.last_measured_at is None and row.level != VolumeUsageLevel.NOT_MEASURED


def _rearms(row: VolumeUsageRead) -> bool:
    return _is_current(row) and row.used_ratio is not None and row.used_ratio < REARM_BELOW_RATIO


def _figures(row: VolumeUsageRead | None, now: datetime) -> dict[str, object]:
    if row is None or row.level == VolumeUsageLevel.NOT_MEASURED:
        reason = row.not_measured if row is not None and row.not_measured else NotMeasuredReason.NOT_MOUNTED
        return {
            "volume_used_bytes": None,
            "volume_available_bytes": None,
            "volume_measured_at": None,
            "volume_not_measured": reason.value,
        }
    return {
        "volume_used_bytes": row.used_bytes,
        "volume_available_bytes": row.available_bytes,
        "volume_measured_at": row.last_measured_at or now,
        "volume_not_measured": None,
    }


def _crossing(agent: Agent, row: VolumeUsageRead | None) -> AgentVolumeCrossing | None:
    if row is None or not _is_current(row) or row.level not in (VolumeUsageLevel.WARNING, VolumeUsageLevel.CRITICAL):
        return None
    if _RANK[row.level.value] <= _RANK.get(agent.volume_alerted_level, 0):
        return None
    if row.used_bytes is None or row.available_bytes is None or row.used_ratio is None:
        return None
    return AgentVolumeCrossing(
        agent_id=agent.id,
        organization_id=agent.organization_id,
        agent_name=agent.name,
        level=row.level.value,
        used_bytes=row.used_bytes,
        available_bytes=row.available_bytes,
        used_ratio=row.used_ratio,
    )


def run_volume_alerts(injector: Injector) -> None:
    """One run of the CronJob: the Agents' pass, then the platform's (AF-544). A failed pass
    doesn't keep the other from running; the run fails afterwards so the Job shows it."""
    failures: list[Exception] = []
    for pass_ in (AgentVolumeAlertService, PlatformVolumeAlertService):
        try:
            injector.get(pass_).check_volume_alerts()
        except Exception as error:
            logger.exception("The %s pass failed", pass_.__name__)
            failures.append(error)
    if failures:
        raise failures[0]


def main() -> None:
    """The `volume-alerts` CronJob, or `--watch` for local development."""
    parser = argparse.ArgumentParser(
        description="Record how full each Agent's volume is and alert its Organization, then alert "
        "Platform Administrators of platform volumes."
    )
    parser.add_argument(
        "--watch", action="store_true", help="Run immediately and every 10 minutes for local development."
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    while True:
        started = time.monotonic()
        try:
            run_volume_alerts(create_injector())
        except Exception:
            if not args.watch:
                raise
            logger.exception("The volume alerts pass failed; retrying on the next interval.")
        if not args.watch:
            return
        time.sleep(max(0, WATCH_INTERVAL_SECONDS - (time.monotonic() - started)))
