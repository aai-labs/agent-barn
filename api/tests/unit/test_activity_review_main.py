"""The activity-review entrypoint (AF-499).

One pass without `--watch`, which fails only when it cannot review at all. With
`--watch` it reviews every minute, keeps going after a failed pass, and touches the
heartbeat the Deployment's liveness probe reads.
"""

import sys
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from hamcrest import assert_that, equal_to, is_

from api.domains.anomalies import reviews
from api.domains.anomalies.service import CheckSummary


class _Stop(Exception):
    pass


@dataclass
class _Service:
    fails: bool = False
    runs: int = 0

    heartbeats_seen: list[bool] = field(default_factory=list)
    heartbeat_file: Path | None = None

    def run_reviews(self, *, heartbeat=lambda: None) -> CheckSummary:
        self.runs += 1
        if self.heartbeat_file is not None:
            self.heartbeats_seen.append(self.heartbeat_file.exists())
        heartbeat()
        if self.fails:
            raise RuntimeError("database unavailable")
        return CheckSummary(organizations=1, agents=3, failures=1)


@dataclass
class _Injector:
    service: _Service

    def get(self, _cls):
        return self.service


def _main(monkeypatch: pytest.MonkeyPatch, service: _Service, *args: str) -> None:
    monkeypatch.setattr(reviews, "create_injector", lambda: _Injector(service))
    monkeypatch.setattr(sys, "argv", ["reviews", *args])
    reviews.main()


def test_one_pass_where_some_agents_failed_still_succeeds(monkeypatch: pytest.MonkeyPatch):
    service = _Service()

    _main(monkeypatch, service)

    assert_that(service.runs, equal_to(1))


def test_one_pass_that_cannot_review_at_all_fails(monkeypatch: pytest.MonkeyPatch):
    with pytest.raises(RuntimeError):
        _main(monkeypatch, _Service(fails=True))


def test_watching_keeps_going_after_a_failed_pass_and_touches_the_heartbeat(monkeypatch: pytest.MonkeyPatch, tmp_path):
    heartbeat = tmp_path / "heartbeat"
    monkeypatch.setattr(reviews, "HEARTBEAT", heartbeat)
    sleeps: list[float] = []

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        if len(sleeps) == 2:
            raise _Stop

    monkeypatch.setattr(reviews.time, "sleep", sleep)
    service = _Service(fails=True)

    with pytest.raises(_Stop):
        _main(monkeypatch, service, "--watch")

    assert_that(service.runs, equal_to(2))
    assert_that(heartbeat.exists(), is_(True))
    assert_that(all(0 < seconds <= reviews.WATCH_INTERVAL_SECONDS for seconds in sleeps), is_(True))


def test_watching_touches_the_heartbeat_before_the_first_pass_and_as_each_pass_goes(
    monkeypatch: pytest.MonkeyPatch, tmp_path
):
    """A first pass over many Agents can outlast the liveness probe's first check."""
    heartbeat = tmp_path / "heartbeat"
    monkeypatch.setattr(reviews, "HEARTBEAT", heartbeat)

    def sleep(seconds: float) -> None:
        raise _Stop

    monkeypatch.setattr(reviews.time, "sleep", sleep)
    service = _Service(heartbeat_file=heartbeat)

    with pytest.raises(_Stop):
        _main(monkeypatch, service, "--watch")

    assert_that(service.heartbeats_seen, equal_to([True]))
