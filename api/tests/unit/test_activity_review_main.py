"""The activity-review entrypoint (AF-499).

One pass, as the `activity-review` job runs it, which fails only when it cannot review
at all.
"""

from dataclasses import dataclass

import pytest
from hamcrest import assert_that, equal_to

from api.domains.anomalies import reviews
from api.domains.anomalies.service import CheckSummary


@dataclass
class _Service:
    fails: bool = False
    runs: int = 0

    def run_reviews(self) -> CheckSummary:
        self.runs += 1
        if self.fails:
            raise RuntimeError("database unavailable")
        return CheckSummary(organizations=1, agents=3, failures=1)


@dataclass
class _Injector:
    service: _Service

    def get(self, _cls):
        return self.service


def _main(monkeypatch: pytest.MonkeyPatch, service: _Service) -> None:
    monkeypatch.setattr(reviews, "create_injector", lambda: _Injector(service))
    reviews.main()


def test_one_pass_where_some_agents_failed_still_succeeds(monkeypatch: pytest.MonkeyPatch):
    service = _Service()

    _main(monkeypatch, service)

    assert_that(service.runs, equal_to(1))


def test_one_pass_that_cannot_review_at_all_fails(monkeypatch: pytest.MonkeyPatch):
    with pytest.raises(RuntimeError):
        _main(monkeypatch, _Service(fails=True))
