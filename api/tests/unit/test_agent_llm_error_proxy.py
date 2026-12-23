"""The in-pod proxy is the only thing that shapes what an Agent's user sees when a
model call fails, so both runtimes are exercised for real here rather than mocked.

A budget rejection arrives as a 400 whose error type is `budget_exceeded`, and its
upstream text names an internal team id — replacing it is the point.
"""

import http.client
import itertools
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from contextlib import contextmanager
from enum import StrEnum
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from pathlib import Path

import pytest
from hamcrest import assert_that, contains_string, equal_to, not_, starts_with

from api.domains.communications.error_details import normalize_communication_error

_SCRIPTS = Path(__file__).resolve().parents[2] / "domains" / "agents" / "scripts"
_HERMES = _SCRIPTS / "hermes" / "healthz-server.py"
_OPENCLAW = _SCRIPTS / "openclaw" / "healthz-server.js"
_START_ATTEMPTS = 3
_START_TIMEOUT_SECONDS = 15
_PORT_IN_USE_MARKERS = ("EADDRINUSE", "Address already in use", "Errno 98", "WinError 10048")

BUDGET_BODY = {
    "error": {
        "message": "Budget has been exceeded! Team=01a0a4cc-eed2-7420-aba6-05a48119f48c "
        "Current cost: 0.011985, Max budget: 0.01",
        "type": "budget_exceeded",
        "param": None,
        "code": "400",
    }
}
# An Agent's own limit: same error type, but the upstream text names the key instead.
KEY_BUDGET_BODY = {
    "error": {
        "message": "Budget has been exceeded! Key=88dc28d0f030c55ed4ab77ed8faf098196cb1c05df778539800c9f1243fe6b4b "
        "Spend=20.01, Max budget=20.0",
        "type": "budget_exceeded",
        "param": None,
        "code": "429",
    }
}
# Neutral on purpose: the same rejection comes back whether the Agent's own limit or
# its Organization's ran out, and nothing in-pod can tell them apart reliably.
SPEND_LIMIT_MESSAGE = (
    "A model spend limit has been reached, so this agent cannot reply right now. "
    "Contact your administrator to raise it or wait for the limit to renew."
)
# On credit there is no limit beneath the balance, so the reply says what to do about it.
CREDIT_MESSAGE = (
    "This organization has used all its credit, so this agent cannot reply right now. "
    "Ask the organization's owner to add more credit."
)
PROVIDER_OUT_OF_CREDIT_MESSAGE = (
    "The model provider's account has run out of credit. Ask a Platform Administrator to add credit."
)
PROVIDER_OUT_OF_CREDIT_BODY = {"error": {"message": "Insufficient credits", "type": "insufficient_quota"}}
_SHORT_DELAYS = {
    "hermes": {
        "(2, 5)": "(0.1, 0.1)",
        "(5, 10, 15)": "(0.1, 0.1, 0.1)",
        "_SILENCE_SECONDS = 120": "_SILENCE_SECONDS = 1",
        "_ANSWER_WITHIN_SECONDS = 280": "_ANSWER_WITHIN_SECONDS = 2.9",
    },
    "openclaw": {
        "[2_000, 5_000]": "[100, 100]",
        "[5_000, 10_000, 15_000]": "[100, 100, 100]",
        "SILENCE_MS = 120_000": "SILENCE_MS = 1_000",
        "ANSWER_WITHIN_MS = 280_000": "ANSWER_WITHIN_MS = 2_900",
    },
}
UPSTREAM_BODY = {"error": {"message": "upstream text", "type": "upstream"}}
WITH_TOOLS = {"model": "litellm/m", "tools": [{"type": "function"}], "messages": [{"role": "user", "content": "hi"}]}
UNKNOWN_MODEL_BODY = {"error": {"message": "model 'nope' not found", "type": "invalid_request_error"}}

_COUNT_START = """
import os, pathlib, socket, sys, time
starts = pathlib.Path(os.environ["STARTS_FILE"])
count = len(starts.read_text()) if starts.exists() else 0
starts.write_text("x" * (count + 1))
"""
_PORT_TAKEN_THEN_LISTEN = (
    _COUNT_START
    + """
if count == 0:
    sys.stderr.write("OSError: [Errno 98] Address already in use\\n")
    sys.stderr.flush()
    time.sleep(60)
server = socket.create_server(("127.0.0.1", int(os.environ["PORT"])))
while True:
    server.accept()[0].close()
"""
)
_CRASH = (
    _COUNT_START
    + """
sys.stderr.write("boom")
sys.exit(3)
"""
)


# Readiness is "something accepts on the child's port", so the port must be one nothing
# else can be on. A port from bind(0) is released before the child binds it, and under
# pytest-xdist another worker's bind(0) (say, a stand-in upstream answering 400) can take it
# first: the child then fails to bind while that stranger answers in its place. So each
# worker picks from a range of its own below every OS's ephemeral range (Linux 32768+,
# macOS 49152+), where neither the OS nor another worker hands out ports.
_PORT_RANGE_START = 20_000
_PORTS_PER_WORKER = 300  # 40 workers fit below 32768
_next_port = itertools.count()


def _worker_index() -> int:
    worker = os.environ.get("PYTEST_XDIST_WORKER", "")
    return int(worker.removeprefix("gw")) if worker.startswith("gw") else 0


def _free_port() -> int:
    base = _PORT_RANGE_START + (_worker_index() % 40) * _PORTS_PER_WORKER
    for _ in range(_PORTS_PER_WORKER):
        port = base + next(_next_port) % _PORTS_PER_WORKER
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
            except OSError:
                continue  # still held by an earlier child of this worker
        return port
    raise RuntimeError(f"no free port in {base}-{base + _PORTS_PER_WORKER - 1}")


@contextmanager
def _upstream(status: int, payload: dict, *later: tuple[int, dict], calls: list[bytes] | None = None):
    """Stands in for the proxy that would answer the Agent's model call."""
    answers = [(status, payload), *later]

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            pass

        def do_POST(self) -> None:
            received = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            if calls is not None:
                calls.append(received)
            answer_status, answer = answers.pop(0) if len(answers) > 1 else answers[0]
            body = json.dumps(answer).encode()
            self.send_response(answer_status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()


@contextmanager
def _faulty_upstream(answer: Callable[[BaseHTTPRequestHandler, threading.Event], None], calls: list[bytes]):
    over = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            pass

        def do_POST(self) -> None:
            calls.append(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            answer(self, over)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        over.set()
        server.shutdown()
        server.server_close()


def _begin(handler: BaseHTTPRequestHandler, status: int, length: int, text: bytes) -> None:
    handler.send_response(status)
    handler.send_header("Content-Type", "text/event-stream")
    handler.send_header("Content-Length", str(length))
    handler.end_headers()
    handler.wfile.write(text)
    handler.wfile.flush()


def _silent(_handler: BaseHTTPRequestHandler, over: threading.Event) -> None:
    over.wait(20)


def _error_cut_off(handler: BaseHTTPRequestHandler, _over: threading.Event) -> None:
    _begin(handler, 503, 100, b"part")


def _error_stalled(handler: BaseHTTPRequestHandler, over: threading.Event) -> None:
    _begin(handler, 503, 100, b"part")
    over.wait(20)


def _stream_cut_off(handler: BaseHTTPRequestHandler, _over: threading.Event) -> None:
    _begin(handler, 200, 100, b"data: a\n\n")


def _stream_paused(handler: BaseHTTPRequestHandler, over: threading.Event) -> None:
    _begin(handler, 200, 18, b"data: a\n\n")
    over.wait(1.6)
    handler.wfile.write(b"data: b\n\n")


def _slow_answer(handler: BaseHTTPRequestHandler, over: threading.Event) -> None:
    over.wait(1.6)
    _begin(handler, 200, 2, b"{}")


class _Start(StrEnum):
    READY = "ready"
    PORT_IN_USE = "port in use"
    EXITED = "exited"
    TIMED_OUT = "timed out"


def _accepts(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def _port_in_use(log: Path) -> bool:
    text = log.read_text(errors="replace")
    return any(marker in text for marker in _PORT_IN_USE_MARKERS)


def _wait_until_started(proc: subprocess.Popen, port: int, log: Path) -> _Start:
    deadline = time.monotonic() + _START_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if _accepts(port):
            return _Start.READY
        if _port_in_use(log):
            return _Start.PORT_IN_USE
        if proc.poll() is not None:
            return _Start.PORT_IN_USE if _port_in_use(log) else _Start.EXITED
        time.sleep(0.1)
    return _Start.TIMED_OUT


def _stop(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.terminate()
    proc.wait(timeout=5)


@contextmanager
def _launch(command: list[str], env_for: Callable[[], tuple[dict[str, str], int]]):
    """Start ``command`` and yield the port it listens on.

    ``env_for`` picks fresh ports per attempt. A picked port can be taken by another
    process before the child binds it, so a start that fails on a taken port is retried;
    any other failure raises at once with the child's stderr.
    """
    with tempfile.TemporaryDirectory() as logs:
        stderr = ""
        for attempt in range(_START_ATTEMPTS):
            env, port = env_for()
            log = Path(logs) / f"attempt-{attempt}.log"
            with log.open("wb") as sink:
                proc = subprocess.Popen(command, env=env, stdout=subprocess.DEVNULL, stderr=sink)
            try:
                start = _wait_until_started(proc, port, log)
                if start is _Start.READY:
                    yield port
                    return
            finally:
                _stop(proc)
            stderr = log.read_text(errors="replace")
            if start is not _Start.PORT_IN_USE:
                raise RuntimeError(f"{command[-1]} did not start ({start.value}): {stderr}")
        raise RuntimeError(f"{command[-1]} did not start after {_START_ATTEMPTS} taken ports: {stderr}")


def _with_short_delays(runtime: str, folder: Path) -> Path:
    source = _HERMES if runtime == "hermes" else _OPENCLAW
    text = source.read_text(encoding="utf-8")
    for delay, short in _SHORT_DELAYS[runtime].items():
        assert_that(text.count(delay), equal_to(1), delay)
        text = text.replace(delay, short)
    script = folder / source.name
    script.write_text(text, encoding="utf-8")
    return script


@contextmanager
def _proxy(runtime: str, target: str, extra_env: dict[str, str] | None = None, script: Path | None = None):
    if runtime == "hermes":
        command = [sys.executable, str(script or _HERMES)]
    else:
        node = shutil.which("node")
        if node is None:
            pytest.skip("node is required to exercise the OpenClaw proxy")
        command = [node, str(script or _OPENCLAW)]

    def env_for() -> tuple[dict[str, str], int]:
        proxy_port = _free_port()
        env = {
            **os.environ,
            "HEALTHZ_PORT": str(_free_port()),
            "LITELLM_PROXY_TARGET": target,
            "LLM_PROXY_PORT": str(proxy_port),
            **(extra_env or {}),
        }
        return env, proxy_port

    with _launch(command, env_for) as proxy_port:
        yield f"http://127.0.0.1:{proxy_port}"


def _post(base: str, path: str = "/chat/completions", payload: bytes = b"{}") -> tuple[int, dict]:
    request = urllib.request.Request(f"{base}{path}", data=payload, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def _post_stream(base: str, **fields) -> tuple[int, str, list[str]]:
    request = urllib.request.Request(
        f"{base}/chat/completions",
        data=json.dumps({"model": "litellm/m", "stream": True, "messages": [], **fields}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        text = response.read().decode()
        events = [line.removeprefix("data: ") for line in text.splitlines() if line.startswith("data: ")]
        return response.status, response.headers.get("Content-Type", ""), events


def test_a_childs_port_is_this_workers_own_and_never_one_the_os_hands_out(monkeypatch):
    """Under xdist a port the OS gave someone else (bind(0)) once answered in place of
    the proxy; a child's port must come from the worker's own range below them."""
    monkeypatch.setenv("PYTEST_XDIST_WORKER", "gw3")
    start = _PORT_RANGE_START + 3 * _PORTS_PER_WORKER

    ports = [_free_port() for _ in range(_PORTS_PER_WORKER + 5)]

    assert_that(all(start <= port < start + _PORTS_PER_WORKER for port in ports), equal_to(True))
    assert_that(max(ports) < 32_768, equal_to(True))


@pytest.mark.parametrize("runtime", ["hermes", "openclaw"])
@pytest.mark.parametrize("upstream_status", [400, 422, 429])
def test_a_budget_rejection_is_rewritten_for_the_user(runtime, upstream_status):
    """Observed as a 400, documented as a 429, and 422 by default on LiteLLM releases
    after the pinned one; all must be caught, or a proxy upgrade silently starts
    leaking the team id again."""
    with _upstream(upstream_status, BUDGET_BODY) as target, _proxy(runtime, target) as proxy:
        status, body = _post(proxy)
    # Answered as an ordinary completion, never the upstream 429 (which both runtimes
    # retry as a rate limit, indefinitely) nor an error (which native chat replaces
    # with the runtime's own billing text): the native channel posts the notice itself.
    assert_that(status, equal_to(200))
    message = body["choices"][0]["message"]["content"]
    assert_that(message, equal_to(SPEND_LIMIT_MESSAGE))
    assert_that(body["choices"][0]["finish_reason"], equal_to("stop"))
    assert_that(body["model"], equal_to("agentbarn-notice"))
    assert_that(body["id"], starts_with("chatcmpl-agentbarn-notice-"))
    # The upstream text names the Organization's internal team id; it must not reach
    # whoever is talking to the Agent.
    assert_that(message, not_(contains_string("01a0a4cc")))
    assert_that(message, not_(contains_string("Team=")))


@pytest.mark.parametrize("runtime", ["hermes", "openclaw"])
def test_running_out_of_credit_says_to_add_more_and_is_recorded_as_such(runtime, tmp_path):
    marker = tmp_path / "marker.json"
    extra = {"AGENTBARN_SPEND_LIMIT_KIND": "credit", "AGENTBARN_LLM_ERROR_MARKER": str(marker)}
    with _upstream(400, BUDGET_BODY) as target, _proxy(runtime, target, extra) as proxy:
        status, body = _post(proxy)
        recorded = json.loads(marker.read_text())
    # The same ordinary reply as a spent limit, worded for credit.
    assert_that(status, equal_to(200))
    assert_that(body["choices"][0]["message"]["content"], equal_to(CREDIT_MESSAGE))
    assert_that(recorded["code"], equal_to("CREDIT_EXHAUSTED"))


@pytest.mark.parametrize("runtime", ["hermes", "openclaw"])
def test_a_spent_limit_is_recorded_as_such_off_credit(runtime, tmp_path):
    marker = tmp_path / "marker.json"
    with (
        _upstream(400, BUDGET_BODY) as target,
        _proxy(runtime, target, {"AGENTBARN_LLM_ERROR_MARKER": str(marker)}) as proxy,
    ):
        _post(proxy)
        recorded = json.loads(marker.read_text())
    assert_that(recorded["code"], equal_to("SPEND_LIMIT_REACHED"))


@pytest.mark.parametrize("runtime", ["hermes", "openclaw"])
def test_a_later_error_keeps_the_sentence_the_relay_gave_as_a_reply(runtime, tmp_path):
    marker = tmp_path / "marker.json"
    extra = {"AGENTBARN_LLM_ERROR_MARKER": str(marker)}
    with (
        _upstream(400, BUDGET_BODY, (401, {"error": {"message": "upstream text"}})) as target,
        _proxy(runtime, target, extra) as proxy,
    ):
        _post(proxy)
        _post(proxy)
        recorded = json.loads(marker.read_text())
    assert_that(recorded["code"], equal_to("MODEL_KEY_REJECTED"))
    (reply,) = recorded["replies"]
    assert_that((reply["code"], reply["text"]), equal_to(("SPEND_LIMIT_REACHED", SPEND_LIMIT_MESSAGE)))
    assert_that(reply["at"] <= recorded["at"], equal_to(True))


@pytest.mark.parametrize("runtime", ["hermes", "openclaw"])
def test_a_refusal_outside_chat_completions_records_no_reply(runtime, tmp_path):
    marker = tmp_path / "marker.json"
    extra = {"AGENTBARN_LLM_ERROR_MARKER": str(marker)}
    with _upstream(400, BUDGET_BODY) as target, _proxy(runtime, target, extra) as proxy:
        _post(proxy, "/embeddings")
        recorded = json.loads(marker.read_text())
    assert_that(recorded["replies"], equal_to([]))


@pytest.mark.parametrize("runtime", ["hermes", "openclaw"])
@pytest.mark.parametrize(
    ("upstream_status", "code"),
    [
        (401, "MODEL_KEY_REJECTED"),
        (403, "MODEL_ACCESS_DENIED"),
        (408, "MODEL_UNAVAILABLE"),
        (500, "MODEL_UNAVAILABLE"),
        (503, "MODEL_UNAVAILABLE"),
    ],
)
def test_a_failed_model_call_is_recorded_with_its_reason(runtime, upstream_status, code, tmp_path):
    marker = tmp_path / "marker.json"
    with (
        _upstream(upstream_status, {"error": {"message": "upstream text"}}) as target,
        _proxy(runtime, target, {"AGENTBARN_LLM_ERROR_MARKER": str(marker)}) as proxy,
    ):
        status, _ = _post(proxy)
        recorded = json.loads(marker.read_text())
    assert_that(status, equal_to(upstream_status))
    assert_that(recorded["code"], equal_to(code))


@pytest.mark.parametrize("runtime", ["hermes", "openclaw"])
def test_an_unreachable_model_service_is_recorded_as_unavailable(runtime, tmp_path):
    marker = tmp_path / "marker.json"
    target = f"http://127.0.0.1:{_free_port()}"
    with _proxy(runtime, target, {"AGENTBARN_LLM_ERROR_MARKER": str(marker)}) as proxy:
        status, _ = _post(proxy)
        recorded = json.loads(marker.read_text())
    assert_that(status, equal_to(502))
    assert_that(recorded["code"], equal_to("MODEL_UNAVAILABLE"))


@pytest.mark.parametrize("runtime", ["hermes", "openclaw"])
@pytest.mark.parametrize(
    ("upstream_status", "path"), [(200, "/chat/completions"), (401, "/models"), (503, "/embeddings")]
)
def test_only_failed_chat_completions_are_recorded(runtime, upstream_status, path, tmp_path):
    marker = tmp_path / "marker.json"
    with (
        _upstream(upstream_status, {"error": {"message": "upstream text"}}) as target,
        _proxy(runtime, target, {"AGENTBARN_LLM_ERROR_MARKER": str(marker)}) as proxy,
    ):
        _post(proxy, path)
    assert_that(marker.exists(), equal_to(False))


@pytest.mark.parametrize("runtime", ["hermes", "openclaw"])
def test_an_agents_own_limit_running_out_is_rewritten_too(runtime):
    """The key-level rejection names the key's hash; it must not reach the user either."""
    with _upstream(429, KEY_BUDGET_BODY) as target, _proxy(runtime, target) as proxy:
        status, body = _post(proxy)
    assert_that(status, equal_to(200))
    assert_that(body["choices"][0]["message"]["content"], equal_to(SPEND_LIMIT_MESSAGE))


@pytest.mark.parametrize("runtime", ["hermes", "openclaw"])
def test_a_streamed_completion_gets_the_notice_as_a_stream(runtime):
    """Native runtimes stream their completions; the notice must arrive in that format."""
    with _upstream(429, BUDGET_BODY) as target, _proxy(runtime, target) as proxy:
        status, content_type, events = _post_stream(proxy)
    assert_that(status, equal_to(200))
    assert_that(content_type, starts_with("text/event-stream"))
    assert_that(events[-1], equal_to("[DONE]"))
    chunks = [json.loads(event) for event in events[:-1]]
    text = "".join(chunk["choices"][0]["delta"].get("content") or "" for chunk in chunks)
    assert_that(text, equal_to(SPEND_LIMIT_MESSAGE))
    assert_that(chunks[-1]["choices"][0]["finish_reason"], equal_to("stop"))
    assert_that(chunks[0]["model"], equal_to("agentbarn-notice"))
    assert_that(chunks[0]["id"], starts_with("chatcmpl-agentbarn-notice-"))


@pytest.mark.parametrize("runtime", ["hermes", "openclaw"])
def test_a_spent_limit_outside_chat_completions_stays_a_terminal_402(runtime):
    """Only a chat completion can carry the notice as a reply; anything else keeps the
    terminal 402 so the runtime does not retry it as a rate limit."""
    with _upstream(429, BUDGET_BODY) as target, _proxy(runtime, target) as proxy:
        status, body = _post(proxy, path="/embeddings")
    assert_that(status, equal_to(402))
    assert_that(body["error"]["message"], equal_to(SPEND_LIMIT_MESSAGE))


@pytest.mark.parametrize("runtime", ["hermes", "openclaw"])
def test_a_provider_out_of_credit_is_answered_without_naming_a_provider(runtime):
    with _upstream(402, PROVIDER_OUT_OF_CREDIT_BODY) as target, _proxy(runtime, target) as proxy:
        status, body = _post(proxy)
    assert_that(status, equal_to(402))
    assert_that(body["error"]["message"], equal_to(PROVIDER_OUT_OF_CREDIT_MESSAGE))


@pytest.mark.parametrize("runtime", ["hermes", "openclaw"])
def test_an_ordinary_rate_limit_is_still_a_429(runtime):
    """Only a spent limit becomes terminal; a real rate limit must stay retryable."""
    rate_limited = {"error": {"message": "Rate limit reached", "type": "rate_limit_error"}}
    with _upstream(429, rate_limited) as target, _proxy(runtime, target) as proxy:
        status, body = _post(proxy)
    assert_that(status, equal_to(429))
    assert_that(body["error"]["message"], equal_to("Rate limit reached"))


@pytest.mark.parametrize("runtime", ["hermes", "openclaw"])
def test_other_400s_keep_their_own_error(runtime):
    """400 also covers malformed requests and unknown models, which the runtime and
    the user both need to see as themselves."""
    with _upstream(400, UNKNOWN_MODEL_BODY) as target, _proxy(runtime, target) as proxy:
        status, body = _post(proxy)
    assert_that(status, equal_to(400))
    assert_that(body["error"]["message"], equal_to("model 'nope' not found"))


@pytest.mark.parametrize("runtime", ["hermes", "openclaw"])
def test_a_successful_call_passes_through_untouched(runtime):
    with _upstream(200, {"choices": [{"message": {"content": "hi"}}]}) as target, _proxy(runtime, target) as proxy:
        status, body = _post(proxy)
    assert_that(status, equal_to(200))
    assert_that(body["choices"][0]["message"]["content"], equal_to("hi"))


_REFUSALS = [
    (401, "MODEL_KEY_REJECTED", 1),
    (402, "MODEL_CREDIT_EXHAUSTED", 1),
    (403, "MODEL_ACCESS_DENIED", 1),
    (404, "MODEL_NOT_FOUND", 1),
    (408, "MODEL_UNAVAILABLE", 3),
    (500, "MODEL_UNAVAILABLE", 3),
    (503, "MODEL_UNAVAILABLE", 3),
    (429, "MODEL_BUSY", 4),
]


def _notice(code: str) -> str:
    summary = normalize_communication_error(error_code=code).summary
    assert summary is not None
    return summary


@pytest.mark.parametrize("runtime", ["hermes", "openclaw"])
@pytest.mark.parametrize(("upstream_status", "code", "model_calls"), _REFUSALS)
def test_a_failed_model_call_is_answered_in_plain_words(runtime, upstream_status, code, model_calls, tmp_path):
    marker = tmp_path / "marker.json"
    extra = {"AGENTBARN_LLM_ERROR_MARKER": str(marker)}
    calls: list[bytes] = []
    payload = json.dumps(WITH_TOOLS).encode()
    with (
        _upstream(upstream_status, UPSTREAM_BODY, calls=calls) as target,
        _proxy(runtime, target, extra, _with_short_delays(runtime, tmp_path)) as proxy,
    ):
        status, body = _post(proxy, payload=payload)
        recorded = json.loads(marker.read_text())
    assert_that((status, body["model"]), equal_to((200, "agentbarn-notice")))
    assert_that(body["choices"][0]["message"]["content"], equal_to(_notice(code)))
    assert_that(calls, equal_to([payload] * model_calls))
    assert_that(recorded["code"], equal_to(code))
    assert_that([reply["code"] for reply in recorded["replies"]], equal_to([code]))


@pytest.mark.parametrize("runtime", ["hermes", "openclaw"])
def test_an_unreachable_model_service_is_answered_in_plain_words(runtime, tmp_path):
    target = f"http://127.0.0.1:{_free_port()}"
    with _proxy(runtime, target, script=_with_short_delays(runtime, tmp_path)) as proxy:
        status, _, events = _post_stream(proxy, tools=WITH_TOOLS["tools"])
    text = "".join(json.loads(event)["choices"][0]["delta"].get("content") or "" for event in events[:-1])
    assert_that((status, text), equal_to((200, _notice("MODEL_UNAVAILABLE"))))


@pytest.mark.parametrize("runtime", ["hermes", "openclaw"])
@pytest.mark.parametrize(("fault", "model_calls"), [(_silent, 2), (_error_cut_off, 3), (_error_stalled, 2)])
def test_a_model_service_that_stops_talking_is_answered_in_plain_words(runtime, fault, model_calls, tmp_path):
    calls: list[bytes] = []
    payload = json.dumps(WITH_TOOLS).encode()
    with (
        _faulty_upstream(fault, calls) as target,
        _proxy(runtime, target, script=_with_short_delays(runtime, tmp_path)) as proxy,
    ):
        status, body = _post(proxy, payload=payload)
    assert_that((status, body["model"]), equal_to((200, "agentbarn-notice")))
    assert_that(body["choices"][0]["message"]["content"], equal_to(_notice("MODEL_UNAVAILABLE")))
    assert_that(calls, equal_to([payload] * model_calls))


@pytest.mark.parametrize("runtime", ["hermes", "openclaw"])
def test_the_runtime_is_told_when_a_streamed_answer_is_cut_off(runtime, tmp_path):
    calls: list[bytes] = []
    with (
        _faulty_upstream(_stream_cut_off, calls) as target,
        _proxy(runtime, target, script=_with_short_delays(runtime, tmp_path)) as proxy,
        pytest.raises((http.client.IncompleteRead, ConnectionError)),
    ):
        _post_stream(proxy, tools=WITH_TOOLS["tools"])
    assert_that(len(calls), equal_to(1))


def test_openclaws_streamed_answer_may_pause(tmp_path):
    calls: list[bytes] = []
    with (
        _faulty_upstream(_stream_paused, calls) as target,
        _proxy("openclaw", target, script=_with_short_delays("openclaw", tmp_path)) as proxy,
    ):
        status, _, events = _post_stream(proxy, tools=WITH_TOOLS["tools"])
    assert_that((status, events, len(calls)), equal_to((200, ["a", "b"], 1)))


def test_a_slow_helper_call_is_left_to_openclaw(tmp_path):
    calls: list[bytes] = []
    with (
        _faulty_upstream(_slow_answer, calls) as target,
        _proxy("openclaw", target, script=_with_short_delays("openclaw", tmp_path)) as proxy,
    ):
        status, body = _post(proxy, payload=json.dumps({**WITH_TOOLS, "tools": []}).encode())
    assert_that((status, body, len(calls)), equal_to((200, {}, 1)))


@pytest.mark.parametrize("runtime", ["hermes", "openclaw"])
@pytest.mark.parametrize("failure", [(503, UPSTREAM_BODY), (429, UPSTREAM_BODY)])
def test_a_model_call_that_works_on_a_retry_gives_the_models_reply(runtime, failure, tmp_path):
    marker = tmp_path / "marker.json"
    extra = {"AGENTBARN_LLM_ERROR_MARKER": str(marker)}
    answer = (200, {"choices": [{"message": {"content": "hi"}}]})
    with (
        _upstream(*failure, failure, answer) as target,
        _proxy(runtime, target, extra, _with_short_delays(runtime, tmp_path)) as proxy,
    ):
        status, body = _post(proxy, payload=json.dumps(WITH_TOOLS).encode())
        replies = json.loads(marker.read_text())["replies"] if marker.exists() else []
    assert_that((status, body, replies), equal_to((*answer, [])))


@pytest.mark.parametrize("runtime", ["hermes", "openclaw"])
def test_a_limit_spent_during_a_retry_gives_the_spend_limit_notice(runtime, tmp_path):
    with (
        _upstream(503, UPSTREAM_BODY, (429, BUDGET_BODY)) as target,
        _proxy(runtime, target, script=_with_short_delays(runtime, tmp_path)) as proxy,
    ):
        _, body = _post(proxy, payload=json.dumps(WITH_TOOLS).encode())
    assert_that(body["choices"][0]["message"]["content"], equal_to(SPEND_LIMIT_MESSAGE))


_HERMES_SCHEDULED = "[IMPORTANT: You are running as a scheduled cron job. DELIVERY: automatic]\n\nMake the report"


@pytest.mark.parametrize(
    ("runtime", "changes"),
    [
        ("hermes", {"tools": []}),
        ("openclaw", {"tools": []}),
        ("hermes", {"messages": [{"role": "user", "content": _HERMES_SCHEDULED}]}),
        ("hermes", {"messages": [{"role": "user", "content": [{"type": "text", "text": _HERMES_SCHEDULED}]}]}),
        ("openclaw", {"messages": [{"role": "user", "content": "[cron:1f-2 daily] Make the report"}]}),
        (
            "openclaw",
            {"messages": [{"role": "user", "content": [{"type": "text", "text": "Now\n[cron:1f-2 daily] Go"}]}]},
        ),
    ],
)
@pytest.mark.parametrize("upstream_status", [404, 429, 503])
def test_helper_calls_and_scheduled_runs_keep_their_error(runtime, changes, upstream_status):
    calls: list[bytes] = []
    with _upstream(upstream_status, UPSTREAM_BODY, calls=calls) as target, _proxy(runtime, target) as proxy:
        status, body = _post(proxy, payload=json.dumps({**WITH_TOOLS, **changes}).encode())
    assert_that((status, body, len(calls)), equal_to((upstream_status, UPSTREAM_BODY, 1)))


@pytest.mark.parametrize("runtime", ["hermes", "openclaw"])
@pytest.mark.parametrize("upstream_status", [400, 422])
def test_a_request_the_runtime_can_repair_keeps_its_error(runtime, upstream_status):
    with _upstream(upstream_status, UNKNOWN_MODEL_BODY) as target, _proxy(runtime, target) as proxy:
        answer = _post(proxy, payload=json.dumps(WITH_TOOLS).encode())
    assert_that(answer, equal_to((upstream_status, UNKNOWN_MODEL_BODY)))


@pytest.mark.parametrize("runtime", ["hermes", "openclaw"])
def test_no_retry_once_the_runtime_hung_up(runtime, tmp_path):
    script = _with_short_delays(runtime, tmp_path)
    script.write_text(script.read_text(encoding="utf-8").replace("0.1, 0.1", "1, 1").replace("100, 100", "1000, 1000"))
    calls: list[bytes] = []
    payload = json.dumps(WITH_TOOLS).encode()
    with _upstream(503, UPSTREAM_BODY, calls=calls) as target, _proxy(runtime, target, script=script) as proxy:
        port = int(proxy.rsplit(":", 1)[1])
        with socket.create_connection(("127.0.0.1", port), timeout=5) as client:
            head = f"POST /chat/completions HTTP/1.1\r\nHost: x\r\nContent-Length: {len(payload)}\r\n\r\n"
            client.sendall(head.encode() + payload)
            deadline = time.monotonic() + 5
            while not calls and time.monotonic() < deadline:
                time.sleep(0.02)
            time.sleep(0.2)
        time.sleep(1.5)
    assert_that(len(calls), equal_to(1))


def _stand_in_env(starts: Path):
    def env_for() -> tuple[dict[str, str], int]:
        port = _free_port()
        return {**os.environ, "PORT": str(port), "STARTS_FILE": str(starts)}, port

    return env_for


def test_launch_retries_with_fresh_ports_when_the_port_is_taken(tmp_path):
    starts = tmp_path / "starts"

    with _launch([sys.executable, "-c", _PORT_TAKEN_THEN_LISTEN], _stand_in_env(starts)) as port:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            pass

    assert_that(starts.read_text(), equal_to("xx"))


def test_launch_reports_a_crash_with_its_stderr_without_retrying(tmp_path):
    starts = tmp_path / "starts"
    started = time.monotonic()

    with pytest.raises(RuntimeError, match="boom"):
        with _launch([sys.executable, "-c", _CRASH], _stand_in_env(starts)):
            pass

    assert_that(time.monotonic() - started < _START_TIMEOUT_SECONDS, equal_to(True))
    assert_that(starts.read_text(), equal_to("x"))
