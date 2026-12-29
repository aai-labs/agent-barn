import ast
import http.client
import importlib.util
import io
import json
import socket
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from types import ModuleType
from typing import Any, Self
from unittest.mock import Mock, call

import pytest

from api.domains.communications.plugins.approvals import APPROVAL_METADATA_KEY

_ADAPTER_PATH = Path(__file__).parents[2] / "domains" / "agents" / "scripts" / "communications-runtime-adapter.py"
_NOTICES_PLUGIN_PATH = _ADAPTER_PATH.parent / "hermes" / "plugins" / "agentbarn-notices" / "__init__.py"


def _load_adapter(
    monkeypatch: pytest.MonkeyPatch,
    *,
    runtime_kind: str | None = None,
    verbose_mode: bool | None = None,
) -> ModuleType:
    env = {
        "COMMUNICATIONS_URL": "http://communications.test",
        "COMMUNICATIONS_API_KEY": "communications-key",
        "COMMUNICATIONS_PROTOCOL_VERSION": "2",
        "AGENT_ID": "agent-1",
        "RUNTIME_API_URL": "http://runtime.test",
        "RUNTIME_API_KEY": "runtime-key",
        "RUNTIME_MODEL": "test-model",
    }
    if runtime_kind is not None:
        env["RUNTIME_KIND"] = runtime_kind
    if verbose_mode is not None:
        env["VERBOSE_MODE"] = "true" if verbose_mode else "false"
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("AGENTBARN_RUN_SESSIONS_DIR", tempfile.mkdtemp(prefix="agentbarn-run-sessions-"))
    monkeypatch.syspath_prepend(str(_ADAPTER_PATH.parent))
    spec = importlib.util.spec_from_file_location("communications_runtime_adapter_test", _ADAPTER_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError("Could not load Communications runtime adapter")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_notices_plugin() -> ModuleType:
    spec = importlib.util.spec_from_file_location("agentbarn_notices_test", _NOTICES_PLUGIN_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError("Could not load the notices plugin")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _delivery() -> dict:
    return {
        "delivery_id": "delivery-1",
        "connection_id": "connection-1",
        "envelope": {
            "text": "hello",
            "location": {"id": "user-1", "thread_id": "thread-1"},
        },
    }


def _sse_bytes(events: list[tuple[str, dict]]) -> list[bytes]:
    """Mirrors Hermes's real wire format: no `event:` SSE field, just a bare
    `data:` line whose JSON body carries the type in its own "event" key."""
    lines: list[bytes] = []
    for event, payload in events:
        lines.append(f"data: {json.dumps({**payload, 'event': event})}\n".encode())
        lines.append(b"\n")
    return lines


class _StreamStillOpen(BaseException):
    """Marks the point a fake SSE response would otherwise block forever on a
    real, still-connected stream (e.g. Hermes holding a run open pending
    approval). Deliberately not an Exception subclass so it passes through
    the adapter's `except Exception` handlers uncaught, unlike a real EOF."""


class _FakeSSEResponse:
    def __init__(self, lines: list[bytes], *, then_block: bool = False) -> None:
        self._lines = lines
        self._then_block = then_block

    def __enter__(self):
        def _iter():
            yield from self._lines
            if self._then_block:
                raise _StreamStillOpen

        return _iter()

    def __exit__(self, *_args: object) -> bool:
        return False


_DELIVERY: dict[str, Any] = {
    "delivery_id": "delivery-1",
    "connection_id": "conn-1",
    "envelope": {"text": "hello", "location": {"id": "chan-1", "thread_id": None}},
}


def _fake_urlopen(events: list[tuple[str, dict]], *, then_block: bool = False):
    def _urlopen(_req, timeout=900):
        return _FakeSSEResponse(_sse_bytes(events), then_block=then_block)

    return _urlopen


def test_adapter_reads_approval_clicks_under_the_key_every_plugin_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes")

    assert adapter._APPROVAL_METADATA_KEY == APPROVAL_METADATA_KEY


def test_adapter_source_parses_for_the_oldest_runtime_image() -> None:
    ast.parse(_ADAPTER_PATH.read_text(), filename=str(_ADAPTER_PATH), feature_version=(3, 12))


def test_run_delivery_posts_reply_then_completion(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch)
    calls: list[tuple[str, dict | None]] = []

    def fake_request(_method: str, url: str, *, headers: dict[str, str], payload: dict | None = None, **_):
        del headers
        calls.append((url, payload))

    def fake_turn(url: str, *, payload: dict, **_):
        calls.append((url, payload))
        return {"choices": [{"message": {"content": "agent reply"}}]}

    monkeypatch.setattr(adapter, "http_request", fake_request)
    monkeypatch.setattr(adapter, "runtime_turn_request", fake_turn)

    adapter.run_delivery_chat_completions(_delivery())

    assert [url for url, _ in calls] == [
        "http://runtime.test/v1/chat/completions",
        "http://communications.test/agents/agent-1/deliveries/delivery-1/replies",
        "http://communications.test/agents/agent-1/deliveries/delivery-1/complete",
    ]
    assert calls[1][1] == {"idempotency_key": "delivery-1", "text": "agent reply"}
    assert calls[2][1] == {"succeeded": True}


def test_communications_calls_are_bounded_so_a_stall_cannot_park_the_worker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The delivery worker claims inside http_request, so an unbounded wait there
    stops claiming entirely and logs nothing -- indistinguishable from idle."""
    adapter = _load_adapter(monkeypatch)
    timeouts: list[float | None] = []

    class Response:
        status = 204

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_: object) -> bool:
            return False

    def fake_urlopen(_req: Any, timeout: float | None = None) -> Response:
        timeouts.append(timeout)
        return Response()

    monkeypatch.setattr(adapter.urllib.request, "urlopen", fake_urlopen)

    adapter.renew_delivery_lease("delivery-1")

    assert timeouts == [adapter._REQUEST_TIMEOUT_SECONDS]
    assert adapter._REQUEST_TIMEOUT_SECONDS < adapter._RUNTIME_TURN_TIMEOUT_SECONDS


def test_cancel_during_runtime_work_suppresses_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch)
    calls: list[tuple[str, dict | None]] = []

    def fake_request(_method: str, url: str, *, headers: dict[str, str], payload: dict | None = None, **_):
        del headers
        calls.append((url, payload))

    def fake_turn(url: str, *, payload: dict, **_):
        calls.append((url, payload))
        adapter.IN_FLIGHT.request_cancel("delivery-1")
        return {"choices": [{"message": {"content": "late reply"}}]}

    monkeypatch.setattr(adapter, "http_request", fake_request)
    monkeypatch.setattr(adapter, "runtime_turn_request", fake_turn)

    adapter.run_delivery_chat_completions(_delivery())

    assert not any(url.endswith("/replies") for url, _ in calls)
    assert calls[-1][1] == {
        "succeeded": False,
        "error_code": "CANCELLED",
        "error_message": "Cancelled by user",
    }


def test_cancel_before_delivery_start_is_applied_when_delivery_begins(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch)
    in_flight = adapter.InFlightDeliveries()

    assert in_flight.request_cancel("delivery-1") is None
    in_flight.begin("delivery-1")

    assert in_flight.is_cancel_requested("delivery-1") is True


def test_control_stream_wakes_delivery_worker_and_routes_cancel(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch)
    worker = Mock()
    cancel = Mock()
    monkeypatch.setattr(adapter, "request_local_cancel", cancel)
    response = io.BytesIO(
        b'data: {"type":"delivery_available"}\n\n'
        b'data: {"type":"delivery_cancelled","delivery_id":"delivery-1"}\n\n'
        b"data: not-json\n\n"
    )

    class Response:
        status = 200

        def __enter__(self):
            return response

        def __exit__(self, *_args):
            return None

    monkeypatch.setattr(adapter.urllib.request, "urlopen", lambda *_args, **_kwargs: Response())

    adapter.consume_control_stream(worker)

    worker.wake.assert_called_once_with()
    cancel.assert_called_once_with("delivery-1")


def test_main_backs_off_after_a_clean_control_stream_close(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch)
    worker = Mock()
    monkeypatch.setattr(adapter, "DeliveryWorker", lambda: worker)
    monkeypatch.setattr(adapter, "consume_control_stream", Mock(side_effect=[None, KeyboardInterrupt]))
    sleep = Mock()
    monkeypatch.setattr(adapter.time, "sleep", sleep)

    with pytest.raises(KeyboardInterrupt):
        adapter.main()

    worker.start.assert_called_once_with()
    sleep.assert_has_calls([call(1)])


def test_delivery_worker_safety_poll_claims_without_a_control_signal(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch)
    delivery = _delivery()
    responses: list[dict | None] = [delivery, None]
    claim = Mock(side_effect=lambda *_args, **_kwargs: responses.pop(0))
    run_delivery = Mock()
    monkeypatch.setattr(adapter, "http_request", claim)
    monkeypatch.setattr(adapter, "run_delivery", run_delivery)

    class Wake:
        def __init__(self) -> None:
            self.wait_calls: list[float] = []
            self.wait_count = 0

        def wait(self, *, timeout: float) -> bool:
            self.wait_calls.append(timeout)
            self.wait_count += 1
            if self.wait_count == 1:
                return False
            raise KeyboardInterrupt

        def clear(self) -> None:
            return None

    wake = Wake()
    monkeypatch.setattr(adapter, "report_interrupted_deliveries", Mock())
    monkeypatch.setattr(adapter, "wait_for_runtime", Mock())
    worker = adapter.DeliveryWorker()
    worker._wake = wake

    with pytest.raises(KeyboardInterrupt):
        worker._run()

    assert wake.wait_calls == [adapter.CLAIM_SAFETY_POLL_INTERVAL_SECONDS] * 2
    assert claim.call_count == 2
    run_delivery.assert_called_once_with(delivery)


def test_hermes_run_completed_relays_only_the_final_reply_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes", verbose_mode=False)
    calls: list[tuple[str, dict | None]] = []

    def fake_http_request(method, url, *, headers, payload=None):
        calls.append((url, payload))
        if url.endswith("/v1/runs"):
            return {"run_id": "run-1"}
        return None

    monkeypatch.setattr(adapter, "http_request", fake_http_request)
    monkeypatch.setattr(
        adapter.urllib.request,
        "urlopen",
        _fake_urlopen(
            [
                ("tool.started", {"tool": "web_search", "preview": "rback meaning"}),
                ("run.completed", {"text": "final answer"}),
            ]
        ),
    )

    adapter._run_and_drain(_DELIVERY, adapter.session_key_for(_DELIVERY))

    reply_texts = [payload["text"] for url, payload in calls if url.endswith("/replies") and payload is not None]
    assert reply_texts == ["final answer"]
    complete_calls = [payload for url, payload in calls if url.endswith("/complete")]
    assert complete_calls == [{"succeeded": True}]


def test_hermes_verbose_mode_relays_progress_events_when_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes", verbose_mode=True)
    calls: list[tuple[str, dict | None]] = []

    def fake_http_request(method, url, *, headers, payload=None):
        calls.append((url, payload))
        if url.endswith("/v1/runs"):
            return {"run_id": "run-1"}
        return None

    monkeypatch.setattr(adapter, "http_request", fake_http_request)
    monkeypatch.setattr(
        adapter.urllib.request,
        "urlopen",
        _fake_urlopen(
            [
                ("tool.started", {"tool": "search_files", "preview": "rbac"}),
                ("run.completed", {"text": "final answer"}),
            ]
        ),
    )

    adapter._run_and_drain(_DELIVERY, adapter.session_key_for(_DELIVERY))

    reply_texts = [payload["text"] for url, payload in calls if url.endswith("/replies") and payload is not None]
    assert reply_texts == ['Searching the codebase for files matching "rbac"', "final answer"]


def test_progress_events_are_withheld_from_a_platform_that_refuses_them(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes", verbose_mode=True)
    calls: list[tuple[str, dict | None]] = []

    def fake_http_request(method, url, *, headers, payload=None):
        calls.append((url, payload))
        if url.endswith("/v1/runs"):
            return {"run_id": "run-1"}
        return None

    monkeypatch.setattr(adapter, "http_request", fake_http_request)
    monkeypatch.setattr(
        adapter.urllib.request,
        "urlopen",
        _fake_urlopen(
            [
                ("tool.started", {"tool": "search_files", "preview": "rbac"}),
                ("subagent.start", {"goal": "check the mailbox"}),
                ("run.completed", {"text": "final answer"}),
            ]
        ),
    )
    delivery = {**_DELIVERY, "progress_updates": False}

    adapter._run_and_drain(delivery, adapter.session_key_for(delivery))

    reply_texts = [payload["text"] for url, payload in calls if url.endswith("/replies") and payload is not None]
    assert reply_texts == ["final answer"]


def test_approval_requests_reach_a_platform_that_refuses_progress_events(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes", verbose_mode=True)
    calls: list[tuple[str, dict | None]] = []

    def fake_http_request(method, url, *, headers, payload=None):
        calls.append((url, payload))
        if url.endswith("/v1/runs"):
            return {"run_id": "run-1"}
        return None

    monkeypatch.setattr(adapter, "http_request", fake_http_request)
    monkeypatch.setattr(
        adapter.urllib.request,
        "urlopen",
        _fake_urlopen(
            [
                ("tool.started", {"tool": "search_files", "preview": "rbac"}),
                ("approval.request", {"command": "rm -rf build", "choices": ["once", "deny"]}),
            ],
            then_block=True,
        ),
    )
    delivery = {**_DELIVERY, "progress_updates": False}

    with pytest.raises(_StreamStillOpen):
        adapter._run_and_drain(delivery, adapter.session_key_for(delivery))

    reply_texts = [payload["text"] for url, payload in calls if url.endswith("/replies") and payload is not None]
    assert reply_texts == ["```\nrm -rf build\n```\nReply with one of: once, deny"]


def test_approval_prompt_keeps_a_long_command_reviewable(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes")
    limit = adapter._APPROVAL_COMMAND_MAX_CHARS

    short = adapter._approval_prompt(adapter._bounded_command("echo hi"), ["once", "deny"])
    assert short == "```\necho hi\n```\nReply with one of: once, deny"

    overlong = adapter._approval_prompt(adapter._bounded_command("x" * (limit + 40)), ["once"])
    assert "[40 more characters not shown]" in overlong
    assert overlong.startswith("```\n") and overlong.endswith("Reply with one of: once")

    escaped = adapter._approval_prompt(adapter._bounded_command("cat <<'EOF'\n```\nEOF"), ["once"])
    assert escaped.count("```") == 2


def test_a_late_approval_answer_is_not_handed_to_the_model(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes")
    calls: list[tuple[str, dict | None]] = []
    monkeypatch.setattr(
        adapter, "http_request", lambda method, url, *, headers, payload=None: calls.append((url, payload))
    )

    delivery = {
        **_DELIVERY,
        "envelope": {
            **_DELIVERY["envelope"],
            "text": "once",
            "provider_metadata": {"approval_id": "run-1:1.0"},
        },
    }
    handled = adapter.resolve_pending_approval(adapter.session_key_for(delivery), delivery)

    assert handled is True
    assert not any(url.endswith("/approval") for url, _ in calls)
    assert [payload["text"] for url, payload in calls if url.endswith("/replies") and payload is not None] == [
        "No command is waiting for approval."
    ]


def test_an_ordinary_message_is_untouched_when_no_approval_is_pending(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes")

    handled = adapter.resolve_pending_approval(adapter.session_key_for(_DELIVERY), _DELIVERY)

    assert handled is False


def test_a_typed_choice_word_still_reaches_the_model_when_nothing_is_pending(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes")

    for word in ("deny", "once", "always", "session"):
        delivery = {**_DELIVERY, "envelope": {**_DELIVERY["envelope"], "text": word}}
        assert adapter.resolve_pending_approval(adapter.session_key_for(delivery), delivery) is False


def test_a_click_from_an_already_resolved_run_cannot_answer_the_current_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes")
    calls: list[tuple[str, dict | None]] = []
    monkeypatch.setattr(
        adapter, "http_request", lambda method, url, *, headers, payload=None: calls.append((url, payload))
    )

    session_key = adapter.session_key_for(_DELIVERY)
    adapter._PENDING_APPROVALS[session_key] = {
        "run_id": "run-2",
        "approval_id": "run-2:2.0",
        "delivery_id": "delivery-1",
        "choices": ["once", "deny"],
    }
    delivery = {
        **_DELIVERY,
        "envelope": {**_DELIVERY["envelope"], "text": "once", "provider_metadata": {"approval_id": "run-1:1.0"}},
    }

    handled = adapter.resolve_pending_approval(session_key, delivery)

    assert handled is True
    assert not any(url.endswith("/approval") for url, _ in calls)
    assert adapter._PENDING_APPROVALS[session_key]["run_id"] == "run-2"


def test_a_click_from_the_pending_run_resolves_it(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes")
    calls: list[tuple[str, dict | None]] = []
    monkeypatch.setattr(
        adapter, "http_request", lambda method, url, *, headers, payload=None: calls.append((url, payload))
    )

    session_key = adapter.session_key_for(_DELIVERY)
    adapter._PENDING_APPROVALS[session_key] = {
        "run_id": "run-1",
        "approval_id": "run-1:1.0",
        "delivery_id": "delivery-1",
        "choices": ["once", "deny"],
    }
    delivery = {
        **_DELIVERY,
        "envelope": {**_DELIVERY["envelope"], "text": "once", "provider_metadata": {"approval_id": "run-1:1.0"}},
    }

    assert adapter.resolve_pending_approval(session_key, delivery) is True
    assert [payload for url, payload in calls if url.endswith("/approval")] == [{"choice": "once"}]
    assert session_key not in adapter._PENDING_APPROVALS


def _drain_one_approval(adapter, monkeypatch: pytest.MonkeyPatch, choices: list[str]) -> tuple[dict, str]:
    calls: list[tuple[str, dict | None]] = []

    def fake_http_request(method, url, *, headers, payload=None):
        calls.append((url, payload))
        if url.endswith("/v1/runs"):
            return {"run_id": "run-1"}
        return None

    monkeypatch.setattr(adapter, "http_request", fake_http_request)
    monkeypatch.setattr(
        adapter.urllib.request,
        "urlopen",
        _fake_urlopen([("approval.request", {"command": "rm -rf build", "choices": choices})], then_block=True),
    )
    session_key = adapter.session_key_for(_DELIVERY)
    with pytest.raises(_StreamStillOpen):
        adapter._run_and_drain(_DELIVERY, session_key)
    return next(payload for url, payload in calls if url.endswith("/replies") and payload), session_key


def test_manual_mode_offers_only_per_command_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APPROVAL_MODE", "manual")
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes")

    reply, session_key = _drain_one_approval(adapter, monkeypatch, ["once", "session", "always", "deny"])

    assert reply["approval"]["choices"] == ["once", "deny"]
    assert reply["text"].endswith("Reply with one of: once, deny")
    assert adapter._PENDING_APPROVALS[session_key]["choices"] == ["once", "deny"]


def test_auto_mode_still_offers_every_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("APPROVAL_MODE", raising=False)
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes")

    reply, _ = _drain_one_approval(adapter, monkeypatch, ["once", "session", "always", "deny"])

    assert reply["approval"]["choices"] == ["once", "session", "always", "deny"]


def test_an_answer_that_was_not_offered_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes")
    calls: list[tuple[str, dict | None]] = []
    monkeypatch.setattr(
        adapter, "http_request", lambda method, url, *, headers, payload=None: calls.append((url, payload))
    )
    session_key = adapter.session_key_for(_DELIVERY)
    adapter._PENDING_APPROVALS[session_key] = {
        "run_id": "run-1",
        "approval_id": "run-1:1.0",
        "delivery_id": "delivery-1",
        "choices": ["once", "deny"],
    }
    delivery = {**_DELIVERY, "envelope": {**_DELIVERY["envelope"], "text": "always"}}

    assert adapter.resolve_pending_approval(session_key, delivery) is True
    assert not any(url.endswith("/approval") for url, _ in calls)
    assert [payload["text"] for url, payload in calls if url.endswith("/replies") and payload is not None] == [
        "Please reply with one of: once, deny"
    ]
    assert session_key in adapter._PENDING_APPROVALS


def test_text_that_is_not_a_choice_still_reaches_the_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes")
    calls: list[tuple[str, dict | None]] = []
    monkeypatch.setattr(
        adapter, "http_request", lambda method, url, *, headers, payload=None: calls.append((url, payload))
    )
    session_key = adapter.session_key_for(_DELIVERY)
    adapter._PENDING_APPROVALS[session_key] = {
        "run_id": "run-1",
        "approval_id": "run-1:1.0",
        "delivery_id": "delivery-1",
        "choices": ["once", "deny"],
    }
    delivery = {**_DELIVERY, "envelope": {**_DELIVERY["envelope"], "text": "what does that command do?"}}

    adapter.resolve_pending_approval(session_key, delivery)

    assert [payload for url, payload in calls if url.endswith("/approval")] == [
        {"choice": "what does that command do?"}
    ]


def test_approve_still_means_once(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes")
    calls: list[tuple[str, dict | None]] = []
    monkeypatch.setattr(
        adapter, "http_request", lambda method, url, *, headers, payload=None: calls.append((url, payload))
    )
    session_key = adapter.session_key_for(_DELIVERY)
    adapter._PENDING_APPROVALS[session_key] = {
        "run_id": "run-1",
        "approval_id": "run-1:1.0",
        "delivery_id": "delivery-1",
        "choices": ["once", "deny"],
    }
    delivery = {**_DELIVERY, "envelope": {**_DELIVERY["envelope"], "text": "approve"}}

    assert adapter.resolve_pending_approval(session_key, delivery) is True
    assert [payload for url, payload in calls if url.endswith("/approval")] == [{"choice": "once"}]


def test_a_hermes_approval_is_answered_by_what_an_email_says_not_its_framing(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes")
    session_key = adapter.session_key_for(_DELIVERY)
    adapter._PENDING_APPROVALS[session_key] = {
        "run_id": "run-1",
        "approval_id": "run-1:1",
        "delivery_id": "delivery-0",
        "choices": ["once", "deny"],
    }
    sent: list[dict | None] = []
    monkeypatch.setattr(
        adapter,
        "http_request",
        lambda _method, url, *, headers, payload=None, **_: sent.append(payload) if url.endswith("/approval") else None,
    )

    framed = {**_DELIVERY["envelope"], "text": "You have received the email below\n\napprove"}
    adapter.run_delivery({**_DELIVERY, "envelope": framed, "answer": "approve"})

    assert sent == [{"choice": "once"}]


def test_the_same_command_asked_twice_in_one_run_is_posted_twice(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes")
    calls: list[tuple[str, dict | None]] = []

    def fake_http_request(method, url, *, headers, payload=None):
        calls.append((url, payload))
        if url.endswith("/v1/runs"):
            return {"run_id": "run-1"}
        return None

    monkeypatch.setattr(adapter, "http_request", fake_http_request)
    monkeypatch.setattr(
        adapter.urllib.request,
        "urlopen",
        _fake_urlopen(
            [
                ("approval.request", {"command": "rm -rf build", "choices": ["once", "deny"], "timestamp": 1.0}),
                ("approval.request", {"command": "rm -rf build", "choices": ["once", "deny"], "timestamp": 2.0}),
            ],
            then_block=True,
        ),
    )

    with pytest.raises(_StreamStillOpen):
        adapter._run_and_drain(_DELIVERY, adapter.session_key_for(_DELIVERY))

    keys = [payload["idempotency_key"] for url, payload in calls if url.endswith("/replies") and payload is not None]
    assert len(keys) == 2
    assert keys[0] != keys[1]


def test_an_overlong_command_still_yields_a_valid_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes")
    limit = adapter._APPROVAL_COMMAND_MAX_CHARS

    bounded = adapter._bounded_command("x" * 100_001)

    assert len(bounded) < 100_000
    assert bounded.startswith("x" * limit)
    assert "more characters not shown" in bounded
    assert adapter._bounded_command(12345) == "12345"


def test_each_approval_in_a_run_gets_its_own_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes")

    first = adapter._approval_id("run-1", {"timestamp": 1.5}, 1)
    assert first == adapter._approval_id("run-1", {"timestamp": 1.5}, 9)
    assert first != adapter._approval_id("run-1", {"timestamp": 2.5}, 1)
    assert first != adapter._approval_id("run-2", {"timestamp": 1.5}, 1)
    assert adapter._approval_id("run-1", {}, 4) == "run-1:4"


def test_progress_line_renders_full_sentences_for_known_tools(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes", verbose_mode=True)

    assert (
        adapter._progress_line("tool.started", {"tool": "search_files", "preview": "rbac"})
        == 'Searching the codebase for files matching "rbac"'
    )
    assert (
        adapter._progress_line("tool.started", {"tool": "read_file", "preview": "catalog.py L1-120"})
        == "Reading catalog.py (lines 1-120)"
    )
    assert (
        adapter._progress_line("tool.started", {"tool": "write_file", "preview": "/opt/data/notes.md"})
        == "Writing changes to /opt/data/notes.md"
    )
    assert (
        adapter._progress_line("tool.started", {"tool": "memory", "preview": '+memory: "Remembered word: pineapple"'})
        == "Saving a note to memory: Remembered word: pineapple"
    )
    assert (
        adapter._progress_line("subagent.start", {"goal": "audit RBAC"}) == "Starting a subagent to work on: audit RBAC"
    )
    assert adapter._progress_line("tool.started", {"tool": "web_search", "preview": "hermes docs"}) == (
        "Running web_search: hermes docs"
    )


def test_hermes_reasoning_available_is_never_relayed_even_with_verbose_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Confirmed against a live run: reasoning.available is a preview of the
    final answer truncated at a fixed length, not a distinct "thinking" step —
    relaying it produces a cut-off message followed by the full one. It must
    never be posted, regardless of verbose mode."""
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes", verbose_mode=True)
    calls: list[tuple[str, dict | None]] = []

    def fake_http_request(method, url, *, headers, payload=None):
        calls.append((url, payload))
        if url.endswith("/v1/runs"):
            return {"run_id": "run-1"}
        return None

    monkeypatch.setattr(adapter, "http_request", fake_http_request)
    monkeypatch.setattr(
        adapter.urllib.request,
        "urlopen",
        _fake_urlopen(
            [
                ("reasoning.available", {"text": "Here are 4 things rback could mean:\n\n1. RBAC — a common sec"}),
                (
                    "run.completed",
                    {"output": "Here are 4 things rback could mean:\n\n1. RBAC — a common security model..."},
                ),
            ]
        ),
    )

    adapter._run_and_drain(_DELIVERY, adapter.session_key_for(_DELIVERY))

    reply_texts = [payload["text"] for url, payload in calls if url.endswith("/replies") and payload is not None]
    assert reply_texts == ["Here are 4 things rback could mean:\n\n1. RBAC — a common security model..."]


def test_hermes_reclaim_does_not_start_a_second_concurrent_run_for_the_same_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A slow turn that outlives the 120s claim lease gets reclaimed and
    re-claimed server-side while the original background thread is still
    genuinely working — starting a second /v1/runs here would double the work
    and race two runs against the same session's memory."""
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes")
    run_calls: list[dict] = []
    release = threading.Event()

    def fake_http_request(method, url, *, headers, payload=None):
        if url.endswith("/v1/runs"):
            assert payload is not None
            run_calls.append(payload)
            release.wait(timeout=5)
            return {"run_id": "run-1"}
        return None

    monkeypatch.setattr(adapter, "http_request", fake_http_request)
    monkeypatch.setattr(adapter.urllib.request, "urlopen", _fake_urlopen([("run.completed", {"output": "done"})]))

    session_key = adapter.session_key_for(_DELIVERY)
    adapter.run_delivery_hermes(_DELIVERY)
    try:
        running = adapter._ACTIVE_RUNS[session_key]
        assert running.is_alive()
        reclaimed_delivery = {**_DELIVERY, "delivery_id": "delivery-2"}
        adapter.run_delivery_hermes(reclaimed_delivery)
    finally:
        release.set()
        running.join(timeout=5)

    assert len(run_calls) == 1
    assert session_key not in adapter._ACTIVE_RUNS


def test_hermes_second_delivery_for_an_active_session_is_acknowledged(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes")
    calls: list[tuple[str, dict | None]] = []
    release = threading.Event()

    def fake_http_request(method, url, *, headers, payload=None):
        calls.append((url, payload))
        if url.endswith("/v1/runs"):
            release.wait(timeout=5)
            return {"run_id": "run-1"}
        return None

    monkeypatch.setattr(adapter, "http_request", fake_http_request)
    monkeypatch.setattr(adapter.urllib.request, "urlopen", _fake_urlopen([("run.completed", {"output": "done"})]))

    session_key = adapter.session_key_for(_DELIVERY)
    adapter.run_delivery_hermes(_DELIVERY)
    running = adapter._ACTIVE_RUNS[session_key]
    try:
        second_delivery = {**_DELIVERY, "delivery_id": "delivery-2"}
        adapter.run_delivery_hermes(second_delivery)
    finally:
        release.set()
        running.join(timeout=5)

    reply_calls = [payload for url, payload in calls if url.endswith("/replies") and payload is not None]
    assert reply_calls == [
        {
            "idempotency_key": "delivery-2",
            "text": "I'm still working on your previous message. Please try again shortly.",
        },
        {"idempotency_key": "delivery-1:1", "text": "done"},
    ]
    completion_calls = [payload for url, payload in calls if url.endswith("/complete")]
    assert completion_calls == [{"succeeded": True}, {"succeeded": True}]


def test_hermes_progress_relay_is_best_effort_and_rate_limited(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes", verbose_mode=True)
    calls: list[tuple[str, dict | None]] = []

    def fake_http_request(method, url, *, headers, payload=None):
        calls.append((url, payload))
        if url.endswith("/replies") and payload and payload["idempotency_key"] == "delivery-1:1":
            raise RuntimeError("provider unavailable")

    monkeypatch.setattr(adapter, "http_request", fake_http_request)
    monkeypatch.setattr(adapter.time, "monotonic", lambda: 10.0)
    monkeypatch.setattr(
        adapter.urllib.request,
        "urlopen",
        _fake_urlopen(
            [
                ("tool.started", {"tool": "search_files", "preview": "first"}),
                ("tool.started", {"tool": "search_files", "preview": "second"}),
                ("run.completed", {"text": "final answer"}),
            ]
        ),
    )

    adapter._drain_run("run-1", _DELIVERY["delivery_id"], adapter.session_key_for(_DELIVERY))

    reply_calls = [payload for url, payload in calls if url.endswith("/replies") and payload is not None]
    assert reply_calls == [
        {"idempotency_key": "delivery-1:1", "text": 'Searching the codebase for files matching "first"'},
        {"idempotency_key": "delivery-1:3", "text": "final answer"},
    ]
    assert [payload for url, payload in calls if url.endswith("/complete")] == [{"succeeded": True}]


def _drain_live(
    monkeypatch: pytest.MonkeyPatch,
    events: list[tuple[str, dict]],
    *,
    live_updates: bool = True,
    verbose_mode: bool = False,
    clock_step: float = 1.0,
    refuse_live: bool = False,
) -> list[tuple[str, str, dict | None]]:
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes", verbose_mode=verbose_mode)
    calls: list[tuple[str, str, dict | None]] = []
    clock = iter(float(i) * clock_step for i in range(1_000))

    def fake_http_request(method, url, *, headers, payload=None):
        calls.append((method, url, payload))
        if refuse_live and url.endswith("/live"):
            raise RuntimeError("HTTP 404: Communication Delivery not found")

    monkeypatch.setattr(adapter, "http_request", fake_http_request)
    monkeypatch.setattr(adapter.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(adapter.urllib.request, "urlopen", _fake_urlopen(events))

    adapter._drain_run(
        "run-1",
        _DELIVERY["delivery_id"],
        adapter.session_key_for(_DELIVERY),
        live_updates=live_updates,
    )
    return calls


def _live_updates(calls: list[tuple[str, str, dict | None]]) -> list[tuple[str | None, str | None]]:
    return [
        (payload["text"], payload["status"])
        for method, url, payload in calls
        if method == "PUT" and url.endswith("/deliveries/delivery-1/live") and payload is not None
    ]


def test_hermes_text_before_a_tool_moves_from_the_answer_to_the_status(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _drain_live(
        monkeypatch,
        [
            ("message.delta", {"delta": "Let me "}),
            ("message.delta", {"delta": "check."}),
            ("tool.started", {"tool": "web_search", "preview": "weather"}),
            ("message.delta", {"delta": "It is sunny."}),
            ("run.completed", {"text": "It is sunny."}),
        ],
    )

    assert _live_updates(calls) == [
        ("Let me ", None),
        ("Let me check.", None),
        (None, "Let me check."),
        ("It is sunny.", None),
    ]
    assert [payload["text"] for _, url, payload in calls if url.endswith("/replies") and payload] == ["It is sunny."]


def test_hermes_status_names_a_step_written_without_text_and_shortens_long_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    long_text = "Let me\n\n look " + "x" * 300
    calls = _drain_live(
        monkeypatch,
        [
            ("tool.started", {"tool": "read_file", "preview": "notes.md L1-20"}),
            ("subagent.start", {"goal": "compare prices"}),
            ("message.delta", {"delta": long_text}),
            ("tool.started", {"tool": "web_search", "preview": "prices"}),
            ("run.completed", {"text": "Done."}),
        ],
    )

    statuses = [status for _, status in _live_updates(calls)]
    collapsed = " ".join(long_text.split())
    assert statuses == [
        "Reading notes.md (lines 1-20)",
        "Starting a subagent to work on: compare prices",
        None,
        collapsed[:199] + "…",
    ]


def test_hermes_live_text_is_sent_at_most_twice_a_second_and_a_step_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _drain_live(
        monkeypatch,
        [
            ("message.delta", {"delta": "One "}),
            ("message.delta", {"delta": "two "}),
            ("message.delta", {"delta": "three"}),
            ("tool.started", {"tool": "web_search", "preview": "numbers"}),
            ("run.completed", {"text": "Done."}),
        ],
        clock_step=0.1,
    )

    assert _live_updates(calls) == [("One ", None), (None, "One two three")]


def test_hermes_approval_request_clears_live_text_and_status(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _drain_live(
        monkeypatch,
        [
            ("message.delta", {"delta": "I need to run it."}),
            ("approval.request", {"command": "rm -rf /tmp/x", "choices": ["once", "deny"]}),
            ("run.completed", {"text": "Done."}),
        ],
    )

    assert _live_updates(calls) == [("I need to run it.", None), (None, None)]


def test_hermes_status_is_sent_after_the_verbose_progress_reply_it_follows(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _drain_live(
        monkeypatch,
        [
            ("tool.started", {"tool": "web_search", "preview": "weather"}),
            ("run.completed", {"text": "Sunny."}),
        ],
        verbose_mode=True,
    )

    assert [(url.rsplit("/", 1)[-1], payload) for _, url, payload in calls[:2]] == [
        ("replies", {"idempotency_key": "delivery-1:1", "text": "Running web_search: weather"}),
        ("live", {"text": None, "status": "Running web_search: weather"}),
    ]


def test_hermes_live_updates_stay_off_for_a_platform_that_cannot_show_them(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _drain_live(
        monkeypatch,
        [
            ("message.delta", {"delta": "Hello"}),
            ("tool.started", {"tool": "web_search", "preview": "hello"}),
            ("run.completed", {"text": "Hello"}),
        ],
        live_updates=False,
    )

    assert _live_updates(calls) == []
    assert [payload for _, url, payload in calls if url.endswith("/complete")] == [{"succeeded": True}]


def test_a_refused_live_update_stops_live_updates_but_not_the_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _drain_live(
        monkeypatch,
        [
            ("message.delta", {"delta": "Hel"}),
            ("tool.started", {"tool": "web_search", "preview": "hello"}),
            ("message.delta", {"delta": "lo"}),
            ("run.completed", {"text": "Hello"}),
        ],
        refuse_live=True,
    )

    assert [url for method, url, _ in calls if method == "PUT"] == [
        "http://communications.test/agents/agent-1/deliveries/delivery-1/live"
    ]
    assert [payload["text"] for _, url, payload in calls if url.endswith("/replies") and payload] == ["Hello"]
    assert [payload for _, url, payload in calls if url.endswith("/complete")] == [{"succeeded": True}]


def _openclaw_turn_with_live_events(
    monkeypatch: pytest.MonkeyPatch,
    events_during_call: list[dict],
    *,
    live_updates: bool = True,
    events_after_call: tuple[dict, ...] = (),
) -> tuple[ModuleType, list[tuple[str, str, dict | None]]]:
    adapter = _load_adapter(monkeypatch)
    calls: list[tuple[str, str, dict | None]] = []
    clock = iter(float(i) for i in range(1_000))

    def fake_request(method: str, url: str, *, headers: dict[str, str], payload: dict | None = None, **_):
        del headers
        calls.append((method, url, payload))

    def fake_turn(url: str, *, payload: dict, **_):
        calls.append(("POST", url, payload))
        for event in events_during_call:
            adapter.live_events().apply(event)
        return {"choices": [{"message": {"content": "It is sunny."}}]}

    monkeypatch.setattr(adapter, "http_request", fake_request)
    monkeypatch.setattr(adapter, "runtime_turn_request", fake_turn)
    monkeypatch.setattr(adapter.time, "monotonic", lambda: next(clock))

    adapter.run_delivery_chat_completions({**_delivery(), "live_updates": live_updates})
    for event in events_after_call:
        adapter.live_events().apply(event)
    return adapter, calls


def _openclaw_live_updates(calls: list[tuple[str, str, dict | None]]) -> list[tuple[str | None, str | None]]:
    return [
        (payload["text"], payload["status"])
        for method, url, payload in calls
        if method == "PUT" and url.endswith("/deliveries/delivery-1/live") and payload is not None
    ]


_OPENCLAW_SESSION = "connection:connection-1:user-1:thread-1"


def test_openclaw_tool_starts_show_live_for_the_turn_whatever_form_its_session_key_takes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, calls = _openclaw_turn_with_live_events(
        monkeypatch,
        [
            {"session_key": f"agent:main:{_OPENCLAW_SESSION.upper()}", "tool": "exec", "detail": "ls -la"},
            {"session_key": "connection:other:user-2:main", "tool": "exec", "detail": "whoami"},
            {"session_key": _OPENCLAW_SESSION, "tool": "web_search"},
            {"session_key": _OPENCLAW_SESSION, "detail": "no tool"},
        ],
        events_after_call=({"session_key": _OPENCLAW_SESSION, "tool": "exec", "detail": "date"},),
    )

    assert _openclaw_live_updates(calls) == [
        (None, "Running exec: ls -la"),
        (None, "web_search"),
    ]
    assert [url.rsplit("/", 1)[-1] for method, url, _ in calls if method != "PUT"] == [
        "completions",
        "replies",
        "complete",
    ]


def test_openclaw_turn_takes_no_live_events_without_live_updates(monkeypatch: pytest.MonkeyPatch) -> None:
    _, calls = _openclaw_turn_with_live_events(
        monkeypatch,
        [{"session_key": _OPENCLAW_SESSION, "tool": "exec", "detail": "date"}],
        live_updates=False,
    )

    assert _openclaw_live_updates(calls) == []


def test_the_live_listener_hands_posted_events_to_the_open_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch)
    calls: list[tuple[str, dict | None]] = []
    monkeypatch.setattr(
        adapter, "http_request", lambda method, url, *, headers, payload=None: calls.append((url, payload))
    )
    turn = adapter.LiveTurn("delivery-1")
    adapter.live_events().open(_OPENCLAW_SESSION, turn)
    server = adapter.live_events().serve(0)
    assert server is not None
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def post(path: str, body: dict) -> int:
        request = urllib.request.Request(
            f"{base}{path}", data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}
        )
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status
        except urllib.error.HTTPError as exc:
            return exc.code

    try:
        statuses = [
            post("/live", {"session_key": _OPENCLAW_SESSION, "tool": "exec", "detail": "date"}),
            post("/live", {"session_key": "unknown", "tool": "exec", "detail": "ignored"}),
            post("/other", {"session_key": _OPENCLAW_SESSION, "tool": "exec", "detail": "ignored"}),
        ]
    finally:
        server.shutdown()
        server.server_close()

    assert statuses == [204, 204, 404]
    assert calls == [
        (
            "http://communications.test/agents/agent-1/deliveries/delivery-1/live",
            {"text": None, "status": "Running exec: date"},
        )
    ]


def test_a_parent_agent_and_a_bot_listen_on_their_own_ports_for_their_own_turns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: dict[str, list[dict | None]] = {"parent": [], "bot": []}
    adapters = {}
    for name, payloads in sent.items():
        adapter = _load_adapter(monkeypatch)
        monkeypatch.setattr(
            adapter,
            "http_request",
            lambda method, url, *, headers, payload=None, payloads=payloads: payloads.append(payload),
        )
        adapters[name] = adapter
    sessions = {"parent": "agent:main:connection:c1:u1:main", "bot": "agent:bot-1:connection:c2:u1:main"}
    servers = {}
    for name, adapter in adapters.items():
        adapter.live_events().open(sessions[name].split(":", 2)[2], adapter.LiveTurn(f"delivery-{name}"))
        servers[name] = adapter.live_events().serve(0)
        assert servers[name] is not None

    try:
        for name, server in servers.items():
            for session in sessions.values():
                request = urllib.request.Request(
                    f"http://127.0.0.1:{server.server_address[1]}/live",
                    data=json.dumps({"session_key": session, "tool": "exec", "detail": name}).encode(),
                    headers={"Content-Type": "application/json"},
                )
                with urllib.request.urlopen(request, timeout=5):
                    pass
    finally:
        for server in servers.values():
            server.shutdown()
            server.server_close()

    assert servers["parent"].server_address != servers["bot"].server_address
    assert sent == {
        "parent": [{"text": None, "status": "Running exec: parent"}],
        "bot": [{"text": None, "status": "Running exec: bot"}],
    }


def test_hermes_approval_request_relays_regardless_of_verbose_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes", verbose_mode=False)
    calls: list[tuple[str, dict | None]] = []

    def fake_http_request(method, url, *, headers, payload=None):
        calls.append((url, payload))
        if url.endswith("/v1/runs"):
            return {"run_id": "run-1"}
        return None

    monkeypatch.setattr(adapter, "http_request", fake_http_request)
    monkeypatch.setattr(
        adapter.urllib.request,
        "urlopen",
        _fake_urlopen(
            [
                ("approval.request", {"command": "rm -rf /tmp/x", "choices": ["once", "deny"]}),
            ],
            then_block=True,
        ),
    )

    session_key = adapter.session_key_for(_DELIVERY)
    with pytest.raises(_StreamStillOpen):
        adapter._run_and_drain(_DELIVERY, session_key)

    reply_calls = [payload for url, payload in calls if url.endswith("/replies") and payload is not None]
    assert len(reply_calls) == 1
    assert "rm -rf /tmp/x" in reply_calls[0]["text"]
    assert reply_calls[0]["approval"] == {
        "approval_id": adapter._PENDING_APPROVALS[session_key]["approval_id"],
        "command": "rm -rf /tmp/x",
        "choices": ["once", "deny"],
    }
    assert not any(url.endswith("/complete") for url, _ in calls)
    assert adapter._PENDING_APPROVALS[session_key]["run_id"] == "run-1"


def test_an_approval_answer_is_matched_past_the_provider_mention(monkeypatch: pytest.MonkeyPatch) -> None:
    """A Slack reply carries the bot mention like any other message, so the raw
    envelope text is never exactly a choice and the run re-prompts forever."""
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes")
    session_key = adapter.session_key_for(_DELIVERY)
    adapter._PENDING_APPROVALS[session_key] = {
        "run_id": "run-1",
        "approval_id": "run-1:1.0",
        "delivery_id": "delivery-1",
        "choices": ["once", "session", "always", "deny"],
    }
    calls: list[tuple[str, dict | None]] = []

    def fake_http_request(method, url, *, headers, payload=None):
        calls.append((url, payload))

    monkeypatch.setattr(adapter, "http_request", fake_http_request)
    monkeypatch.setattr(
        adapter,
        "_run_and_drain",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("should not start a new run")),
    )

    reply_delivery = {
        **_DELIVERY,
        "delivery_id": "delivery-2",
        "envelope": {**_DELIVERY["envelope"], "text": "<@U0BTHDYS4TY> always"},
    }
    adapter.run_delivery_hermes(reply_delivery)

    approval_calls = [(url, payload) for url, payload in calls if url.endswith("/v1/runs/run-1/approval")]
    assert approval_calls == [("http://runtime.test/v1/runs/run-1/approval", {"choice": "always"})]
    assert session_key not in adapter._PENDING_APPROVALS


def test_hermes_second_delivery_for_pending_session_resolves_approval(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes")
    session_key = adapter.session_key_for(_DELIVERY)
    adapter._PENDING_APPROVALS[session_key] = {
        "run_id": "run-1",
        "approval_id": "run-1:1.0",
        "delivery_id": "delivery-1",
        "choices": ["once", "deny"],
    }
    calls: list[tuple[str, dict | None]] = []

    def fake_http_request(method, url, *, headers, payload=None):
        calls.append((url, payload))

    monkeypatch.setattr(adapter, "http_request", fake_http_request)
    monkeypatch.setattr(
        adapter,
        "_run_and_drain",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("should not start a new run")),
    )

    reply_delivery = {**_DELIVERY, "delivery_id": "delivery-2", "envelope": {**_DELIVERY["envelope"], "text": "once"}}
    adapter.run_delivery_hermes(reply_delivery)

    approval_calls = [(url, payload) for url, payload in calls if url.endswith("/v1/runs/run-1/approval")]
    assert approval_calls == [("http://runtime.test/v1/runs/run-1/approval", {"choice": "once"})]
    assert session_key not in adapter._PENDING_APPROVALS
    complete_calls = [(url, payload) for url, payload in calls if url.endswith("/complete")]
    assert complete_calls == [
        (
            "http://communications.test/agents/agent-1/deliveries/delivery-2/complete",
            {"succeeded": True},
        )
    ]


def test_hermes_stream_closing_without_a_terminal_event_fails_the_delivery(monkeypatch: pytest.MonkeyPatch) -> None:
    """A run whose SSE stream ends without run.completed/failed (e.g. Hermes
    crashed mid-run) must not be left dangling for the lease-expiry reclaim to
    silently retry forever with no visible error."""
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes")
    calls: list[tuple[str, dict | None]] = []

    def fake_http_request(method, url, *, headers, payload=None):
        calls.append((url, payload))
        if url.endswith("/v1/runs"):
            return {"run_id": "run-1"}
        return None

    monkeypatch.setattr(adapter, "http_request", fake_http_request)
    monkeypatch.setattr(
        adapter.urllib.request,
        "urlopen",
        _fake_urlopen([("reasoning.available", {"text": "thinking..."})]),
    )

    adapter._run_and_drain(_DELIVERY, adapter.session_key_for(_DELIVERY))

    complete_calls = [payload for url, payload in calls if url.endswith("/complete")]
    assert complete_calls == [
        {"succeeded": False, "error_code": "AGENT_INTERRUPTED", "error_message": "Run run-1 events stream ended early"}
    ]


def test_hermes_delivery_explicitly_resumes_its_durable_session(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes")
    requests = []
    monkeypatch.setattr(
        adapter,
        "http_request",
        lambda method, url, **kwargs: requests.append(kwargs) or {"run_id": "run-1"},
    )
    monkeypatch.setattr(adapter, "_drain_run", lambda *args: None)

    adapter._run_and_drain(_DELIVERY, adapter.session_key_for(_DELIVERY))

    assert requests[0]["payload"] == {
        "input": "hello",
        "session_id": "connection:conn-1:chan-1:root",
        "resume_session": True,
    }


def test_a_pod_with_bots_names_the_agent_in_every_session_key(monkeypatch):
    monkeypatch.setenv("RUNTIME_SESSION_PREFIX", "agent:main:")
    adapter = _load_adapter(monkeypatch, runtime_kind="openclaw")

    assert adapter.session_key_for(_delivery()) == "agent:main:connection:connection-1:user-1:thread-1"


def test_a_pod_without_bots_keeps_its_session_keys(monkeypatch):
    monkeypatch.delenv("RUNTIME_SESSION_PREFIX", raising=False)
    adapter = _load_adapter(monkeypatch, runtime_kind="openclaw")

    assert adapter.session_key_for(_delivery()) == "connection:connection-1:user-1:thread-1"


def test_a_hermes_run_names_its_conversation_while_it_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tools that act for the person in the conversation find it by the run id Hermes binds them to."""
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes")
    session_key = adapter.session_key_for(_DELIVERY)
    recorded = Path(adapter._RUN_SESSIONS_DIR) / "run-1"
    seen_during_run: list[str] = []

    def fake_http_request(method, url, *, headers, payload=None):
        if url.endswith("/v1/runs"):
            return {"run_id": "run-1"}
        if url.endswith("/replies"):
            seen_during_run.append(recorded.read_text())
        return None

    monkeypatch.setattr(adapter, "http_request", fake_http_request)
    monkeypatch.setattr(adapter.urllib.request, "urlopen", _fake_urlopen([("run.completed", {"text": "done"})]))

    adapter._run_and_drain(_DELIVERY, session_key)

    assert seen_during_run == [session_key]
    assert not recorded.exists()


def test_a_run_id_that_is_not_a_plain_name_is_not_recorded(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes")
    adapter._remember_run_session("../escape", "connection:x:y:z")
    assert list(Path(adapter._RUN_SESSIONS_DIR).iterdir()) == []


class _SilentRuntime:
    """A runtime that accepts one turn and never answers, recording when the adapter hangs up."""

    def __init__(self) -> None:
        self._server = socket.create_server(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{self._server.getsockname()[1]}"
        self.turn_received = threading.Event()
        self.hung_up = threading.Event()
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        connection, _ = self._server.accept()
        with connection:
            received = b""
            while b"\r\n\r\n" not in received:
                received += connection.recv(65536)
            self.turn_received.set()
            while connection.recv(65536):
                pass
            self.hung_up.set()


def test_stopping_an_openclaw_turn_hangs_up_on_the_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch)
    runtime = _SilentRuntime()
    monkeypatch.setattr(adapter, "RUNTIME_API_URL", runtime.url)
    completions: list[dict | None] = []
    monkeypatch.setattr(
        adapter,
        "http_request",
        lambda _method, url, *, headers, payload=None, **_: (
            completions.append(payload) if url.endswith("/complete") else None
        ),
    )
    turn = threading.Thread(target=adapter.run_delivery_chat_completions, args=(_delivery(),), daemon=True)
    turn.start()
    assert runtime.turn_received.wait(5)

    adapter.request_local_cancel("delivery-1")

    assert runtime.hung_up.wait(5)
    turn.join(5)
    assert completions == [{"succeeded": False, "error_code": "CANCELLED", "error_message": "Cancelled by user"}]


def test_an_openclaw_turn_cancelled_before_it_starts_never_reaches_the_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch)
    turn = Mock()
    completions: list[dict | None] = []
    monkeypatch.setattr(adapter, "runtime_turn_request", turn)
    monkeypatch.setattr(
        adapter,
        "http_request",
        lambda _method, url, *, headers, payload=None, **_: (
            completions.append(payload) if url.endswith("/complete") else None
        ),
    )

    adapter.request_local_cancel("delivery-1")
    adapter.run_delivery_chat_completions(_delivery())

    turn.assert_not_called()
    assert completions == [{"succeeded": False, "error_code": "CANCELLED", "error_message": "Cancelled by user"}]


def test_stopping_a_hermes_turn_stops_its_run(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes")
    calls: list[tuple[str, dict | None]] = []

    def fake_http_request(method, url, *, headers, payload=None):
        calls.append((url, payload))
        return {"run_id": "run-1"} if url.endswith("/v1/runs") else None

    def events_after_a_stop(_req, timeout=900):
        abort = adapter.IN_FLIGHT.request_cancel("delivery-1")
        abort()
        return _FakeSSEResponse(_sse_bytes([("run.cancelled", {})]))

    monkeypatch.setattr(adapter, "http_request", fake_http_request)
    monkeypatch.setattr(adapter.urllib.request, "urlopen", events_after_a_stop)

    adapter._run_and_drain(_DELIVERY, adapter.session_key_for(_DELIVERY))

    assert [url for url, _ in calls if "/v1/runs" in url] == [
        "http://runtime.test/v1/runs",
        "http://runtime.test/v1/runs/run-1/stop",
    ]
    assert [payload for url, payload in calls if url.endswith("/complete")] == [
        {"succeeded": False, "error_code": "CANCELLED", "error_message": "Cancelled by user"}
    ]


def test_a_hermes_stop_that_arrives_before_the_run_starts_stops_it_once_started(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes")
    calls: list[str] = []

    def fake_http_request(method, url, *, headers, payload=None):
        calls.append(url)
        if url.endswith("/v1/runs"):
            adapter.request_local_cancel("delivery-1")
            return {"run_id": "run-1"}
        return None

    def fake_urlopen(req, timeout=900):
        calls.append(req.full_url)
        return _FakeSSEResponse(_sse_bytes([("run.cancelled", {})]))

    monkeypatch.setattr(adapter, "http_request", fake_http_request)
    monkeypatch.setattr(adapter.urllib.request, "urlopen", fake_urlopen)

    adapter._run_and_drain(_DELIVERY, adapter.session_key_for(_DELIVERY))

    assert calls[:3] == [
        "http://runtime.test/v1/runs",
        "http://runtime.test/v1/runs/run-1/stop",
        "http://runtime.test/v1/runs/run-1/events",
    ]


def test_a_hermes_turn_cancelled_before_it_starts_never_reaches_the_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes")
    calls: list[tuple[str, dict | None]] = []

    def fake_http_request(method, url, *, headers, payload=None):
        calls.append((url, payload))

    monkeypatch.setattr(adapter, "http_request", fake_http_request)

    adapter.request_local_cancel("delivery-1")
    adapter._run_and_drain(_DELIVERY, adapter.session_key_for(_DELIVERY))

    assert not any("/v1/runs" in url for url, _ in calls)
    assert [payload for url, payload in calls if url.endswith("/complete")] == [
        {"succeeded": False, "error_code": "CANCELLED", "error_message": "Cancelled by user"}
    ]


def test_an_openclaw_turn_renews_its_claim_while_the_runtime_works(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch)
    renewed = threading.Event()
    monkeypatch.setattr(adapter, "_LEASE_HEARTBEAT_SECONDS", 0.01)

    def fake_http_request(method, url, *, headers, payload=None, **_):
        if "/renew" in url:
            renewed.set()
            return {"cancel_requested": False}
        return None

    def fake_turn(url, *, payload, **_):
        assert renewed.wait(5)
        return {"choices": [{"message": {"content": "agent reply"}}]}

    monkeypatch.setattr(adapter, "http_request", fake_http_request)
    monkeypatch.setattr(adapter, "runtime_turn_request", fake_turn)

    adapter.run_delivery_chat_completions(_delivery())

    assert renewed.is_set()


def test_a_cancel_whose_signal_was_missed_is_found_when_the_claim_is_renewed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = _load_adapter(monkeypatch)
    hung_up = threading.Event()
    completions: list[dict | None] = []
    monkeypatch.setattr(adapter, "_LEASE_HEARTBEAT_SECONDS", 0.01)
    monkeypatch.setattr(adapter, "_disconnect", lambda _connection: hung_up.set())

    def fake_http_request(method, url, *, headers, payload=None, **_):
        if "/renew" in url:
            return {"cancel_requested": True}
        if url.endswith("/complete"):
            completions.append(payload)
        return None

    def fake_turn(url, *, payload, on_connected, **_):
        on_connected(object())
        assert hung_up.wait(5)
        raise ConnectionResetError("closed by the adapter")

    monkeypatch.setattr(adapter, "http_request", fake_http_request)
    monkeypatch.setattr(adapter, "runtime_turn_request", fake_turn)

    adapter.run_delivery_chat_completions(_delivery())

    assert completions == [{"succeeded": False, "error_code": "CANCELLED", "error_message": "Cancelled by user"}]


def test_a_failed_abort_is_tried_again_until_it_stops_the_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch)
    attempts: list[int] = []
    hung_up = threading.Event()
    completions: list[dict | None] = []
    monkeypatch.setattr(adapter, "_LEASE_HEARTBEAT_SECONDS", 0.01)

    def flaky_disconnect(_connection) -> None:
        attempts.append(1)
        if len(attempts) == 1:
            raise OSError("the runtime did not answer")
        hung_up.set()

    monkeypatch.setattr(adapter, "_disconnect", flaky_disconnect)

    def fake_http_request(method, url, *, headers, payload=None, **_):
        if "/renew" in url:
            return {"cancel_requested": True}
        if url.endswith("/complete"):
            completions.append(payload)
        return None

    def fake_turn(url, *, payload, on_connected, **_):
        on_connected(object())
        assert hung_up.wait(5)
        time.sleep(0.1)
        raise ConnectionResetError("closed by the adapter")

    monkeypatch.setattr(adapter, "http_request", fake_http_request)
    monkeypatch.setattr(adapter, "runtime_turn_request", fake_turn)

    adapter.run_delivery_chat_completions(_delivery())

    assert len(attempts) == 2
    assert completions == [{"succeeded": False, "error_code": "CANCELLED", "error_message": "Cancelled by user"}]


@pytest.mark.parametrize(
    ("renewal_error", "lease_seconds"),
    [("HTTP 404: Communication Delivery not found", 120), ("HTTP 503: unavailable", 0.05)],
    ids=["claim-gone", "lease-ran-out"],
)
def test_a_turn_whose_claim_is_lost_is_stopped(
    monkeypatch: pytest.MonkeyPatch, renewal_error: str, lease_seconds: float
) -> None:
    adapter = _load_adapter(monkeypatch)
    hung_up = threading.Event()
    monkeypatch.setattr(adapter, "_LEASE_HEARTBEAT_SECONDS", 0.01)
    monkeypatch.setattr(adapter, "_LEASE_SECONDS", lease_seconds)
    monkeypatch.setattr(adapter, "_disconnect", lambda _connection: hung_up.set())

    def fake_http_request(method, url, *, headers, payload=None, **_):
        if "/renew" in url:
            raise RuntimeError(renewal_error)

    def fake_turn(url, *, payload, on_connected, **_):
        on_connected(object())
        assert hung_up.wait(5)
        raise ConnectionResetError("closed by the adapter")

    monkeypatch.setattr(adapter, "http_request", fake_http_request)
    monkeypatch.setattr(adapter, "runtime_turn_request", fake_turn)

    adapter.run_delivery_chat_completions(_delivery())

    assert hung_up.is_set()


def test_renewals_that_hang_do_not_keep_a_turn_running_past_its_lease(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch)
    hung_up = threading.Event()
    stopped_after: list[float] = []
    monkeypatch.setattr(adapter, "_LEASE_HEARTBEAT_SECONDS", 0.2)
    monkeypatch.setattr(adapter, "_LEASE_SECONDS", 0.3)
    monkeypatch.setattr(adapter, "_REQUEST_TIMEOUT_SECONDS", 1.0)
    started = time.monotonic()

    def disconnect(_connection) -> None:
        stopped_after.append(time.monotonic() - started)
        hung_up.set()

    monkeypatch.setattr(adapter, "_disconnect", disconnect)

    def fake_http_request(method, url, *, headers, payload=None, timeout=1.0, **_):
        if "/renew" in url:
            time.sleep(timeout)
            raise TimeoutError("timed out")

    def fake_turn(url, *, payload, on_connected, **_):
        on_connected(object())
        assert hung_up.wait(5)
        raise ConnectionResetError("closed by the adapter")

    monkeypatch.setattr(adapter, "http_request", fake_http_request)
    monkeypatch.setattr(adapter, "runtime_turn_request", fake_turn)

    adapter.run_delivery_chat_completions(_delivery())

    assert stopped_after[0] < 0.3 + 0.2


def test_a_renewal_slower_than_its_timeout_does_not_keep_a_turn_past_its_lease(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch)
    hung_up = threading.Event()
    stopped_after: list[float] = []
    monkeypatch.setattr(adapter, "_LEASE_HEARTBEAT_SECONDS", 0.2)
    monkeypatch.setattr(adapter, "_LEASE_SECONDS", 0.3)
    started = time.monotonic()

    def disconnect(_connection) -> None:
        stopped_after.append(time.monotonic() - started)
        hung_up.set()

    monkeypatch.setattr(adapter, "_disconnect", disconnect)

    def fake_http_request(method, url, *, headers, payload=None, **_):
        if "/renew" in url:
            time.sleep(1.0)
            raise TimeoutError("still reading a slow response")

    def fake_turn(url, *, payload, on_connected, **_):
        on_connected(object())
        assert hung_up.wait(5)
        raise ConnectionResetError("closed by the adapter")

    monkeypatch.setattr(adapter, "http_request", fake_http_request)
    monkeypatch.setattr(adapter, "runtime_turn_request", fake_turn)

    adapter.run_delivery_chat_completions(_delivery())

    assert stopped_after[0] < 0.3 + 0.15


def test_reconnecting_the_control_stream_renews_in_flight_claims_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch)
    adapter.IN_FLIGHT.begin("delivery-1")
    renew_now = adapter.IN_FLIGHT.renew_signal("delivery-1")

    class Response:
        status = 200

        def __enter__(self):
            return io.BytesIO(b"")

        def __exit__(self, *_args):
            return None

    monkeypatch.setattr(adapter.urllib.request, "urlopen", lambda *_args, **_kwargs: Response())

    adapter.consume_control_stream(Mock())

    assert renew_now is not None and renew_now.is_set()


def test_a_cancel_signal_runs_the_turns_abort_off_the_control_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch)
    aborted = threading.Event()
    adapter.IN_FLIGHT.begin("delivery-1")
    adapter.IN_FLIGHT.set_abort("delivery-1", aborted.set)

    adapter.request_local_cancel("delivery-1")

    assert aborted.wait(5)


def _completion_codes(adapter, monkeypatch: pytest.MonkeyPatch, *, cancel: bool = False) -> tuple[list[str], list[str]]:
    replies: list[str] = []
    codes: list[str] = []

    def fake_http_request(_method, url, *, headers, payload=None, **_):
        del headers
        body = payload or {}
        if url.endswith("/v1/runs"):
            if cancel:
                adapter.IN_FLIGHT.request_cancel(_DELIVERY["delivery_id"])
            return {"run_id": "run-1"}
        if url.endswith("/replies"):
            replies.append(body["text"])
        if url.endswith("/complete"):
            codes.append(body.get("error_code", "succeeded"))
        return None

    monkeypatch.setattr(adapter, "http_request", fake_http_request)
    return replies, codes


@pytest.mark.parametrize(
    ("outcome", "code"),
    [
        (http.client.RemoteDisconnected("closed"), "AGENT_INTERRUPTED"),
        (ConnectionResetError(), "AGENT_INTERRUPTED"),
        (ConnectionRefusedError(), "ConnectionRefusedError"),
        ("No response from OpenClaw.", "EMPTY_REPLY"),
        ("", "EMPTY_REPLY"),
        (None, "EMPTY_REPLY"),
    ],
)
def test_openclaw_turn_without_an_answer_says_why(monkeypatch: pytest.MonkeyPatch, outcome, code: str) -> None:
    adapter = _load_adapter(monkeypatch)
    replies, codes = _completion_codes(adapter, monkeypatch)

    def fake_turn(_url: str, **_):
        if isinstance(outcome, Exception):
            raise outcome
        return {"choices": [{"message": {"content": outcome}}]}

    monkeypatch.setattr(adapter, "runtime_turn_request", fake_turn)

    adapter.run_delivery_chat_completions(_delivery())

    assert (replies, codes) == ([], [code])


@pytest.mark.parametrize(
    ("events", "interrupted", "cancel", "code"),
    [
        ([("run.completed", {"output": "half an ans"})], True, False, "AGENT_INTERRUPTED"),
        ([("run.failed", {"error": "boom"})], True, False, "AGENT_INTERRUPTED"),
        ([("run.cancelled", {})], False, False, "AGENT_INTERRUPTED"),
        ([], False, False, "AGENT_INTERRUPTED"),
        ([("run.completed", {"output": " "})], False, False, "EMPTY_REPLY"),
        ([("run.cancelled", {})], True, True, "CANCELLED"),
    ],
)
def test_hermes_turn_without_an_answer_says_why(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, events: list, interrupted: bool, cancel: bool, code: str
) -> None:
    monkeypatch.setenv("AGENTBARN_INTERRUPTED_TURNS_DIR", str(tmp_path))
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes")
    plugin = _load_notices_plugin()
    replies, codes = _completion_codes(adapter, monkeypatch, cancel=cancel)
    session_key = adapter.session_key_for(_DELIVERY)
    stream = _fake_urlopen(events)

    def fake_urlopen(request, timeout=900):
        plugin._on_session_end(task_id=session_key, interrupted=interrupted)
        return stream(request, timeout)

    monkeypatch.setattr(adapter.urllib.request, "urlopen", fake_urlopen)

    adapter._run_and_drain(_DELIVERY, session_key)

    assert (replies, codes) == ([], [code])
    assert list(tmp_path.iterdir()) == []


def test_an_interruption_left_by_an_earlier_turn_does_not_end_the_next_one(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("AGENTBARN_INTERRUPTED_TURNS_DIR", str(tmp_path))
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes")
    session_key = adapter.session_key_for(_DELIVERY)
    plugin = _load_notices_plugin()
    plugin._on_session_end(task_id=session_key, interrupted=True)
    plugin._on_session_end(task_id="cron_job_1", interrupted=True)
    assert len(list(tmp_path.iterdir())) == 1
    replies, codes = _completion_codes(adapter, monkeypatch)
    monkeypatch.setattr(adapter.urllib.request, "urlopen", _fake_urlopen([("run.completed", {"output": "done"})]))

    adapter._run_and_drain(_DELIVERY, session_key)

    assert (replies, codes) == (["done"], ["succeeded"])


def test_a_restarted_adapter_claims_only_after_its_report_is_accepted_and_the_runtime_listens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = _load_adapter(monkeypatch)
    steps: list[str] = []
    report = Mock(side_effect=[RuntimeError("HTTP 409: Agent is not running"), None])
    connect = Mock(side_effect=[ConnectionRefusedError(), Mock()])

    def fake_http_request(_method, url, *, headers, payload=None, **_):
        del headers, payload
        steps.append(url.rsplit("/", 1)[-1])
        if url.endswith("/interrupted"):
            return report()
        raise KeyboardInterrupt

    def fake_connect(address, timeout):
        del timeout
        steps.append(f"connect {address[0]}:{address[1]}")
        return connect()

    monkeypatch.setattr(adapter, "http_request", fake_http_request)
    monkeypatch.setattr(adapter.socket, "create_connection", fake_connect)
    monkeypatch.setattr(adapter.time, "sleep", Mock())
    worker = adapter.DeliveryWorker()
    worker.wake()

    with pytest.raises(KeyboardInterrupt):
        worker._run()

    assert steps == ["interrupted", "interrupted", "connect runtime.test:80", "connect runtime.test:80", "claim"]


def test_an_api_without_the_interrupted_route_does_not_stop_claiming(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch)
    report = Mock(side_effect=[RuntimeError("HTTP 503: busy"), RuntimeError('HTTP 404: {"detail":"Not Found"}')])
    monkeypatch.setattr(adapter, "http_request", report)
    monkeypatch.setattr(adapter.time, "sleep", Mock())

    adapter.report_interrupted_deliveries()

    assert report.call_count == 2


class _ResetStream(_FakeSSEResponse):
    def __enter__(self):
        def _iter():
            yield from self._lines
            raise ConnectionResetError

        return _iter()


def _hermes_sends(
    adapter, monkeypatch: pytest.MonkeyPatch, route: str, failures: list[Exception], stream: _FakeSSEResponse
) -> list[tuple[str, str]]:
    sent: list[tuple[str, str]] = []

    def fake_http_request(_method, url, *, headers, payload=None, **_):
        del headers
        body = payload or {}
        if url.endswith("/v1/runs"):
            sent.append(("run", body["input"]))
            return {"run_id": "run-1"}
        name = url.rsplit("/", 1)[-1]
        if name in ("replies", "complete"):
            sent.append((name, body.get("idempotency_key") or body.get("error_code", "succeeded")))
        if name == route and failures:
            raise failures.pop(0)
        return None

    monkeypatch.setattr(adapter, "http_request", fake_http_request)
    monkeypatch.setattr(adapter.urllib.request, "urlopen", lambda *_args, **_kwargs: stream)
    monkeypatch.setattr(adapter, "_RETRY_SECONDS", 0.01)
    adapter._run_and_drain(_DELIVERY, adapter.session_key_for(_DELIVERY))
    return sent


_RUN = ("run", "hello")
_REPLY = ("replies", "delivery-1:1")
_DONE = ("complete", "succeeded")
_INTERRUPTED = ("complete", "AGENT_INTERRUPTED")


@pytest.mark.parametrize(
    ("route", "failure", "sent"),
    [
        ("replies", ConnectionResetError(), [_RUN, _REPLY, _REPLY, _DONE]),
        ("replies", RuntimeError("HTTP 502: bad gateway"), [_RUN, _REPLY, _REPLY, _DONE]),
        ("complete", http.client.IncompleteRead(b""), [_RUN, _REPLY, _DONE, _DONE]),
    ],
)
def test_a_lost_connection_to_agent_barn_resends_the_answer_without_a_second_run(
    monkeypatch: pytest.MonkeyPatch, route: str, failure: Exception, sent: list
) -> None:
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes")
    stream = _FakeSSEResponse(_sse_bytes([("run.completed", {"output": "done"})]))

    assert _hermes_sends(adapter, monkeypatch, route, [failure], stream) == sent


def test_a_lost_connection_to_the_runtime_is_an_interruption(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes")
    stream = _ResetStream(_sse_bytes([("message.delta", {"delta": "half"})]))

    sent = _hermes_sends(adapter, monkeypatch, "complete", [ConnectionResetError()], stream)

    assert sent == [_RUN, _INTERRUPTED, _INTERRUPTED]


def test_an_answer_that_cannot_be_sent_is_left_to_its_claim(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes")
    monkeypatch.setattr(adapter, "_LEASE_SECONDS", 0.1)
    stream = _FakeSSEResponse(_sse_bytes([("run.completed", {"output": "done"})]))

    sent = _hermes_sends(adapter, monkeypatch, "replies", [ConnectionResetError() for _ in range(1_000)], stream)

    assert len(sent) > 2
    assert set(sent) == {_RUN, _REPLY}


@pytest.mark.parametrize("runtime_kind", ["hermes", "openclaw"])
def test_a_message_claimed_as_a_turn_ends_starts_its_own_turn(
    monkeypatch: pytest.MonkeyPatch, runtime_kind: str
) -> None:
    adapter = _load_adapter(monkeypatch, runtime_kind=runtime_kind)
    replies: list[str] = []
    completed: list[str] = []
    both_done = threading.Event()

    def fake_http_request(method, url, *, headers, payload=None, **_):
        del method, headers
        if url.endswith("/v1/runs"):
            return {"run_id": "run-1"}
        if url.endswith("/replies") and payload is not None:
            replies.append(payload["text"])
        if url.endswith("/complete"):
            completed.append(url.split("/")[-2])
            if len(completed) == 1:
                adapter.run_delivery({**_DELIVERY, "delivery_id": "delivery-2"})
            else:
                both_done.set()
        return None

    monkeypatch.setattr(adapter, "http_request", fake_http_request)
    monkeypatch.setattr(
        adapter, "runtime_turn_request", lambda *_args, **_kwargs: {"choices": [{"message": {"content": "done"}}]}
    )
    monkeypatch.setattr(adapter.urllib.request, "urlopen", _fake_urlopen([("run.completed", {"output": "done"})]))

    adapter.run_delivery(_DELIVERY)

    assert both_done.wait(timeout=5)
    assert replies == ["done", "done"]
    assert completed == ["delivery-1", "delivery-2"]


@pytest.mark.parametrize("runtime_kind", ["hermes", "openclaw"])
def test_a_finished_turn_wakes_the_worker_for_the_next_message(
    monkeypatch: pytest.MonkeyPatch, runtime_kind: str
) -> None:
    adapter = _load_adapter(monkeypatch, runtime_kind=runtime_kind)
    monkeypatch.setattr(adapter, "http_request", Mock(side_effect=RuntimeError("HTTP 404: gone")))
    monkeypatch.setattr(adapter, "runtime_turn_request", Mock(side_effect=RuntimeError("HTTP 500: broken")))
    worker = adapter.DeliveryWorker()

    adapter.run_delivery(_DELIVERY)

    assert worker._wake.wait(timeout=5)


@pytest.mark.parametrize(("waited", "finishes"), [(10.0, True), (0.0, False)], ids=["waiting", "working"])
def test_only_time_spent_working_uses_up_an_openclaw_turn(
    monkeypatch: pytest.MonkeyPatch, waited: float, finishes: bool
) -> None:
    adapter = _load_adapter(monkeypatch)
    monkeypatch.setattr(adapter, "_APPROVAL_POLL_SECONDS", 0.02)
    server = socket.create_server(("127.0.0.1", 0))

    def answer_late() -> None:
        connection, _ = server.accept()
        with connection:
            connection.recv(65_536)
            time.sleep(0.5)
            try:
                connection.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}")
            except OSError:
                pass

    answering = threading.Thread(target=answer_late, daemon=True)
    answering.start()

    def request() -> dict:
        return adapter.runtime_turn_request(
            f"http://127.0.0.1:{server.getsockname()[1]}/v1/chat/completions",
            headers={},
            payload={},
            timeout=0.1,
            on_connected=lambda _connection: None,
            waited=lambda: waited,
        )

    try:
        if finishes:
            assert request() == {}
        else:
            with pytest.raises(TimeoutError):
                request()
    finally:
        answering.join(timeout=5)
        server.close()
