"""Overlapping turns share one failure record per model key, so the adapter must not
report one turn's permanent failure for another turn that failed temporarily."""

import json

import pytest
from hamcrest import assert_that, equal_to

from api.tests.unit.test_bot_identity import _load_healthz
from api.tests.unit.test_communications_runtime_adapter import _load_adapter


@pytest.fixture
def proxy_and_adapter(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTBARN_LLM_ERROR_MARKER", str(tmp_path / "marker.json"))
    monkeypatch.delenv("GATEWAY_MULTIPLEX_PROFILES", raising=False)
    return _load_healthz(), _load_adapter(monkeypatch, runtime_kind="hermes")


def test_a_temporary_failure_is_not_reported_as_an_overlapping_turns_rejected_key(proxy_and_adapter):
    proxy, adapter = proxy_and_adapter
    adapter._mark_turn_started("first")
    adapter._mark_turn_started("second")

    proxy._record_terminal_llm_error(proxy._model_failure_code("/v1/chat/completions", 503), "key")
    proxy._record_terminal_llm_error(proxy._model_failure_code("/v1/chat/completions", 401), "key")

    assert_that(adapter._terminal_llm_error("first"), equal_to("MODEL_UNAVAILABLE"))
    assert_that(adapter._terminal_llm_error("second"), equal_to("MODEL_UNAVAILABLE"))


def test_a_rejected_key_alone_is_reported_as_such(proxy_and_adapter):
    proxy, adapter = proxy_and_adapter
    adapter._mark_turn_started("only")

    proxy._record_terminal_llm_error(proxy._model_failure_code("/v1/chat/completions", 401), "key")

    assert_that(adapter._terminal_llm_error("only"), equal_to("MODEL_KEY_REJECTED"))


def test_failures_from_before_the_turn_are_ignored(proxy_and_adapter):
    proxy, adapter = proxy_and_adapter
    proxy._record_terminal_llm_error("MODEL_UNAVAILABLE", "key")
    adapter._mark_turn_started("later")

    proxy._record_terminal_llm_error("MODEL_KEY_REJECTED", "key")

    assert_that(adapter._terminal_llm_error("later"), equal_to("MODEL_KEY_REJECTED"))


def test_a_spent_limit_wins_over_a_temporary_failure(proxy_and_adapter):
    proxy, adapter = proxy_and_adapter
    adapter._mark_turn_started("turn")

    proxy._record_terminal_llm_error("MODEL_UNAVAILABLE", "key")
    proxy._record_terminal_llm_error("SPEND_LIMIT_REACHED", "key")

    assert_that(adapter._terminal_llm_error("turn"), equal_to("SPEND_LIMIT_REACHED"))


def test_a_record_with_only_the_latest_failure_is_still_read(proxy_and_adapter, tmp_path):
    _, adapter = proxy_and_adapter
    adapter._mark_turn_started("turn")
    started = adapter._TURN_STARTED["turn"]

    (tmp_path / "marker.json").write_text(json.dumps({"code": "MODEL_KEY_REJECTED", "at": started + 1}))

    assert_that(adapter._terminal_llm_error("turn"), equal_to("MODEL_KEY_REJECTED"))


def test_an_upstream_timeout_is_a_temporary_failure(proxy_and_adapter):
    proxy, _ = proxy_and_adapter

    assert_that(proxy._model_failure_code("/v1/chat/completions", 408), equal_to("MODEL_UNAVAILABLE"))
