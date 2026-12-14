from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

from api.domains.agents.models import Agent
from api.domains.costs.constants import (
    COST_HEAL_BATCH_SIZE,
    COST_SYNC_MAX_RUNTIME_SECONDS,
    COST_SYNC_PAGE_SIZE,
    COST_SYNC_WATERMARK_OVERLAP_SECONDS,
)
from api.domains.costs.models import CostRecord, CostRecordSource
from api.domains.costs.sync import BACKFILL_EPOCH, CostSynchronizer
from api.infrastructure.crypto import encrypt_token

ENCRYPTION_KEY = "1D6Y5nQlDrGqVsUqiF3W7lqTfOZhh0EBBMWCkFRoNTA="
ORG_ID = UUID("00000000-0000-0000-0000-0000000000aa")
ORG_NAME = "Acme Inc"
OPENROUTER_KEY = "sk-or-heal"


class FakeCostRepository:
    def record_sync_completion(self, completed_at):
        self.completed_at = completed_at

    def __init__(self, *, watermark=None, candidates=None, organization_names=None, drop_healed=False):
        self.completed_at = None
        self.watermark = watermark
        # Mirror the real predicate: a healed row stops being a candidate.
        self.drop_healed = drop_healed
        self.candidates = candidates or []
        self.organization_names = organization_names or {ORG_ID: ORG_NAME}
        self.upserted: list[list[CostRecord]] = []
        self.healed: list[tuple[str, Decimal]] = []

    def upsert_many(self, records):
        self.upserted.append(records)
        return len(records)

    def latest_occurred_at(self):
        return self.watermark

    def find_heal_candidates(self, limit):
        if self.drop_healed:
            done = {request_id for request_id, _ in self.healed}
            return [c for c in self.candidates if c.request_id not in done][:limit]
        return self.candidates[:limit]

    def mark_healed(self, request_id, *, spend, prompt_tokens=None, completion_tokens=None):
        self.healed.append((request_id, spend))
        return True

    def count_heal_candidates(self):
        return len(self.candidates)

    def find_organization_names(self):
        return self.organization_names


class FakeAgentRepository:
    def __init__(self, agents=None):
        self.agents = agents or []

    def find_all_with_litellm_keys(self):
        return self.agents


class FakeSpendLogs:
    """Serves pre-canned pages and records the arguments it was called with."""

    def __init__(self, pages=None, error_on_page=None):
        self.pages = pages or [_page([])]
        self.error_on_page = error_on_page
        self.calls: list[dict] = []

    def get_spend_logs_v2(self, start_date, end_date, page=1, page_size=1000):
        self.calls.append({"start_date": start_date, "end_date": end_date, "page": page, "page_size": page_size})
        if page == self.error_on_page:
            raise RuntimeError("litellm unavailable")
        return self.pages[page - 1]


class FakeGenerations:
    def __init__(self, costs=None, missing=(), failing=()):
        self.costs = costs or {}
        self.missing = set(missing)
        self.failing = set(failing)
        self.looked_up: list[str] = []
        self.keys: list[str] = []

    def get_generation(self, generation_id, api_key):
        self.looked_up.append(generation_id)
        self.keys.append(api_key)
        if generation_id in self.failing:
            raise RuntimeError("openrouter unavailable")
        if generation_id in self.missing:
            return None
        return {
            "total_cost": self.costs.get(generation_id, 0.01),
            "native_tokens_prompt": 11,
            "native_tokens_completion": 22,
        }


def _page(rows, *, page=1, total_pages=1):
    return {
        "data": rows,
        "total": len(rows),
        "page": page,
        "page_size": COST_SYNC_PAGE_SIZE,
        "total_pages": total_pages,
        "total_is_capped": False,
    }


def _row(request_id="gen-1", *, api_key="hash-a", spend=0.5, start="2026-09-01T12:00:00+00:00", **overrides):
    row = {
        "request_id": request_id,
        "api_key": api_key,
        "startTime": start,
        "endTime": "2026-09-01T12:00:07+00:00",
        "spend": spend,
        "prompt_tokens": 100,
        "completion_tokens": 50,
        "total_tokens": 150,
        "model": "openrouter/z-ai/glm-5.2",
        "status": "success",
        "call_type": "acompletion",
        "request_duration_ms": 7805,
        # Fields the allowlist must leave behind.
        "metadata": {"user_api_key_alias": "secret"},
        "requester_ip_address": "10.0.0.1",
        "messages": [{"role": "user", "content": "private"}],
        "request_tags": ["tag"],
        "end_user": "someone",
        "session_id": "sess-1",
    }
    row.update(overrides)
    return row


def _candidate(request_id="gen-1") -> CostRecord:
    return CostRecord(
        request_id=request_id,
        litellm_key_hash="hash-a",
        occurred_at=datetime.now(UTC),
        spend=Decimal(0),
        prompt_tokens=100,
        completion_tokens=50,
        total_tokens=150,
        model="openrouter/z-ai/glm-5.2",
        status="success",
        source=CostRecordSource.LITELLM_LIVE,
    )


def _agent(key="agent-key", name="Aria") -> Agent:
    return Agent(
        organization_id=ORG_ID,
        name=name,
        litellm_key_encrypted=encrypt_token(key, ENCRYPTION_KEY),
        platform_template_id=uuid4(),
    )


def _synchronizer(repository, *, agents=None, spend_logs=None, generations=None) -> CostSynchronizer:
    # The fakes satisfy the Protocols structurally, which is the point of declaring
    # the job's dependencies as Protocols in the first place.
    return CostSynchronizer(
        repository=repository,
        agent_repository=FakeAgentRepository(agents),
        spend_logs=spend_logs or FakeSpendLogs(),
        generations=generations or FakeGenerations(),
        encryption_key=ENCRYPTION_KEY,
        openrouter_api_key=lambda: OPENROUTER_KEY,
    )


# --- Watermark ---------------------------------------------------------------


def test_empty_table_syncs_from_the_backfill_epoch():
    """The first run has no special case: an empty table means "sync everything"."""
    repository = FakeCostRepository(watermark=None)
    spend_logs = FakeSpendLogs()

    _synchronizer(repository, spend_logs=spend_logs).run_once()

    assert spend_logs.calls[0]["start_date"] == BACKFILL_EPOCH.strftime("%Y-%m-%d %H:%M:%S")


def test_watermark_rewinds_by_the_overlap_window():
    watermark = datetime(2026, 9, 1, 12, 0, 0, tzinfo=UTC)
    repository = FakeCostRepository(watermark=watermark)
    spend_logs = FakeSpendLogs()

    _synchronizer(repository, spend_logs=spend_logs).run_once()

    expected = watermark - timedelta(seconds=COST_SYNC_WATERMARK_OVERLAP_SECONDS)
    assert spend_logs.calls[0]["start_date"] == expected.strftime("%Y-%m-%d %H:%M:%S")


def test_a_naive_watermark_is_treated_as_utc():
    # Deliberately naive: Postgres can hand back a naive value, and the sync has to
    # assume UTC rather than crash comparing it to an aware one.
    repository = FakeCostRepository(watermark=datetime(2026, 9, 1, 12, 0, 0))  # noqa: DTZ001
    spend_logs = FakeSpendLogs()

    _synchronizer(repository, spend_logs=spend_logs).run_once()

    assert spend_logs.calls[0]["start_date"] == "2026-09-01 11:00:00"


# --- Paging ------------------------------------------------------------------


def test_all_pages_are_read():
    pages = [
        _page([_row("gen-1")], page=1, total_pages=3),
        _page([_row("gen-2")], page=2, total_pages=3),
        _page([_row("gen-3")], page=3, total_pages=3),
    ]
    repository = FakeCostRepository()
    spend_logs = FakeSpendLogs(pages)

    result = _synchronizer(repository, spend_logs=spend_logs).run_once()

    assert result.pages_read == 3
    assert result.rows_synced == 3
    assert [call["page"] for call in spend_logs.calls] == [1, 2, 3]


def test_a_failed_page_stops_the_run_instead_of_skipping_it():
    """Skipping ahead would leave a hole no later run ever revisits."""
    pages = [_page([_row("gen-1")], page=1, total_pages=3), _page([_row("gen-2")], page=2, total_pages=3)]
    repository = FakeCostRepository()
    spend_logs = FakeSpendLogs(pages, error_on_page=2)

    result = _synchronizer(repository, spend_logs=spend_logs).run_once()

    assert result.pages_read == 1
    assert result.truncated is True
    assert repository.completed_at is None


def test_an_empty_page_ends_the_run():
    repository = FakeCostRepository()
    spend_logs = FakeSpendLogs([_page([], total_pages=5)])

    result = _synchronizer(repository, spend_logs=spend_logs).run_once()

    assert result.pages_read == 0
    assert result.truncated is False
    assert repository.completed_at is not None


# --- Projection --------------------------------------------------------------


def test_only_allowlisted_fields_are_stored():
    """Message content and caller identity must never reach the cost table."""
    repository = FakeCostRepository()
    spend_logs = FakeSpendLogs([_page([_row()])])

    _synchronizer(repository, spend_logs=spend_logs).run_once()

    record = repository.upserted[0][0]
    stored = record.model_dump()
    for leaked in ("metadata", "requester_ip_address", "messages", "request_tags", "end_user", "session_id"):
        assert leaked not in stored


def test_spend_is_converted_through_str_to_keep_it_exact():
    repository = FakeCostRepository()
    spend_logs = FakeSpendLogs([_page([_row(spend=0.1)])])

    _synchronizer(repository, spend_logs=spend_logs).run_once()

    assert repository.upserted[0][0].spend == Decimal("0.1")


def test_rows_without_an_id_or_timestamp_are_skipped():
    repository = FakeCostRepository()
    rows = [_row("gen-ok"), _row("", api_key="h"), _row("gen-no-time", start=None)]
    spend_logs = FakeSpendLogs([_page(rows)])

    result = _synchronizer(repository, spend_logs=spend_logs).run_once()

    assert result.rows_skipped == 2
    assert [r.request_id for r in repository.upserted[0]] == ["gen-ok"]


# --- Attribution -------------------------------------------------------------


def test_a_known_key_hash_is_attributed_to_its_agent_and_org():
    import hashlib

    agent = _agent(key="agent-key")
    key_hash = hashlib.sha256(b"agent-key").hexdigest()
    repository = FakeCostRepository()
    spend_logs = FakeSpendLogs([_page([_row(api_key=key_hash)])])

    result = _synchronizer(repository, agents=[agent], spend_logs=spend_logs).run_once()

    record = repository.upserted[0][0]
    assert record.agent_id == agent.id
    assert record.agent_name == "Aria"
    assert record.organization_id == ORG_ID
    assert record.organization_name == ORG_NAME
    assert result.attributed == 1
    assert result.unattributed == 0


def test_an_unknown_key_hash_lands_in_the_unattributed_bucket():
    repository = FakeCostRepository()
    spend_logs = FakeSpendLogs([_page([_row(api_key="nobody-owns-this")])])

    result = _synchronizer(repository, agents=[_agent()], spend_logs=spend_logs).run_once()

    record = repository.upserted[0][0]
    assert record.agent_id is None
    assert record.organization_id is None
    assert result.unattributed == 1


def test_an_undecryptable_key_does_not_abort_the_run():
    """A key encrypted under a rotated secret costs attribution, not the whole sync."""
    broken = Agent(
        organization_id=ORG_ID,
        name="Broken",
        litellm_key_encrypted="not-a-fernet-token",
        platform_template_id=uuid4(),
    )
    repository = FakeCostRepository()
    spend_logs = FakeSpendLogs([_page([_row()])])

    result = _synchronizer(repository, agents=[broken, _agent()], spend_logs=spend_logs).run_once()

    assert result.rows_synced == 1


# --- Healing -----------------------------------------------------------------


def test_candidates_are_healed_with_the_cost_openrouter_reports():
    repository = FakeCostRepository(candidates=[_candidate("gen-a"), _candidate("gen-b")])
    generations = FakeGenerations(costs={"gen-a": 0.00265820, "gen-b": 0.5})

    result = _synchronizer(repository, generations=generations).run_once()

    assert result.heal_succeeded == 2
    assert dict(repository.healed) == {"gen-a": Decimal("0.0026582"), "gen-b": Decimal("0.5")}


def test_healing_looks_generations_up_with_the_openrouter_key_it_is_given():
    repository = FakeCostRepository(candidates=[_candidate("gen-a"), _candidate("gen-b")])
    generations = FakeGenerations()

    _synchronizer(repository, generations=generations).run_once()

    assert generations.keys == [OPENROUTER_KEY, OPENROUTER_KEY]


def test_the_openrouter_key_is_resolved_once_per_healing_run():
    repository = FakeCostRepository(candidates=[_candidate("gen-a"), _candidate("gen-b")])
    resolved: list[str] = []

    def key() -> str:
        resolved.append(OPENROUTER_KEY)
        return OPENROUTER_KEY

    synchronizer = _synchronizer(repository)
    synchronizer.openrouter_api_key = key
    synchronizer.run_once()

    assert resolved == [OPENROUTER_KEY]


def test_organizations_with_newly_healed_spend_are_reported_once_healing_is_done():
    """So their credit limits can come down by what healing found, without waiting for
    the next reconciliation."""
    other_org = uuid4()
    candidates = [_candidate("gen-a"), _candidate("gen-b"), _candidate("gen-free"), _candidate("gen-c")]
    candidates[0].organization_id = ORG_ID
    candidates[1].organization_id = ORG_ID
    candidates[2].organization_id = other_org
    repository = FakeCostRepository(candidates=candidates)
    generations = FakeGenerations(costs={"gen-a": 0.2, "gen-b": 0.3, "gen-free": 0})
    reported: list[set] = []
    synchronizer = _synchronizer(repository, generations=generations)
    synchronizer.on_healed = reported.append

    synchronizer.run_once()

    # A free call changes nothing, and a call with no Organization has no limit to lower.
    assert reported == [{ORG_ID}]


def test_nothing_is_reported_when_healing_found_no_spend():
    repository = FakeCostRepository(candidates=[_candidate("gen-free")])
    reported: list[set] = []
    synchronizer = _synchronizer(repository, generations=FakeGenerations(costs={"gen-free": 0}))
    synchronizer.on_healed = reported.append

    synchronizer.run_once()

    assert reported == []


def test_a_zero_cost_generation_is_still_marked_healed():
    """Otherwise a genuinely free call is re-fetched on every run, for ever."""
    repository = FakeCostRepository(candidates=[_candidate("gen-free")])
    generations = FakeGenerations(costs={"gen-free": 0})

    result = _synchronizer(repository, generations=generations).run_once()

    assert result.heal_succeeded == 1
    assert repository.healed == [("gen-free", Decimal(0))]


def test_a_missing_generation_is_left_alone_rather_than_zeroed():
    """A 404 means "we could not find out", not "this call was free"."""
    repository = FakeCostRepository(candidates=[_candidate("gen-gone")])
    generations = FakeGenerations(missing=["gen-gone"])

    result = _synchronizer(repository, generations=generations).run_once()

    assert result.heal_not_found == 1
    assert result.heal_succeeded == 0
    assert repository.healed == []


def test_one_failed_lookup_does_not_abort_the_others():
    repository = FakeCostRepository(candidates=[_candidate("gen-a"), _candidate("gen-bad"), _candidate("gen-c")])
    generations = FakeGenerations(failing=["gen-bad"])

    result = _synchronizer(repository, generations=generations).run_once()

    assert result.heal_failed == 1
    assert result.heal_succeeded == 2


def test_a_generation_without_a_cost_is_not_marked_healed():
    class NoCost:
        def get_generation(self, generation_id, api_key):
            return {"native_tokens_prompt": 1}

    repository = FakeCostRepository(candidates=[_candidate("gen-a")])

    result = _synchronizer(repository, generations=NoCost()).run_once()

    assert result.heal_failed == 1
    assert repository.healed == []


# --- Runtime guard -----------------------------------------------------------


def test_the_deadline_stops_paging_and_marks_the_run_truncated(monkeypatch):
    ticks = iter([0.0, 0.0, 0.0, float(COST_SYNC_MAX_RUNTIME_SECONDS + 1)] + [1e9] * 50)
    monkeypatch.setattr("api.domains.costs.sync.time.monotonic", lambda: next(ticks))

    pages = [_page([_row("gen-1")], page=1, total_pages=9), _page([_row("gen-2")], page=2, total_pages=9)]
    repository = FakeCostRepository()
    spend_logs = FakeSpendLogs(pages)

    result = _synchronizer(repository, spend_logs=spend_logs).run_once()

    assert result.truncated is True
    assert repository.completed_at is None
    # Two pages read, then the deadline hit — not zero, which would pass vacuously.
    assert result.pages_read == 2


def test_healing_is_skipped_when_the_deadline_has_already_passed(monkeypatch):
    ticks = iter([0.0, 0.0, float(COST_SYNC_MAX_RUNTIME_SECONDS + 1)] + [1e9] * 50)
    monkeypatch.setattr("api.domains.costs.sync.time.monotonic", lambda: next(ticks))

    repository = FakeCostRepository(candidates=[_candidate("gen-a")])
    generations = FakeGenerations()

    result = _synchronizer(repository, generations=generations).run_once()

    assert generations.looked_up == []
    assert result.truncated is True


def test_healing_drains_a_backlog_larger_than_one_batch_in_a_single_run():
    """The backfill is unattended: a run heals until the backlog is gone.

    Capping a run at one batch would leave the documented behaviour ("only the
    max-runtime guard bounds a run") false, and a real backlog needing dozens of
    scheduled runs to clear.
    """
    backlog = [_candidate(f"gen-{i}") for i in range(COST_HEAL_BATCH_SIZE + 120)]
    # A healed row stops matching the predicate, which is what makes the next
    # query return the next slice rather than the same one.
    repository = FakeCostRepository(candidates=backlog, drop_healed=True)
    generations = FakeGenerations()

    result = _synchronizer(repository, generations=generations).run_once()

    assert result.heal_succeeded == len(backlog)
    assert result.truncated is False


def test_healing_stops_when_only_unresolvable_rows_are_left():
    """A row OpenRouter cannot resolve stays a candidate for ever.

    The query keeps handing it back, so a run that did not track what it had
    already tried would re-read the same rows until the clock stopped it,
    burning the whole runtime budget every fifteen minutes.
    """
    stuck = [_candidate("gen-x"), _candidate("gen-y")]
    repository = FakeCostRepository(candidates=stuck, drop_healed=True)
    generations = FakeGenerations(missing=["gen-x", "gen-y"])

    result = _synchronizer(repository, generations=generations).run_once()

    assert result.heal_not_found == 2
    # Each row tried once, not once per loop pass.
    assert sorted(generations.looked_up) == ["gen-x", "gen-y"]
    assert result.truncated is False


def test_memory_costs_use_the_trusted_key_and_canonical_bank_only():
    repository = FakeCostRepository()
    synchronizer = CostSynchronizer(
        repository,
        FakeAgentRepository(),
        FakeSpendLogs(),
        FakeGenerations(),
        "",
        frozenset({"memory-hash"}),
        openrouter_api_key=lambda: OPENROUTER_KEY,
    )
    record = synchronizer._to_record(
        _row(api_key="memory-hash", end_user=f"org-{ORG_ID}", spend=0.123456789123), {}, {ORG_ID: ORG_NAME}
    )
    assert record is not None
    assert record.organization_id == ORG_ID
    assert record.agent_id is None
    assert record.agent_name == "Agent Memory"
    assert record.is_memory is True
    assert record.spend == Decimal("0.123456789123")
    assert "end_user" not in record.model_dump()
    assert "metadata" not in record.model_dump()


def test_an_untrusted_key_cannot_select_an_organization_through_a_bank_marker():
    synchronizer = CostSynchronizer(
        FakeCostRepository(),
        FakeAgentRepository(),
        FakeSpendLogs(),
        FakeGenerations(),
        "",
        frozenset({"memory-hash"}),
        openrouter_api_key=lambda: OPENROUTER_KEY,
    )
    for bank in (f"org-{ORG_ID}", "private-user-marker"):
        record = synchronizer._to_record(_row(api_key="other-hash", end_user=bank), {}, {ORG_ID: ORG_NAME})
        assert record is not None
        assert record.organization_id is None
        assert record.is_memory is False


def test_invalid_or_unknown_memory_bank_stays_in_platform_unattributed_costs():
    synchronizer = CostSynchronizer(
        FakeCostRepository(),
        FakeAgentRepository(),
        FakeSpendLogs(),
        FakeGenerations(),
        "",
        frozenset({"memory-hash"}),
        openrouter_api_key=lambda: OPENROUTER_KEY,
    )
    for bank in (None, "private-user-marker", f"org-{str(ORG_ID).upper()}", f"org-{uuid4()}", "org-invalid"):
        record = synchronizer._to_record(_row(api_key="memory-hash", end_user=bank), {}, {ORG_ID: ORG_NAME})
        assert record is not None
        assert record.organization_id is None
        assert record.is_memory is True


def test_memory_rows_count_as_organization_attributed_without_counting_as_agent_calls():
    repository = FakeCostRepository()
    synchronizer = CostSynchronizer(
        repository,
        FakeAgentRepository(),
        FakeSpendLogs([_page([_row(api_key="memory-hash", end_user=f"org-{ORG_ID}")])]),
        FakeGenerations(),
        "",
        frozenset({"memory-hash"}),
        openrouter_api_key=lambda: OPENROUTER_KEY,
    )
    result = synchronizer.run_once()
    assert result.attributed == 1
    assert result.unattributed == 0
    assert repository.upserted[0][0].agent_id is None


def test_template_check_spend_belongs_to_the_organization_whose_key_paid():
    repository = FakeCostRepository()
    synchronizer = _synchronizer(
        repository,
        spend_logs=FakeSpendLogs([_page([_row(api_key="check-hash"), _row(api_key="other-hash")])]),
    )
    synchronizer.template_check_key_source = lambda: {"check-hash": ORG_ID, "deleted-hash": uuid4()}

    result = synchronizer.run_once()

    checked, other = repository.upserted[0]
    assert (checked.organization_id, checked.agent_id, checked.agent_name) == (ORG_ID, None, "Template checks")
    assert checked.is_memory is False
    assert other.organization_id is None
    assert (result.attributed, result.unattributed) == (1, 1)


def test_local_watch_syncs_immediately_and_retries_a_failed_run(monkeypatch):
    from unittest.mock import Mock

    import pytest

    from api.domains.costs import sync

    synchronizer = Mock()
    synchronizer.run_once.side_effect = [RuntimeError("transient outage"), None]
    monkeypatch.setattr(sync, "build_synchronizer", lambda: synchronizer)
    monkeypatch.setattr("sys.argv", ["cost-sync", "--watch"])
    waits = []

    def wait(seconds):
        waits.append(seconds)
        if len(waits) == 2:
            raise KeyboardInterrupt

    monkeypatch.setattr(sync.time, "sleep", wait)
    with pytest.raises(KeyboardInterrupt):
        sync.main()
    assert synchronizer.run_once.call_count == 2
    assert len(waits) == 2
    assert all(0 < seconds <= 900 for seconds in waits)


def test_one_shot_cost_sync_still_reports_failure(monkeypatch):
    from unittest.mock import Mock

    import pytest

    from api.domains.costs import sync

    synchronizer = Mock()
    synchronizer.run_once.side_effect = RuntimeError("outage")
    monkeypatch.setattr(sync, "build_synchronizer", lambda: synchronizer)
    monkeypatch.setattr("sys.argv", ["cost-sync"])
    with pytest.raises(RuntimeError, match="outage"):
        sync.main()
    assert synchronizer.run_once.call_count == 1
