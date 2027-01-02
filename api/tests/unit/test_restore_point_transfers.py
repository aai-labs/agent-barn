"""The pass moving restore points off their volumes into Garage, against fakes."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast
from uuid import uuid4

import pytest
from hamcrest import assert_that, equal_to, has_entries, has_length
from pydantic import ValidationError

from api.core.config import Config
from api.domains.restore_points.reconciliation import RestorePointReconciler
from api.domains.restore_points.service import RestorePointStorageRefused, TransferOutcome
from api.domains.restore_points.transfer import (
    RestorePointTransferResult,
    RestorePointTransfers,
    _backing_off,
    return_to_volumes,
)


def _row(*, agent_id=None, pvc_name=None, attempts=0, attempted_at=None, archive_bytes=100, transferred_at=None):
    restore_point_id = uuid4()
    return SimpleNamespace(
        id=restore_point_id,
        agent_id=agent_id or uuid4(),
        pvc_name=pvc_name or f"restore-point-{restore_point_id}",
        transfer_attempts=attempts,
        transfer_attempted_at=attempted_at,
        archive_bytes=archive_bytes,
        transferred_at=transferred_at,
    )


def _config(**overrides):
    values = {
        "restore_point_transfer_enabled": True,
        "restore_point_transfer_max_concurrent": 1,
        "restore_point_transfer_max_attempts": 5,
        "restore_point_transfer_pvc_grace_days": 7,
        "k8s_namespace": "agent-farm",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class FakeRepository:
    def __init__(self, *, transferring=(), candidates=(), due=(), given_up=0):
        self.transferring = list(transferring)
        self.candidates = list(candidates)
        self.due = list(due)
        self.given_up = given_up
        self.due_args: dict | None = None
        self.without_volume: list[tuple[object, int]] = []
        self.waiting: list[object] = []

    def find_transferring(self):
        return self.transferring

    def find_transfer_candidates(self, *, max_attempts):
        return self.candidates

    def stop_transfer_without_volume(self, restore_point_id, pvc_name, *, attempts, error):
        self.without_volume.append((restore_point_id, attempts))
        return True

    def note_transfer_waiting(self, restore_point_id, reason):
        self.waiting.append(restore_point_id)

    def find_moved_volumes_due(self, *, moved_before):
        self.due_args = {"moved_before": moved_before}
        return self.due

    def transfer_totals(self, *, max_attempts):
        return (len(self.candidates), len(self.transferring), self.given_up, len(self.due))


class FakeService:
    def __init__(self, *, outcomes=None, refuse=(), in_flight=0):
        self.outcomes = outcomes or {}
        self.refuse = set(refuse)
        self.in_flight = in_flight
        self.started: list[tuple[object, int]] = []
        self.released: list[object] = []

    def settle_transfer(self, row):
        outcome = self.outcomes.get(row.id, TransferOutcome.RUNNING)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    def transfer_in_flight_bytes(self):
        return self.in_flight

    def start_transfer(self, row, *, in_flight):
        if row.id in self.refuse:
            raise RestorePointStorageRefused(status_code=409, detail="Garage is full.")
        self.started.append((row.id, in_flight))
        return True

    def release_moved_volume(self, row):
        self.released.append(row.id)
        return True


class FakeCluster:
    def __init__(self, pvc_names=(), *, deleting=(), deployed=None):
        self.pvc_names = list(pvc_names)
        self.deleting = set(deleting)
        self.deployed = deployed

    def list_pvcs(self, namespace, label_selector=""):
        return [
            SimpleNamespace(
                metadata=SimpleNamespace(
                    name=name, deletion_timestamp=datetime.now(UTC) if name in self.deleting else None
                )
            )
            for name in self.pvc_names
        ]

    def list_deployments(self, namespace):
        env = [SimpleNamespace(name="RESTORE_POINT_TRANSFER_ENABLED", value=self.deployed)] if self.deployed else None
        container = SimpleNamespace(env=env)
        return [
            SimpleNamespace(
                spec=SimpleNamespace(template=SimpleNamespace(spec=SimpleNamespace(containers=[container])))
            )
        ]


def _transfers(repository, service=None, cluster=None, **config):
    return RestorePointTransfers(
        config=cast(Any, _config(**config)),
        repository=cast(Any, repository),
        service=cast(Any, service or FakeService()),
        k8s=cast(Any, cluster or FakeCluster(row.pvc_name for row in repository.candidates)),
    )


def test_a_failed_transfer_waits_longer_after_each_attempt():
    now = datetime.now(UTC)

    assert_that(_backing_off(_row(), now), equal_to(False))
    assert_that(_backing_off(_row(attempts=1, attempted_at=now - timedelta(minutes=9)), now), equal_to(True))
    assert_that(_backing_off(_row(attempts=1, attempted_at=now - timedelta(minutes=11)), now), equal_to(False))
    assert_that(_backing_off(_row(attempts=3, attempted_at=now - timedelta(minutes=39)), now), equal_to(True))
    assert_that(_backing_off(_row(attempts=3, attempted_at=now - timedelta(minutes=41)), now), equal_to(False))


def test_finished_transfers_are_settled_and_counted():
    moved, failed, running = _row(), _row(), _row()
    service = FakeService(outcomes={moved.id: TransferOutcome.MOVED, failed.id: TransferOutcome.FAILED})

    result = _transfers(FakeRepository(transferring=[moved, failed, running]), service).run()

    assert_that((result.moved, result.failed), equal_to((1, 1)))
    # The one still running holds the only slot.
    assert_that(service.started, equal_to([]))


def test_switched_off_it_only_settles_what_is_already_running():
    moved, waiting, due = _row(), _row(), _row()
    service = FakeService(outcomes={moved.id: TransferOutcome.MOVED})

    result = _transfers(
        FakeRepository(transferring=[moved], candidates=[waiting], due=[due]),
        service,
        restore_point_transfer_enabled=False,
    ).run()

    assert_that(result, equal_to(RestorePointTransferResult(moved=1)))
    assert_that((service.started, service.released), equal_to(([], [])))


def test_new_transfers_start_up_to_the_concurrency_limit_in_candidate_order():
    first, second, third = _row(archive_bytes=10), _row(archive_bytes=20), _row()
    service = FakeService(in_flight=5)

    result = _transfers(
        FakeRepository(candidates=[first, second, third]), service, restore_point_transfer_max_concurrent=2
    ).run()

    assert_that(result.started, equal_to(2))
    # Each start sees what the ones before it will add to Garage.
    assert_that(service.started, equal_to([(first.id, 5), (second.id, 15)]))


def test_a_restore_point_whose_volume_is_gone_or_that_is_backing_off_is_passed_over():
    gone = _row()
    resting = _row(attempts=1, attempted_at=datetime.now(UTC))
    ready = _row()
    service = FakeService()

    _transfers(
        FakeRepository(candidates=[gone, resting, ready]),
        service,
        FakeCluster([resting.pvc_name, ready.pvc_name]),
    ).run()

    assert_that([started for started, _ in service.started], equal_to([ready.id]))


def test_one_refused_for_storage_is_left_for_later_and_the_next_is_tried():
    refused, smaller = _row(), _row()
    service = FakeService(refuse=[refused.id])

    result = _transfers(FakeRepository(candidates=[refused, smaller]), service).run()

    assert_that((result.skipped_storage, result.started), equal_to((1, 1)))


def test_old_volumes_past_the_grace_period_are_released_and_stopped_moves_reported():
    due = [_row(transferred_at=datetime.now(UTC) - timedelta(days=8)) for _ in range(2)]
    repository = FakeRepository(due=due, given_up=3)
    service = FakeService()

    result = _transfers(repository, service, restore_point_transfer_pvc_grace_days=7).run()

    assert_that(service.released, equal_to([row.id for row in due]))
    assert_that((result.volumes_released, result.given_up), equal_to((2, 3)))
    cutoff = datetime.now(UTC) - timedelta(days=7)
    assert repository.due_args is not None
    assert_that(abs((repository.due_args["moved_before"] - cutoff).total_seconds()) < 5, equal_to(True))


def test_a_transfer_that_cannot_be_settled_is_counted_as_an_error_and_still_holds_its_slot():
    broken = _row()
    service = FakeService(outcomes={broken.id: RuntimeError("cluster unreachable")})

    result = _transfers(FakeRepository(transferring=[broken], candidates=[_row()]), service).run()

    assert_that(result.errors, equal_to(1))
    assert_that(service.started, has_length(0))


def test_reconciliation_reports_the_transfer_pass_in_its_summary():
    class FakeTransfers:
        def run(self, expired):
            return RestorePointTransferResult(moved=2, failed=1, started=1, volumes_released=4, given_up=1, errors=1)

    repository: Any = SimpleNamespace(
        claim_reconciliation_candidates=lambda **kwargs: [],
        find_ready_rows_missing_volumes=lambda names, limit: [],
        find_existing_ids=lambda ids: set(),
    )
    service: Any = SimpleNamespace(trim_over_retention=lambda: 0)
    cluster: Any = SimpleNamespace(list_pvcs=lambda *args, **kwargs: [], list_jobs=lambda *args, **kwargs: [])
    reconciler = RestorePointReconciler(
        repository=repository, service=service, k8s=cluster, namespace="agent-farm", transfers=FakeTransfers()
    )

    result = reconciler.run_once()

    assert_that(
        vars(result),
        has_entries(
            transfers_moved=2,
            transfers_failed=1,
            transfers_started=1,
            transfer_volumes_released=4,
            transfers_given_up=1,
            failed=1,
        ),
    )


def test_restore_points_that_cannot_move_yet_never_hold_up_the_ones_behind_them():
    gone = [_row() for _ in range(60)]
    resting = [_row(attempts=1, attempted_at=datetime.now(UTC)) for _ in range(60)]
    ready = _row()
    service = FakeService()

    _transfers(
        FakeRepository(candidates=[*gone, *resting, ready]),
        service,
        FakeCluster([ready.pvc_name, *(row.pvc_name for row in resting)]),
    ).run()

    assert_that([started for started, _ in service.started], equal_to([ready.id]))


def test_an_agent_refused_once_is_not_asked_about_again_in_the_same_pass():
    full = uuid4()
    first, second, other = _row(agent_id=full), _row(agent_id=full), _row()
    repository = FakeRepository(candidates=[first, second, other])
    service = FakeService(refuse=[first.id, second.id])

    result = _transfers(repository, service).run()

    assert_that((result.skipped_storage, result.started), equal_to((1, 1)))
    # The reason is kept on the row, so an operator can see why it waits.
    assert_that(repository.waiting, equal_to([first.id]))


@pytest.mark.parametrize("deleting", [False, True])
def test_a_restore_point_whose_volume_is_gone_or_going_is_stopped_and_reported(deleting):
    gone, ready = _row(), _row()
    repository = FakeRepository(candidates=[gone, ready])
    names = [gone.pvc_name, ready.pvc_name] if deleting else [ready.pvc_name]

    _transfers(repository, cluster=FakeCluster(names, deleting=[gone.pvc_name] if deleting else [])).run()

    assert_that(repository.without_volume, equal_to([(gone.id, 5)]))


def test_an_empty_volume_listing_stops_nothing():
    repository = FakeRepository(candidates=[_row()])

    _transfers(repository, cluster=FakeCluster()).run()

    assert_that(repository.without_volume, equal_to([]))


def test_a_transfer_another_pass_settled_counts_as_nothing_and_holds_no_slot():
    settled, waiting = _row(), _row()
    service = FakeService(outcomes={settled.id: TransferOutcome.SETTLED_ELSEWHERE})

    result = _transfers(FakeRepository(transferring=[settled], candidates=[waiting]), service).run()

    assert_that((result.moved, result.failed, result.started), equal_to((0, 0, 1)))


def _return(cluster, **config):
    returned: list[set[str]] = []

    def return_moved(live):
        returned.append(live)
        return len(live), 0

    repository: Any = SimpleNamespace(return_moved_to_volumes=return_moved)
    try:
        return_to_volumes(cast(Any, _config(**config)), repository, cast(Any, cluster))
    except SystemExit:
        assert_that(returned, equal_to([]))
        return None
    return returned[0]


def test_the_rollback_only_offers_volumes_the_cluster_is_keeping():
    cluster = FakeCluster(["kept", "going"], deleting=["going"], deployed="false")

    assert_that(_return(cluster, restore_point_transfer_enabled=False), equal_to({"kept"}))


@pytest.mark.parametrize(
    ("cluster", "enabled_here"),
    [
        (FakeCluster(["kept"]), True),
        # The operator's own setting is off, but the environment they point at still moves them.
        (FakeCluster(["kept"], deployed="true"), False),
        # No volume at all more likely means the wrong cluster.
        (FakeCluster([]), False),
    ],
)
def test_the_rollback_refuses_while_transfers_run_anywhere_or_the_cluster_shows_no_volumes(cluster, enabled_here):
    assert_that(_return(cluster, restore_point_transfer_enabled=enabled_here), equal_to(None))


def test_a_grace_period_of_zero_is_refused(monkeypatch):
    monkeypatch.setenv("RESTORE_POINT_TRANSFER_PVC_GRACE_DAYS", "0")

    with pytest.raises(ValidationError, match="restore_point_transfer_pvc_grace_days"):
        Config()
