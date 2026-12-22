"""Scheduled snapshots: a restore point of every running Agent, every few hours.

`main()` is one pass: the `restore-point-schedule` job (`api/jobs_app.py`) runs it. Each run settles the snapshots already in progress, then starts snapshots
for the Agents that are due, a few at a time. Retention is the reconciler's job, so it
also runs with the schedule off.
"""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from fastapi import status
from injector import inject, singleton

from api.core.config import Config
from api.domains.restore_points.models import ACTIVE_CAPTURE_STATUSES
from api.domains.restore_points.repository import RestorePointRepository
from api.domains.restore_points.service import RestorePointService, RestorePointStorageRefused

logger = logging.getLogger(__name__)


@dataclass
class ScheduledSnapshotResult:
    in_flight: int = 0
    started: int = 0
    # Agents left for the next run because restore point storage had no room, or no Garage.
    skipped_storage: int = 0
    failed: int = 0


@inject
@singleton
@dataclass
class ScheduledSnapshotRunner:
    config: Config
    repository: RestorePointRepository
    service: RestorePointService

    def run_once(self) -> ScheduledSnapshotResult:
        result = ScheduledSnapshotResult()
        if self.config.restore_point_schedule_interval_minutes == 0:
            logger.info("Scheduled snapshots are off (RESTORE_POINT_SCHEDULE_INTERVAL_MINUTES=0).")
            return result

        result.in_flight = self._settle_in_flight()

        room = self.config.restore_point_schedule_max_concurrent - result.in_flight
        if room > 0:
            cutoff = datetime.now(UTC) - timedelta(minutes=self.config.restore_point_schedule_interval_minutes)
            # A skipped Agent writes no row, so it stays first in line. Walking past it,
            # rather than giving it a slot, keeps an Agent stuck without a pod from
            # holding back every other one.
            for agent_id in self.repository.find_agent_ids_due_a_snapshot(last_taken_before=cutoff):
                if result.started >= room:
                    break
                try:
                    if self.service.capture_scheduled(agent_id) is not None:
                        result.started += 1
                except RestorePointStorageRefused as refused:
                    result.skipped_storage += 1
                    logger.warning("Skipped the scheduled snapshot of agent %s: %s", agent_id, refused.detail)
                    # Each Agent would wait out Garage's timeout, past this job's time limit. One
                    # Agent's own broken bucket is refused the same way, and must not stop the rest.
                    if refused.status_code == status.HTTP_503_SERVICE_UNAVAILABLE and not self.service.garage_answers():
                        logger.warning("Left the other scheduled snapshots for the next run: Garage does not answer.")
                        break
                except Exception:
                    result.failed += 1
                    logger.warning("Could not start a scheduled snapshot of agent %s", agent_id, exc_info=True)

        logger.info(
            "Scheduled snapshot summary: in_flight=%s started=%s skipped_storage=%s failed=%s",
            result.in_flight,
            result.started,
            result.skipped_storage,
            result.failed,
        )
        return result

    def _settle_in_flight(self) -> int:
        """Resolve the snapshots in progress, and count those still running.

        The reconciler only reaches rows idle for many minutes, so without this a finished
        snapshot would hold a concurrency slot long after its Job is done.
        """
        for row in self.repository.find_in_flight_scheduled():
            try:
                self.service.reconcile_row(row)
            except Exception:
                logger.warning("Could not reconcile scheduled snapshot %s", row.id, exc_info=True)
        return sum(1 for row in self.repository.find_in_flight_scheduled() if row.status in ACTIVE_CAPTURE_STATUSES)


def build_runner() -> ScheduledSnapshotRunner:
    from api.core.utils import create_injector

    injector = create_injector()
    return injector.get(ScheduledSnapshotRunner)


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    build_runner().run_once()


if __name__ == "__main__":
    main()
