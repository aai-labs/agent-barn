"""Platform volume alerts (AF-544): tell Platform Administrators once a platform volume, or the
disk of a node whose volumes can't say how full they are, reaches a level it has not been
alerted at.

Run by the volume alerts CronJob after the Agents' pass (agents/volume_alerts.py). Each figure
is environment health's own, as its page measures it, so the levels (warning at 75%, critical
at 90%) and what counts as not measured are the page's. Slack hears of the same volumes from the
monitoring chart's `PlatformVolumeNearlyFull` and `NodeDiskNearlyFull` rules; this pass is the
Platform Administrators' email.
"""

import logging
from dataclasses import dataclass
from typing import Literal

from injector import inject, singleton

from api.domains.environment_health.alert_repository import PlatformVolumeAlertRepository
from api.domains.environment_health.models import NodeDiskRead, VolumeUsageLevel, VolumeUsageRead
from api.domains.environment_health.service import EnvironmentHealthService
from api.domains.events import EventDeliveryDispatcher

logger = logging.getLogger(__name__)

# Higher is fuller; an alert goes out only for a level above the one last alerted.
_RANK = {None: 0, VolumeUsageLevel.WARNING.value: 1, VolumeUsageLevel.CRITICAL.value: 2}
_ALERTING = (VolumeUsageLevel.WARNING, VolumeUsageLevel.CRITICAL)

# An alerted volume or node re-arms only once it is back under 70%, below the warning level
# (75%), as an Agent's does: one hovering around 75% isn't emailed about on every pass.
REARM_BELOW_RATIO = 0.70


@dataclass(frozen=True)
class PlatformVolumeReading:
    kind: Literal["volume", "node"]
    name: str
    level: VolumeUsageLevel
    used_bytes: int | None
    available_bytes: int | None
    used_ratio: float | None

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.name}"


@dataclass(frozen=True)
class PlatformVolumeCrossing:
    kind: Literal["volume", "node"]
    name: str
    level: str
    used_bytes: int
    available_bytes: int
    used_ratio: float


class PlatformVolumeAlertPassError(RuntimeError):
    """Some alerts could not be recorded; the rest were. The Job fails so it shows."""


@inject
@singleton
@dataclass
class PlatformVolumeAlertService:
    repository: PlatformVolumeAlertRepository
    environment_health: EnvironmentHealthService
    event_delivery_dispatcher: EventDeliveryDispatcher

    def check_volume_alerts(self) -> list[PlatformVolumeCrossing]:
        """Publish each platform volume and node disk that reached a higher level, and re-arm
        each back under 70%, and each volume that is gone.

        A failed measurement raises before anything is recorded: read as "not measured" it
        would look like every volume emptying. An alert and its level are one write, so a
        failure can delay an alert but never send it twice; one that fails leaves the others
        alerted, and the pass fails afterwards. A volume that can't be measured neither alerts
        nor re-arms. Nor does a node missing from a pass: a node's disk is only measured while
        a pod on it runs, so a restart would otherwise email the same level again. Nodes aren't
        readable by a tenant, so a node is re-armed only once it reads under 70%;
        a rebuilt node, its disk empty, does so on its first pass.
        """
        usage = self.environment_health.platform_volume_usage()
        readings = [*(_volume(row) for row in usage.volumes), *(_node(disk) for disk in usage.nodes)]
        alerted = self.repository.alerted_levels()
        # A volume no longer there, or a volume or node back under 70%: one by
        # the same name, or this one filling again, alerts afresh. A volume's row stays while
        # its pod restarts (as not measured), so a missing volume really is gone.
        present = {reading.key for reading in readings}
        rearmed = {key for key in alerted if key.startswith("volume:") and key not in present}
        rearmed |= {r.key for r in readings if r.key in alerted and _rearms(r)}
        if rearmed:
            self.repository.forget_alerted_levels(rearmed)
        fired: list[PlatformVolumeCrossing] = []
        failed = 0
        for reading in readings:
            crossing = _crossing(reading, alerted.get(reading.key))
            if crossing is None:
                continue
            try:
                delivery_ids = self.repository.stage_alert(
                    key=reading.key, level=crossing.level, payload=_payload(crossing)
                )
            except Exception:
                logger.exception("Failed to record the platform volume alert for %s", reading.key)
                failed += 1
                continue
            self.event_delivery_dispatcher.enqueue_immediate(delivery_ids)
            fired.append(crossing)
        if fired:
            logger.info("Platform volumes reached a new level: %s", len(fired))
        if failed:
            raise PlatformVolumeAlertPassError(f"{failed} platform volume alert(s) could not be recorded")
        return fired


def _rearms(reading: PlatformVolumeReading) -> bool:
    return (
        reading.level != VolumeUsageLevel.NOT_MEASURED
        and reading.used_ratio is not None
        and reading.used_ratio < REARM_BELOW_RATIO
    )


def _payload(crossing: PlatformVolumeCrossing) -> dict[str, object]:
    return {
        "kind": crossing.kind,
        "name": crossing.name,
        "level": crossing.level,
        "used_bytes": crossing.used_bytes,
        "available_bytes": crossing.available_bytes,
        "used_ratio": crossing.used_ratio,
        "subject_display": crossing.name,
    }


def _volume(row: VolumeUsageRead) -> PlatformVolumeReading:
    return PlatformVolumeReading(
        kind="volume",
        name=row.name,
        level=row.level,
        used_bytes=row.used_bytes,
        available_bytes=row.available_bytes,
        used_ratio=row.used_ratio,
    )


def _node(disk: NodeDiskRead) -> PlatformVolumeReading:
    return PlatformVolumeReading(
        kind="node",
        name=disk.node,
        level=disk.level,
        used_bytes=disk.used_bytes,
        available_bytes=disk.available_bytes,
        used_ratio=disk.used_ratio,
    )


def _crossing(reading: PlatformVolumeReading, last: str | None) -> PlatformVolumeCrossing | None:
    if reading.level not in _ALERTING or _RANK[reading.level.value] <= _RANK.get(last, 0):
        return None
    if reading.used_bytes is None or reading.available_bytes is None or reading.used_ratio is None:
        return None
    return PlatformVolumeCrossing(
        kind=reading.kind,
        name=reading.name,
        level=reading.level.value,
        used_bytes=reading.used_bytes,
        available_bytes=reading.available_bytes,
        used_ratio=reading.used_ratio,
    )
