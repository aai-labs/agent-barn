"""Keep restore points from filling Garage, which also holds every Agent's artifacts.

Garage checks a bucket quota only when an upload completes, after its bytes are on
disk, so the quota can't stop a large capture. Two checks do: this guard, before a
capture starts, and the byte budget the capture Job holds itself to while it uploads.
"""

import threading
import time
from dataclasses import dataclass

from injector import inject, singleton

from api.core.config import Config
from api.domains.restore_points.models import StorageRefusal
from api.infrastructure.s3.provisioner import GarageDiskSpace, GarageProvisioner

# How long one reading of Garage's free space is trusted.
_DISK_SPACE_TTL_SECONDS = 30.0
# How long Garage not answering is remembered. Long enough that one page load waits out its
# timeout once, however often it asks; short because captures are refused meanwhile.
_DISK_SPACE_FAILURE_TTL_SECONDS = 10.0
# An Agent's next archive is assumed to be up to this much larger than its last one.
_GROWTH_FACTOR = 1.2


def estimate_archive_bytes(last_archive_bytes: int | None) -> int:
    """What the Agent's next archive may need. Zero when it has never had one."""
    if not last_archive_bytes:
        return 0
    return int(last_archive_bytes * _GROWTH_FACTOR)


@dataclass(frozen=True)
class CaptureAllowance:
    """Whether a capture may start, and the most bytes its archive may then take."""

    allowed: bool
    # Bytes the capture Job may upload. Zero when not allowed.
    max_archive_bytes: int
    available_bytes: int
    # Whether the Agent's own limit is what refused it, or what set max_archive_bytes.
    # Otherwise it was Garage's free space.
    limited_by_agent: bool = False

    @property
    def refusal(self) -> StorageRefusal | None:
        """Why it is refused. None when it is allowed."""
        if self.allowed:
            return None
        return StorageRefusal.AGENT_FULL if self.limited_by_agent else StorageRefusal.GARAGE_FULL


@inject
@singleton
class GarageCapacity:
    def __init__(self, config: Config, provider: GarageProvisioner) -> None:
        self.config = config
        self.provider = provider
        self._lock = threading.Lock()
        self._reading: tuple[float, GarageDiskSpace] | None = None
        self._failed_at: float | None = None

    def disk_space(self) -> GarageDiskSpace:
        """Garage's free space, at most `_DISK_SPACE_TTL_SECONDS` old. Raises when it can't be read.

        Callers wait for one read rather than each starting their own, and a failed one answers
        those who waited for it, so a Garage that hangs costs them its timeout once.
        """
        with self._lock:
            now = time.monotonic()
            if self._reading is not None and now - self._reading[0] <= _DISK_SPACE_TTL_SECONDS:
                return self._reading[1]
            if self._failed_at is not None and now - self._failed_at <= _DISK_SPACE_FAILURE_TTL_SECONDS:
                raise OSError("Garage did not answer a moment ago")
            try:
                reading = self.provider.disk_space()
            except Exception:
                # Counted from when it failed: a timeout can take longer than it is remembered.
                self._failed_at = time.monotonic()
                raise
            self._reading, self._failed_at = (now, reading), None
            return reading

    def allowance(
        self, *, estimate: int, in_flight: int, agent_stored_bytes: int, storage_bytes: int = 0
    ) -> CaptureAllowance:
        """Decide one capture.

        ``estimate`` is what this capture is expected to write, ``in_flight`` the most the
        captures already running may still write (they are not on disk yet, so Garage's
        free space doesn't show them), ``agent_stored_bytes`` what the Agent's other
        archives in Garage already hold, and ``storage_bytes`` how much the Agent's volume
        can hold, which its archive rarely passes.

        A capture is granted no more than half of the free space, unless its estimate or
        the volume's size asks for more. The whole grant is set aside while it runs, so
        granting everything would refuse every other capture until it finished.
        """
        available = self.disk_space().available
        spare = available - in_flight - self.config.restore_point_garage_min_free_bytes
        agent_left = self.config.restore_point_max_bytes_per_agent - agent_stored_bytes
        if agent_left <= 0 or estimate > agent_left:
            return CaptureAllowance(False, 0, available, limited_by_agent=True)
        if spare <= 0 or estimate > spare:
            return CaptureAllowance(False, 0, available)
        granted = min(spare, max(estimate, storage_bytes, spare // 2))
        return CaptureAllowance(True, min(granted, agent_left), available, limited_by_agent=agent_left <= granted)
