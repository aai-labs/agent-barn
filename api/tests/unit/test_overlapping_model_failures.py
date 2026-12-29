"""Overlapping turns share one failure record per model key, and the record does not say
which turn made the call, so its last error decides a turn's outcome only when no other turn
ran. A sentence the relay gave as a reply is recognised by its text, so it always does."""

import json

import pytest
from hamcrest import assert_that, contains_exactly, equal_to, has_entries

from api.tests.unit.test_bot_identity import _load_healthz
from api.tests.unit.test_communications_runtime_adapter import _delivery, _load_adapter

_COMPLETIONS = "/v1/chat/completions"


@pytest.fixture
def proxy_and_adapter(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTBARN_LLM_ERROR_MARKER", str(tmp_path / "marker.json"))
    monkeypatch.delenv("GATEWAY_MULTIPLEX_PROFILES", raising=False)
    return _load_healthz(), _load_adapter(monkeypatch)


def _record(proxy, status: int) -> None:
    proxy._record_terminal_llm_error(proxy._model_failure_code(_COMPLETIONS, status), "key")


def _run_turn(monkeypatch, adapter, turn) -> tuple[list[str], list[dict]]:
    replies: list[str] = []
    completions: list[dict] = []

    def fake_http_request(method, url, *, headers, payload=None, **_):
        if "/renew" in url:
            return {"cancel_requested": False}
        if url.endswith("/complete") and payload is not None:
            completions.append(payload)
        elif payload and "text" in payload:
            replies.append(payload["text"])
        return None

    monkeypatch.setattr(adapter, "http_request", fake_http_request)
    monkeypatch.setattr(adapter, "runtime_turn_request", lambda url, **_: turn())
    adapter.run_delivery_chat_completions(_delivery())
    return replies, completions


def test_a_turn_that_overlapped_another_keeps_its_own_retryable_error(proxy_and_adapter):
    proxy, adapter = proxy_and_adapter
    adapter._mark_turn_started("rate-limited")
    adapter._mark_turn_started("rejected")

    _record(proxy, 401)

    assert_that(
        adapter._failure("rate-limited", RuntimeError("HTTP 429: Too Many Requests")),
        has_entries(error_code="RuntimeError", error_message="HTTP 429: Too Many Requests"),
    )


def test_overlapping_turns_take_neither_failure_from_the_shared_record(proxy_and_adapter):
    proxy, adapter = proxy_and_adapter
    adapter._mark_turn_started("first")
    adapter._mark_turn_started("second")

    _record(proxy, 503)
    _record(proxy, 401)

    assert_that(adapter._terminal_llm_error("first"), equal_to(None))
    assert_that(adapter._terminal_llm_error("second"), equal_to(None))


def test_a_turn_that_overlapped_another_keeps_its_successful_reply(proxy_and_adapter, monkeypatch):
    proxy, adapter = proxy_and_adapter
    adapter._mark_turn_started("other")

    def turn():
        proxy._record_terminal_llm_error("SPEND_LIMIT_REACHED", "key")
        _record(proxy, 503)
        return {"choices": [{"message": {"content": "agent reply"}}]}

    replies, completions = _run_turn(monkeypatch, adapter, turn)

    assert_that(replies, contains_exactly("agent reply"))
    assert_that(completions, contains_exactly({"succeeded": True}))


def test_a_turn_alone_reports_a_spent_limit_instead_of_the_notice(proxy_and_adapter, monkeypatch):
    proxy, adapter = proxy_and_adapter

    def turn():
        proxy._record_terminal_llm_error("SPEND_LIMIT_REACHED", "key", "spend limit notice")
        return {"choices": [{"message": {"content": "spend limit notice"}}]}

    replies, completions = _run_turn(monkeypatch, adapter, turn)

    assert_that(replies, equal_to([]))
    assert_that(completions, contains_exactly(has_entries(succeeded=False, error_code="SPEND_LIMIT_REACHED")))


def test_a_turn_that_overlapped_another_still_fails_when_it_ends_with_the_notice(proxy_and_adapter, monkeypatch):
    proxy, adapter = proxy_and_adapter
    adapter._mark_turn_started("other")

    def turn():
        proxy._record_terminal_llm_error("SPEND_LIMIT_REACHED", "key", "spend limit notice")
        _record(proxy, 401)
        return {"choices": [{"message": {"content": "spend limit notice"}}]}

    replies, completions = _run_turn(monkeypatch, adapter, turn)

    assert_that(replies, equal_to([]))
    assert_that(completions, contains_exactly(has_entries(succeeded=False, error_code="SPEND_LIMIT_REACHED")))


def test_a_turn_alone_reports_a_rejected_key(proxy_and_adapter):
    proxy, adapter = proxy_and_adapter
    adapter._mark_turn_started("only")

    _record(proxy, 401)

    assert_that(adapter._terminal_llm_error("only"), equal_to("MODEL_KEY_REJECTED"))


def test_a_turn_started_after_overlapping_turns_ended_reads_the_record(proxy_and_adapter):
    proxy, adapter = proxy_and_adapter
    adapter._mark_turn_started("first")
    adapter._mark_turn_started("second")
    adapter._mark_turn_ended("first")
    adapter._mark_turn_ended("second")
    adapter._mark_turn_started("later")

    _record(proxy, 503)

    assert_that(adapter._terminal_llm_error("later"), equal_to("MODEL_UNAVAILABLE"))


def test_a_failure_from_before_the_turn_is_ignored(proxy_and_adapter, tmp_path):
    _, adapter = proxy_and_adapter
    adapter._mark_turn_started("later")
    started = adapter._TURN_STARTED["later"]

    (tmp_path / "marker.json").write_text(json.dumps({"code": "MODEL_KEY_REJECTED", "at": started - 1}))

    assert_that(adapter._terminal_llm_error("later"), equal_to(None))


def test_an_upstream_timeout_is_a_temporary_failure(proxy_and_adapter):
    proxy, _ = proxy_and_adapter

    assert_that(proxy._model_failure_code(_COMPLETIONS, 408), equal_to("MODEL_UNAVAILABLE"))
