"""Move restore points still on volumes into Garage, a few at a time.

Reconciliation runs a pass every few minutes once `RESTORE_POINT_TRANSFER_ENABLED` is on;
`make transfer-restore-points` runs one by hand. Each pass settles the transfers that
finished, deletes the old volumes of restore points moved longer ago than the grace
period, and starts new transfers up to `RESTORE_POINT_TRANSFER_MAX_CONCURRENT`.
"""

import argparse
import logging
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

from injector import inject, singleton

from api.core.config import Config
from api.domains.agents.builders.restore_point import COMPONENT_LABEL, COMPONENT_LABEL_KEY
from api.domains.agents.models import AgentRestorePoint
from api.domains.restore_points.repository import RestorePointRepository
from api.domains.restore_points.service import RestorePointService, RestorePointStorageRefused, TransferOutcome
from api.infrastructure.kubernetes import KubernetesClient

logger = logging.getLogger(__name__)

# A failed transfer waits this long before its second try, twice as long before its
# third, and so on: a Garage outage is ridden out, a broken archive is not retried hourly.
_BACKOFF_BASE = timedelta(minutes=10)
_TRANSFERS_SETTING = "RESTORE_POINT_TRANSFER_ENABLED"
VOLUME_GONE_DETAIL = "The archive volume {name} is no longer in the cluster, so there is nothing to move."


@dataclass(frozen=True)
class RestorePointTransferResult:
    moved: int = 0
    failed: int = 0
    started: int = 0
    # Left for a later pass because Garage had no room for them, or could not be reached.
    skipped_storage: int = 0
    volumes_released: int = 0
    # Restore points still on a volume that stopped after their last allowed attempt.
    given_up: int = 0
    errors: int = 0


def _backing_off(row: AgentRestorePoint, now: datetime) -> bool:
    if row.transfer_attempts <= 0 or row.transfer_attempted_at is None:
        return False
    return now < row.transfer_attempted_at + _BACKOFF_BASE * 2 ** (row.transfer_attempts - 1)


def _live_volumes(k8s: KubernetesClient, namespace: str) -> set[str]:
    """Restore point volumes in the cluster, without those it is already deleting."""
    return {
        claim.metadata.name
        for claim in k8s.list_pvcs(namespace, f"{COMPONENT_LABEL_KEY}={COMPONENT_LABEL}")
        if getattr(claim.metadata, "deletion_timestamp", None) is None
    }


@inject
@singleton
@dataclass
class RestorePointTransfers:
    config: Config
    repository: RestorePointRepository
    service: RestorePointService
    k8s: KubernetesClient

    def run(self, expired: Callable[[], bool] = lambda: False) -> RestorePointTransferResult:
        """One pass. Transfers already running are settled even with transfers switched off,
        so switching off never strands a row mid-move."""
        result, running = self._settle()
        if not self.config.restore_point_transfer_enabled:
            return result
        if not expired():
            result = self._release_moved_volumes(result, expired)
        if not expired():
            result = self._start(result, running, expired)
        _, _, given_up, _ = self.repository.transfer_totals(
            max_attempts=self.config.restore_point_transfer_max_attempts
        )
        return replace(result, given_up=given_up)

    def _settle(self) -> tuple[RestorePointTransferResult, int]:
        moved = failed = running = errors = 0
        for row in self.repository.find_transferring():
            try:
                outcome = self.service.settle_transfer(row)
            except Exception:
                errors += 1
                running += 1
                logger.warning("Could not settle the transfer of restore point %s", row.id, exc_info=True)
                continue
            if outcome == TransferOutcome.MOVED:
                moved += 1
            elif outcome == TransferOutcome.FAILED:
                failed += 1
                logger.warning("The transfer of restore point %s failed", row.id)
            elif outcome == TransferOutcome.RUNNING:
                running += 1
        return RestorePointTransferResult(moved=moved, failed=failed, errors=errors), running

    def _release_moved_volumes(
        self, result: RestorePointTransferResult, expired: Callable[[], bool]
    ) -> RestorePointTransferResult:
        """Deleted only while transfers are on: switching them off is the first step of moving back."""
        grace = timedelta(days=self.config.restore_point_transfer_pvc_grace_days)
        released = errors = 0
        rows = self.repository.find_moved_volumes_due(moved_before=datetime.now(UTC) - grace)
        for row in rows:
            if expired():
                break
            try:
                if self.service.release_moved_volume(row):
                    released += 1
            except Exception:
                errors += 1
                logger.warning("Could not release the old volume of restore point %s", row.id, exc_info=True)
        return replace(result, volumes_released=released, errors=result.errors + errors)

    def _start(
        self, result: RestorePointTransferResult, running: int, expired: Callable[[], bool]
    ) -> RestorePointTransferResult:
        room = self.config.restore_point_transfer_max_concurrent - running
        if room <= 0:
            return result
        try:
            live = _live_volumes(self.k8s, self.config.k8s_namespace)
            in_flight = self.service.transfer_in_flight_bytes()
        except Exception:
            logger.warning("Could not prepare restore point transfers", exc_info=True)
            return replace(result, errors=result.errors + 1)

        started = skipped = errors = 0
        now = datetime.now(UTC)
        max_attempts = self.config.restore_point_transfer_max_attempts
        # An Agent refused once is not asked about again in this pass: each answer costs calls
        # to Garage, and a long run of them would use up the pass before other Agents' turn.
        refused_agents: set[UUID] = set()
        for row in self.repository.find_transfer_candidates(max_attempts=max_attempts):
            if started >= room or expired():
                break
            if row.pvc_name not in live:
                # Reconciliation fails a ready row whose volume is gone. A failed one is stopped
                # here. Neither trusts an empty listing.
                if live and row.pvc_name:
                    self.repository.stop_transfer_without_volume(
                        row.id,
                        row.pvc_name,
                        attempts=max_attempts,
                        error=VOLUME_GONE_DETAIL.format(name=row.pvc_name),
                    )
                continue
            if row.agent_id in refused_agents or _backing_off(row, now):
                continue
            try:
                if self.service.start_transfer(row, in_flight=in_flight):
                    started += 1
                    in_flight += row.archive_bytes or 0
            except RestorePointStorageRefused as refused:
                skipped += 1
                refused_agents.add(row.agent_id)
                self.repository.note_transfer_waiting(row.id, str(refused.detail))
                logger.warning("Left restore point %s on its volume for now: %s", row.id, refused.detail)
            except Exception:
                errors += 1
                logger.warning("Could not start the transfer of restore point %s", row.id, exc_info=True)
        return replace(result, started=started, skipped_storage=skipped, errors=result.errors + errors)


def transfers_deployed_on(k8s: KubernetesClient, namespace: str) -> bool:
    """Whether any Deployment in the namespace runs with transfers switched on. An operator's
    own settings don't say what the environment they are pointed at is doing."""
    for deployment in k8s.list_deployments(namespace):
        for container in deployment.spec.template.spec.containers:
            for env in container.env or []:
                if env.name == _TRANSFERS_SETTING and (env.value or "").strip().lower() in {"true", "1", "yes", "on"}:
                    return True
    return False


def return_to_volumes(config: Config, repository: RestorePointRepository, k8s: KubernetesClient) -> tuple[int, int]:
    """Point moved restore points back at the volumes they still hold. Refuses while transfers
    are on here or in the cluster, and when the cluster shows no restore point volumes, which
    more likely means it is the wrong one."""
    if config.restore_point_transfer_enabled or transfers_deployed_on(k8s, config.k8s_namespace):
        raise SystemExit(f"Turn {_TRANSFERS_SETTING} off and deploy first, or the restore points are moved again.")
    live = _live_volumes(k8s, config.k8s_namespace)
    if not live:
        raise SystemExit(f"No restore point volumes in {config.k8s_namespace}; nothing was changed.")
    return repository.return_moved_to_volumes(live)


def main() -> None:
    from api.core.utils import create_injector

    argparse.ArgumentParser(
        description="Run one pass moving restore points from their volumes into Garage, as reconciliation does."
    ).parse_args()
    logging.basicConfig(level=logging.INFO)
    injector = create_injector()
    if not injector.get(Config).restore_point_transfer_enabled:
        logger.info("Restore point transfers are off (RESTORE_POINT_TRANSFER_ENABLED=false); settling only.")
    result = injector.get(RestorePointTransfers).run()
    logger.info("Restore point transfer summary: %s", result)


def return_to_volumes_main() -> None:
    """Point moved restore points back at the volumes they still hold, during the grace period."""
    from api.core.utils import create_injector

    argparse.ArgumentParser(
        description=(
            "Point restore points moved into Garage back at the volumes they still hold. "
            "Turn RESTORE_POINT_TRANSFER_ENABLED off first, or they are moved again."
        )
    ).parse_args()
    logging.basicConfig(level=logging.INFO)
    injector = create_injector()
    returned, left = return_to_volumes(
        injector.get(Config), injector.get(RestorePointRepository), injector.get(KubernetesClient)
    )
    logger.info(
        "Returned %s restore points to their volumes; %s stay in Garage because their old volume is gone or "
        "going, or they are in use",
        returned,
        left,
    )


if __name__ == "__main__":
    main()
