"""Which parts of the environment health page the overview points to."""

from datetime import UTC, datetime

import pytest
from hamcrest import assert_that, equal_to

from api.domains.environment_health.models import (
    CapacityLevel,
    GarageStorageRead,
    HealthSection,
    RestorePointStorageTarget,
    ScheduledBackupsRead,
    SourceState,
    VolumeAllocationRead,
    VolumeGroup,
    VolumeGroupRead,
    VolumeUsageLevel,
    VolumeUsageRead,
    WorkloadsRead,
)
from api.domains.environment_health.service import sections_needing_attention


def _attention(
    *usage: VolumeUsageRead, garage: GarageStorageRead | None = None, garage_state: SourceState | None = None
) -> list[HealthSection]:
    return sections_needing_attention(
        workloads=WorkloadsRead(),
        unhealthy_runtimes=[],
        failed_agents=[],
        volumes=VolumeAllocationRead(usage=list(usage)),
        events=[],
        cron_jobs=[],
        backups=ScheduledBackupsRead(),
        garage=garage,
        garage_state=garage_state,
    )


def _volume(level: VolumeUsageLevel, *, last_measured_at: datetime | None = None) -> VolumeUsageRead:
    return VolumeUsageRead(
        name="agent-volume", group=VolumeGroup.STOPPED_AGENTS, level=level, last_measured_at=last_measured_at
    )


def test_a_volume_filling_up_now_points_to_storage():
    assert_that(_attention(_volume(VolumeUsageLevel.WARNING)), equal_to([HealthSection.STORAGE]))


def test_a_stopped_agents_last_figure_points_nowhere_however_full_it_was():
    # Nothing writes to a stopped Agent's volume, so its last figure is no reading of now.
    last = datetime(2026, 12, 1, tzinfo=UTC)
    assert_that(_attention(_volume(VolumeUsageLevel.CRITICAL, last_measured_at=last)), equal_to([]))


def test_an_orphaned_claim_points_to_storage_though_it_is_listed_with_the_leftovers():
    volumes = VolumeAllocationRead(groups=[VolumeGroupRead(group=VolumeGroup.ORPHANED, claims=1, requested_bytes=1)])
    attention = sections_needing_attention(
        workloads=WorkloadsRead(),
        unhealthy_runtimes=[],
        failed_agents=[],
        volumes=volumes,
        events=[],
        cron_jobs=[],
        backups=ScheduledBackupsRead(),
        garage=None,
        garage_state=None,
    )
    assert_that(attention, equal_to([HealthSection.STORAGE]))


@pytest.mark.parametrize(
    ("level", "state", "expected"),
    [
        (CapacityLevel.OK, SourceState.AVAILABLE, []),
        (CapacityLevel.WARNING, SourceState.AVAILABLE, [HealthSection.STORAGE]),
        (CapacityLevel.CRITICAL, SourceState.AVAILABLE, [HealthSection.STORAGE]),
        (CapacityLevel.UNKNOWN, SourceState.UNAVAILABLE, [HealthSection.STORAGE]),
        (CapacityLevel.UNKNOWN, SourceState.NOT_CONFIGURED, []),
    ],
)
def test_garage_low_on_space_or_not_answering_points_to_storage(level, state, expected):
    garage = GarageStorageRead(restore_point_storage=RestorePointStorageTarget.GARAGE, level=level)

    assert_that(_attention(garage=garage, garage_state=state), equal_to(expected))
