"""Deciding whether a capture fits in Garage, and how much it may then write."""

import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from hamcrest import assert_that, equal_to

from api.core.config import Config
from api.domains.restore_points.capacity import CaptureAllowance, GarageCapacity, estimate_archive_bytes
from api.domains.restore_points.models import StorageRefusal
from api.infrastructure.s3.provisioner import GarageDiskSpace, GarageProvisioner

GIB = 1024**3


class FakeProvisioner(GarageProvisioner):
    def __init__(self, available: int):
        self.available = available
        self.reads = 0

    def disk_space(self) -> GarageDiskSpace:
        self.reads += 1
        return GarageDiskSpace(available=self.available, total=500 * GIB)


def capacity(available: int, *, per_agent: int = 200 * GIB, min_free: int = 20 * GIB):
    config = Config.model_construct(
        restore_point_max_bytes_per_agent=per_agent, restore_point_garage_min_free_bytes=min_free
    )
    provider = FakeProvisioner(available)
    return GarageCapacity(config, provider), provider


def test_an_agent_with_no_archive_yet_is_estimated_at_nothing():
    assert_that(estimate_archive_bytes(None), equal_to(0))
    assert_that(estimate_archive_bytes(10 * GIB), equal_to(12 * GIB))


def test_a_capture_may_use_half_of_what_is_free_beyond_the_reserve():
    guard, _ = capacity(100 * GIB)

    allowance = guard.allowance(estimate=10 * GIB, in_flight=0, agent_stored_bytes=0)

    assert_that(allowance, equal_to(CaptureAllowance(True, 40 * GIB, 100 * GIB)))


@pytest.mark.parametrize(
    ("estimate", "storage_bytes", "granted"),
    [(60 * GIB, 0, 60 * GIB), (0, 70 * GIB, 70 * GIB), (10 * GIB, 500 * GIB, 80 * GIB)],
)
def test_a_large_agent_may_use_more_than_half_up_to_all_that_is_free(estimate, storage_bytes, granted):
    guard, _ = capacity(100 * GIB)

    allowance = guard.allowance(estimate=estimate, in_flight=0, agent_stored_bytes=0, storage_bytes=storage_bytes)

    assert_that(allowance, equal_to(CaptureAllowance(True, granted, 100 * GIB)))


def test_first_captures_running_together_are_never_granted_more_than_is_free():
    guard, _ = capacity(100 * GIB)
    granted = []

    for _ in range(4):
        granted.append(
            guard.allowance(estimate=0, in_flight=sum(granted), agent_stored_bytes=0).max_archive_bytes,
        )

    assert_that(granted, equal_to([40 * GIB, 20 * GIB, 10 * GIB, 5 * GIB]))


def test_captures_already_running_count_against_free_space():
    guard, _ = capacity(100 * GIB)

    allowance = guard.allowance(estimate=10 * GIB, in_flight=75 * GIB, agent_stored_bytes=0)

    assert_that(allowance, equal_to(CaptureAllowance(False, 0, 100 * GIB, limited_by_agent=False)))
    assert_that(allowance.refusal, equal_to(StorageRefusal.GARAGE_FULL))


def test_the_agent_limit_caps_what_one_capture_may_write():
    guard, _ = capacity(1000 * GIB)

    allowance = guard.allowance(estimate=5 * GIB, in_flight=0, agent_stored_bytes=190 * GIB)

    assert_that(allowance, equal_to(CaptureAllowance(True, 10 * GIB, 1000 * GIB, limited_by_agent=True)))


@pytest.mark.parametrize("stored", [200 * GIB, 250 * GIB])
def test_an_agent_at_its_limit_gets_no_capture(stored):
    guard, _ = capacity(1000 * GIB)

    allowance = guard.allowance(estimate=0, in_flight=0, agent_stored_bytes=stored)

    assert_that(allowance, equal_to(CaptureAllowance(False, 0, 1000 * GIB, limited_by_agent=True)))


def test_an_agent_over_its_limit_is_refused_for_its_limit_even_when_garage_is_full_too():
    guard, _ = capacity(10 * GIB)

    allowance = guard.allowance(estimate=20 * GIB, in_flight=0, agent_stored_bytes=190 * GIB)

    assert_that(allowance.refusal, equal_to(StorageRefusal.AGENT_FULL))


def test_garage_is_asked_for_its_free_space_at_most_once_per_window():
    guard, provider = capacity(100 * GIB)

    for _ in range(3):
        guard.allowance(estimate=0, in_flight=0, agent_stored_bytes=0)

    assert_that(provider.reads, equal_to(1))


class HangingProvisioner(GarageProvisioner):
    """Garage that takes a while to not answer."""

    def __init__(self, seconds: float = 0):
        self.seconds = seconds
        self.reads = 0

    def disk_space(self) -> GarageDiskSpace:
        self.reads += 1
        time.sleep(self.seconds)
        raise OSError("timed out")


def test_garage_that_hangs_is_waited_for_once_however_many_ask():
    guard, _ = capacity(100 * GIB)
    provider = guard.provider = HangingProvisioner(0.1)

    def ask(_: int) -> str:
        # As one page load does: once for its disk, once for the backups it holds up.
        for _ in range(2):
            with pytest.raises(OSError):
                guard.disk_space()
        return "raised"

    with ThreadPoolExecutor(3) as pool:
        assert_that(list(pool.map(ask, range(3))), equal_to(["raised"] * 3))

    assert_that(provider.reads, equal_to(1))


def test_garage_is_asked_again_soon_after_it_did_not_answer(monkeypatch: pytest.MonkeyPatch):
    guard, _ = capacity(100 * GIB)
    now = [1000.0]
    monkeypatch.setattr("api.domains.restore_points.capacity.time.monotonic", lambda: now[0])
    guard.provider = HangingProvisioner()
    with pytest.raises(OSError):
        guard.disk_space()
    guard.provider = FakeProvisioner(100 * GIB)

    now[0] += 9
    with pytest.raises(OSError):
        guard.disk_space()
    now[0] += 2

    assert_that(guard.disk_space().available, equal_to(100 * GIB))


def test_a_reading_that_aged_out_is_not_used_when_garage_stops_answering(monkeypatch: pytest.MonkeyPatch):
    guard, _ = capacity(100 * GIB)
    now = [1000.0]
    monkeypatch.setattr("api.domains.restore_points.capacity.time.monotonic", lambda: now[0])
    guard.disk_space()
    guard.provider = HangingProvisioner()

    now[0] += 31

    for _ in range(2):
        with pytest.raises(OSError):
            guard.disk_space()


class ClusterStatus(GarageProvisioner):
    def __init__(self, response):
        self.response = response

    def request(self, operation, *, method="POST", params=None, body=None):
        assert operation == "GetClusterStatus"
        return self.response


def node(available, *, up=True, role=True):
    return {
        "isUp": up,
        "role": {"zone": "dc1", "capacity": 1} if role else None,
        "dataPartition": {"available": available, "total": 900},
    }


def test_free_space_is_the_fullest_storage_node():
    provider = ClusterStatus({"nodes": [node(500), node(300), node(10, up=False), node(5, role=False)]})

    assert_that(provider.disk_space(), equal_to(GarageDiskSpace(available=300, total=900)))


def test_no_storage_node_is_an_error_not_zero_free_space():
    with pytest.raises(OSError):
        ClusterStatus({"nodes": [node(10, up=False)]}).disk_space()
