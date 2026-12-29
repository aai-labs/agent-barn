import ast
import contextlib
import hashlib
import http.client
import importlib.util
import json
import runpy
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml

_NOTICE = "A model spend limit has been reached, so this agent cannot reply right now."
_SCRIPT = Path(__file__).parents[2] / "domains" / "agents" / "scripts" / "agent-trigger-server.py"


@pytest.fixture
def trigger_server(tmp_path):
    spec = importlib.util.spec_from_file_location("agent_trigger_server_under_test", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.__dict__["RECEIPT_PATH"] = tmp_path / "receipts.sqlite3"
    return module


def test_listener_source_parses_for_the_oldest_runtime_image() -> None:
    ast.parse(_SCRIPT.read_text(), filename=str(_SCRIPT), feature_version=(3, 12))


@pytest.mark.parametrize(
    "reply",
    [
        '{"summary":"CRM unavailable", "criteria_met":false}\nNote: config uses {braces}.',
        'Config uses {braces}.\n```json\n{"summary":"CRM unavailable", "criteria_met":false}\n```',
        '{"summary":"CRM {unavailable}", "criteria_met":false} trailing {text}',
    ],
)
def test_explicit_failure_survives_surrounding_braces(trigger_server, reply) -> None:
    met, summary = trigger_server._parse_step_reply(reply)
    assert met is False
    assert summary.startswith("CRM")


def test_extra_quote_before_criteria_key_preserves_failure(trigger_server) -> None:
    met, summary = trigger_server._parse_step_reply(r'{"summary":"## Problem\n\nNo file", " "criteria_met": false}')
    assert met is False
    assert summary == "## Problem\n\nNo file"


def test_raw_line_breaks_inside_the_summary_still_count(trigger_server) -> None:
    reply = 'Listed them.\n{"summary": "## Oldest repo\n\n| Repo | Created |\n|---|---|\n| web | 2025 |", "criteria_met": true}'
    met, summary = trigger_server._parse_step_reply(reply)
    assert met is True
    assert summary == "## Oldest repo\n\n| Repo | Created |\n|---|---|\n| web | 2025 |"


@pytest.mark.parametrize(
    "reply",
    [
        '{"summary": "Completed", "criteria_met": false',
        '{"summary": "Completed", "criteria_met": "false"}',
        '{"summary": "Completed"}',
        '{"summary": "", "criteria_met": true}',
    ],
)
def test_invalid_result_envelopes_need_attention(trigger_server, reply) -> None:
    with pytest.raises(trigger_server.InvalidWorkflowResult, match="workflow result"):
        trigger_server._parse_step_reply(reply)


def test_hermes_stop_uses_the_original_session_header(monkeypatch, trigger_server) -> None:
    requests = []

    class Response:
        def close(self):
            pass

    monkeypatch.setattr(
        trigger_server.urllib.request, "urlopen", lambda request, **kw: requests.append(request) or Response()
    )
    trigger_server.RUNTIME_KIND = "hermes"
    trigger_server.RUNTIME_API_URL = "http://runtime"
    trigger_server._STEPS["a"] = {"run_id": "run-1", "session_id": "workflow-a", "stopped": False}
    trigger_server.stop_workflow_step("a")
    assert requests[0].full_url.endswith("/v1/runs/run-1/stop")
    assert requests[0].get_header("X-hermes-session-key") == "workflow-a"


def test_cancellation_while_hermes_start_is_in_flight_stops_the_accepted_run(monkeypatch, trigger_server) -> None:
    trigger_server.RUNTIME_API_URL = "http://runtime"
    trigger_server.RUNTIME_KIND = "hermes"
    trigger_server._STEPS["a"] = {"run_id": None, "stopped": False}
    stopped = []

    class Response:
        def __enter__(self):
            trigger_server.stop_workflow_step("a")
            return self

        def __exit__(self, *args):
            pass

        def read(self):
            return b'{"run_id":"run-1"}'

    monkeypatch.setattr(trigger_server.urllib.request, "urlopen", lambda *args, **kw: Response())
    monkeypatch.setattr(trigger_server, "_stop_hermes", lambda *args: stopped.append(args))
    with pytest.raises(RuntimeError, match="cancelled"):
        trigger_server._hermes_step("a", "workflow-a", "Do the step")
    assert stopped == [("run-1", "workflow-a")]


def _payload() -> dict:
    return {
        "invocation_id": "018f0f6d-2d51-7d82-a8ef-1b646c15bd8e",
        "dispatch_generation": 1,
        "prompt": "Prepare the release notes",
        "delivery_platform": "slack",
    }


def test_dispatch_is_idempotent_after_the_native_scheduler_accepts(monkeypatch, tmp_path, trigger_server) -> None:
    trigger_server.RECEIPT_PATH = tmp_path / "receipts.sqlite3"
    trigger_server.RUNTIME_KIND = "hermes"
    calls = []

    def accept(name, prompt, platform):
        calls.append((name, prompt, platform))
        return "hermes-job-1"

    monkeypatch.setattr(trigger_server, "_hermes_find", lambda name: None)
    monkeypatch.setattr(trigger_server, "_hermes_create", accept)
    first = trigger_server.dispatch(f"{_payload()['invocation_id']}:1", _payload())
    duplicate = trigger_server.dispatch(f"{_payload()['invocation_id']}:1", _payload())

    assert first == duplicate == "hermes-job-1"
    assert len(calls) == 1


def _interrupted_create(monkeypatch, tmp_path, trigger_server) -> str:
    """The first create reaches the runtime but its response is lost."""
    trigger_server.RECEIPT_PATH = tmp_path / "receipts.sqlite3"
    trigger_server.RUNTIME_KIND = "hermes"
    key = f"{_payload()['invocation_id']}:1"

    def lost(name, prompt, platform):
        raise trigger_server.DispatchError("timed out")

    monkeypatch.setattr(trigger_server, "_hermes_find", lambda name: None)
    monkeypatch.setattr(trigger_server, "_hermes_create", lost)
    with pytest.raises(trigger_server.DispatchError):
        trigger_server.dispatch(key, _payload())
    return key


def test_a_retry_adopts_the_job_an_interrupted_create_made(monkeypatch, tmp_path, trigger_server) -> None:
    key = _interrupted_create(monkeypatch, tmp_path, trigger_server)
    monkeypatch.setattr(trigger_server, "_hermes_find", lambda name: "hermes-job-1")

    assert trigger_server.dispatch(key, _payload()) == "hermes-job-1"
    assert trigger_server.dispatch(key, _payload()) == "hermes-job-1"


def test_a_retry_never_recreates_a_job_that_may_already_have_run(monkeypatch, tmp_path, trigger_server) -> None:
    key = _interrupted_create(monkeypatch, tmp_path, trigger_server)
    created = []
    monkeypatch.setattr(trigger_server, "_hermes_create", lambda *args: created.append(args) or "second")

    with pytest.raises(trigger_server.ConflictError, match="outcome is unknown"):
        trigger_server.dispatch(key, _payload())
    assert created == []


def test_a_create_the_runtime_refused_outright_can_be_retried_with_the_same_key(
    monkeypatch, tmp_path, trigger_server
) -> None:
    trigger_server.RECEIPT_PATH = tmp_path / "receipts.sqlite3"
    trigger_server.RUNTIME_KIND = "hermes"
    key = f"{_payload()['invocation_id']}:1"

    def refused(name, prompt, platform):
        raise trigger_server.NotSubmittedError("connection refused")

    monkeypatch.setattr(trigger_server, "_hermes_find", lambda name: None)
    monkeypatch.setattr(trigger_server, "_hermes_create", refused)
    with pytest.raises(trigger_server.DispatchError):
        trigger_server.dispatch(key, _payload())

    monkeypatch.setattr(trigger_server, "_hermes_create", lambda *args: "hermes-job-1")
    assert trigger_server.dispatch(key, _payload()) == "hermes-job-1"


def test_a_refused_runtime_connection_proves_nothing_was_submitted(monkeypatch, trigger_server) -> None:
    import urllib.error

    def refuse(*args, **kwargs):
        raise urllib.error.URLError(ConnectionRefusedError())

    trigger_server.RUNTIME_API_URL = "http://runtime"
    monkeypatch.setattr(trigger_server.urllib.request, "urlopen", refuse)

    with pytest.raises(trigger_server.NotSubmittedError):
        trigger_server._request_json("POST", "/api/jobs", {})


def test_hermes_creates_a_scheduler_fired_one_shot_job_with_native_delivery(monkeypatch, trigger_server) -> None:
    calls = []

    def request(method, path, body=None):
        calls.append((method, path, body))
        return {"job": {"id": "abcdef123456"}}

    monkeypatch.setattr(trigger_server, "_request_json", request)
    job_id = trigger_server._hermes_create("agentbarn-hook-1", "Do it", "teams")

    assert job_id == "abcdef123456"
    assert calls[0][2]["deliver"] == "teams"
    assert calls[0][2]["repeat"] == 1
    # No forced run: the scheduler fires the near-future one-shot exactly once.
    assert len(calls) == 1


def test_an_existing_native_job_is_returned_without_being_triggered_again(monkeypatch, trigger_server) -> None:
    calls = []

    def request(method, path, body=None):
        calls.append((method, path))
        return {"jobs": [{"id": "abcdef123456", "name": "agentbarn-hook-1"}]}

    monkeypatch.setattr(trigger_server, "_request_json", request)

    assert trigger_server._hermes_find("agentbarn-hook-1") == "abcdef123456"
    assert calls == [("GET", "/api/jobs?include_disabled=true")]


def test_a_runtime_client_error_is_not_retryable(monkeypatch, trigger_server) -> None:
    import urllib.error
    from email.message import Message

    def reject(*args, **kwargs):
        raise urllib.error.HTTPError("http://runtime/api/jobs", 400, "Prompt too long", Message(), None)

    trigger_server.RUNTIME_API_URL = "http://runtime"
    monkeypatch.setattr(trigger_server.urllib.request, "urlopen", reject)

    with pytest.raises(ValueError, match="HTTP 400"):
        trigger_server._request_json("POST", "/api/jobs", {})


def test_openclaw_maps_teams_to_its_native_channel_and_schedules_the_job(monkeypatch, trigger_server) -> None:
    calls = []

    def invoke(arguments):
        calls.append(arguments)
        return {"id": "openclaw-job-1"}

    monkeypatch.setattr(trigger_server, "_openclaw_json", invoke)
    job_id = trigger_server._openclaw_create("agentbarn-hook-1", "Do it", "teams")

    assert job_id == "openclaw-job-1"
    assert calls[0][calls[0].index("--channel") + 1] == "msteams"
    assert "--to" not in calls[0]
    assert len(calls) == 1


def test_hermes_keeps_a_no_post_job_local(monkeypatch, trigger_server) -> None:
    calls = []
    monkeypatch.setattr(
        trigger_server, "_request_json", lambda method, path, body=None: calls.append(body) or {"job": {"id": "j1"}}
    )

    trigger_server._hermes_create("agentbarn-hook-1", "Reply on PROJ-1", None)

    assert calls[0]["deliver"] == "local"
    assert calls[0]["repeat"] == 1


def test_openclaw_creates_a_no_post_job_with_delivery_switched_off(monkeypatch, trigger_server) -> None:
    calls = []
    monkeypatch.setattr(trigger_server, "_openclaw_json", lambda arguments: calls.append(arguments) or {"id": "j1"})

    trigger_server._openclaw_create("agentbarn-hook-1", "Reply on PROJ-1", None)

    assert "--no-deliver" in calls[0]
    assert "--announce" not in calls[0]
    assert "--channel" not in calls[0]
    assert calls[0][calls[0].index("--session") + 1] == "isolated"


def test_a_no_post_dispatch_is_idempotent(monkeypatch, tmp_path, trigger_server) -> None:
    trigger_server.RUNTIME_KIND = "hermes"
    calls = []
    monkeypatch.setattr(trigger_server, "_hermes_find", lambda name: None)
    monkeypatch.setattr(
        trigger_server, "_hermes_create", lambda name, prompt, platform: calls.append(platform) or "hermes-job-1"
    )
    payload = {**_payload(), "delivery_platform": None}
    key = f"{payload['invocation_id']}:1"

    assert trigger_server.dispatch(key, payload) == trigger_server.dispatch(key, payload) == "hermes-job-1"
    assert calls == [None]
    with pytest.raises(trigger_server.ConflictError):
        trigger_server.dispatch(key, _payload())


def _post_trigger(trigger_server, body: dict) -> tuple[int, dict]:
    import json
    import threading
    import urllib.error
    import urllib.request

    trigger_server.TRIGGER_KEY = "listener-key"
    server = trigger_server.ThreadingHTTPServer(("127.0.0.1", 0), trigger_server.TriggerHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_port}/agent-triggers/v1/invocations",
            data=json.dumps(body).encode(),
            method="POST",
            headers={
                "Authorization": "Bearer listener-key",
                "Content-Type": "application/json",
                "Idempotency-Key": f"{body['invocation_id']}:{body['dispatch_generation']}",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_the_listener_accepts_a_null_platform_and_refuses_a_missing_or_unknown_one(monkeypatch, trigger_server) -> None:
    monkeypatch.setattr(trigger_server, "dispatch", lambda key, payload: f"job-for-{payload['delivery_platform']}")
    without = {key: value for key, value in _payload().items() if key != "delivery_platform"}

    assert _post_trigger(trigger_server, {**_payload(), "delivery_platform": None}) == (
        202,
        {"native_job_id": "job-for-None"},
    )
    assert _post_trigger(trigger_server, without)[0] == 400
    assert _post_trigger(trigger_server, {**_payload(), "delivery_platform": "email"})[0] == 400


# Workflow steps --------------------------------------------------------------


def _step_reports(monkeypatch, trigger_server, reply=None, error=None, runtime="hermes"):
    trigger_server.RUNTIME_KIND = runtime
    reports = []

    def post(url, token, body, *, method="POST"):
        if url.endswith("/handoff"):
            return {"session_id": "workflow-a", "prompt": "Do the step"}
        reports.append((url.rsplit("/", 1)[1], body))
        return None

    def run(*args, **kwargs):
        if error:
            raise error
        return next(reply) if isinstance(reply, Iterator) else reply

    monkeypatch.setattr(trigger_server, "_post_json", post)
    monkeypatch.setattr(trigger_server, "_hermes_step", run)
    monkeypatch.setattr(trigger_server, "_openclaw_step", run)
    trigger_server._STEPS["a"] = {"run_id": None, "stopped": False}
    trigger_server._run_workflow_step("a", "token", "http://api/attempts/a")
    return reports


@pytest.mark.parametrize("runtime", ["hermes", "openclaw"])
def test_a_completed_step_reports_the_agents_summary(monkeypatch, trigger_server, runtime) -> None:
    reply = 'Done.\n```json\n{"summary": "Found 3 leads", "criteria_met": true}\n```'
    reports = _step_reports(monkeypatch, trigger_server, reply=reply, runtime=runtime)
    assert reports == [("result", {"summary": "Found 3 leads", "criteria_met": True})]
    assert "a" not in trigger_server._STEPS


@pytest.mark.parametrize("runtime", ["hermes", "openclaw"])
@pytest.mark.parametrize(
    ("reply", "refused_ago", "refused"),
    [
        (_NOTICE, 0, True),
        (f"Looking at the leads.\n\n{_NOTICE}", 0, True),
        ("Found 3 leads.", 0, False),
        (_NOTICE, 3600, False),
    ],
)
def test_a_step_that_ends_with_the_relays_sentence_fails_with_it_as_the_reason(
    monkeypatch, trigger_server, tmp_path, runtime, reply, refused_ago, refused
) -> None:
    marker = tmp_path / "marker.json"
    given = {"code": "SPEND_LIMIT_REACHED", "text": _NOTICE, "at": time.time() + 1 - refused_ago}
    marker.write_text(json.dumps({**given, "replies": [given]}))
    monkeypatch.setattr(trigger_server, "_LLM_ERROR_MARKER", str(marker))

    reports = _step_reports(monkeypatch, trigger_server, reply=reply, runtime=runtime)

    if refused:
        assert reports == [("failure", {"reason": _NOTICE, "needs_attention": False})]
    else:
        assert reports == [("result", {"summary": reply, "criteria_met": True})]


@pytest.mark.parametrize("env", [{"GATEWAY_MULTIPLEX_PROFILES": "1"}, {"RUNTIME_SESSION_PREFIX": "agent:main:"}])
def test_a_bots_trigger_server_reads_the_record_of_its_own_key(monkeypatch, env) -> None:
    keys = {"OPENAI_API_KEY": "sk-bot", "LITELLM_API_KEY": "sk-bot"}
    for name, value in {**keys, **env, "AGENTBARN_LLM_ERROR_MARKER": "/tmp/marker.json"}.items():
        monkeypatch.setenv(name, value)

    module = runpy.run_path(str(_SCRIPT))

    assert module["_LLM_ERROR_MARKER"] == f"/tmp/marker.json.{hashlib.sha256(b'sk-bot').hexdigest()[:16]}"


def test_plain_prose_still_counts_as_the_step_summary(monkeypatch, trigger_server) -> None:
    reports = _step_reports(monkeypatch, trigger_server, reply="Found 3 leads in HubSpot.")
    assert reports == [("result", {"summary": "Found 3 leads in HubSpot.", "criteria_met": True})]


@pytest.mark.parametrize("runtime", ["hermes", "openclaw"])
def test_malformed_result_is_corrected_without_repeating_work(monkeypatch, trigger_server, runtime) -> None:
    trigger_server.RUNTIME_KIND = runtime
    reports = []
    prompts = []
    replies = iter(['{"summary": "Done", "criteria_met": false', '{"summary": "Not done", "criteria_met": false}'])

    def post(url, token, body, *, method="POST"):
        if url.endswith("/handoff"):
            return {"session_id": "workflow-a", "prompt": "Do the step"}
        reports.append((url.rsplit("/", 1)[1], body))

    def run(*args, **kwargs):
        prompts.append(args[-1])
        return next(replies)

    monkeypatch.setattr(trigger_server, "_post_json", post)
    monkeypatch.setattr(trigger_server, "_hermes_step", run)
    monkeypatch.setattr(trigger_server, "_openclaw_step", run)
    trigger_server._STEPS["a"] = {"run_id": None, "stopped": False}
    trigger_server._run_workflow_step("a", "token", "http://api/attempts/a")
    assert len(prompts) == 2 and "Do not use tools or repeat any work" in prompts[1]
    assert reports == [("failure", {"reason": "Not done", "retryable": False})]


@pytest.mark.parametrize("runtime", ["hermes", "openclaw"])
def test_a_correction_the_model_refuses_fails_with_that_reason(monkeypatch, trigger_server, tmp_path, runtime) -> None:
    marker = tmp_path / "marker.json"
    given = {"code": "SPEND_LIMIT_REACHED", "text": _NOTICE, "at": time.time() + 1}
    marker.write_text(json.dumps({**given, "replies": [given]}))
    monkeypatch.setattr(trigger_server, "_LLM_ERROR_MARKER", str(marker))
    replies = iter(['{"summary": "Done", "criteria_met": false', _NOTICE])

    reports = _step_reports(monkeypatch, trigger_server, reply=replies, runtime=runtime)

    assert reports == [("failure", {"reason": _NOTICE, "needs_attention": False})]


def test_uncorrectable_result_fails_without_another_attempt(monkeypatch, trigger_server) -> None:
    reports = _step_reports(monkeypatch, trigger_server, reply='{"summary": "Done", "criteria_met": false')
    assert reports == [("failure", {"reason": "The Agent returned a malformed workflow result", "retryable": False})]


def test_unmet_criteria_are_reported_as_a_failure(monkeypatch, trigger_server) -> None:
    reply = '{"summary": "HubSpot is not connected", "criteria_met": false}'
    reports = _step_reports(monkeypatch, trigger_server, reply=reply)
    assert reports == [("failure", {"reason": "HubSpot is not connected", "retryable": False})]


def test_an_approval_request_is_reported_as_needing_attention(monkeypatch, trigger_server) -> None:
    error = trigger_server.NeedsAttention("The Agent needs approval to run ls.")
    reports = _step_reports(monkeypatch, trigger_server, error=error)
    assert reports == [("failure", {"reason": "The Agent needs approval to run ls.", "needs_attention": True})]


def test_a_stopped_step_reports_nothing(monkeypatch, trigger_server) -> None:
    trigger_server.RUNTIME_KIND = "hermes"
    reports = []
    monkeypatch.setattr(
        trigger_server,
        "_post_json",
        lambda url, token, body, method="POST": (
            {"session_id": "s", "prompt": "p"} if url.endswith("/handoff") else reports.append(body)
        ),
    )

    def stopped(*args, **kwargs):
        trigger_server._STEPS["a"]["stopped"] = True
        raise RuntimeError("Agent session cancelled")

    monkeypatch.setattr(trigger_server, "_hermes_step", stopped)
    trigger_server._STEPS["a"] = {"run_id": None, "stopped": False}
    trigger_server._run_workflow_step("a", "token", "http://api/attempts/a")
    assert reports == []


def test_a_step_is_started_once_per_attempt(monkeypatch, trigger_server) -> None:
    started = []
    monkeypatch.setattr(trigger_server, "_run_workflow_step", lambda *args: started.append(args))
    payload = {
        "attempt_id": "018f0f6d-2d51-7d82-a8ef-1b646c15bd8e",
        "token": "token",
        "callback_url": "http://api/attempts/x",
    }
    assert trigger_server.start_workflow_step(payload) is True
    assert trigger_server.start_workflow_step(payload) is False
    with pytest.raises(ValueError):
        trigger_server.start_workflow_step(
            {**payload, "attempt_id": "018f0f6d-2d51-7d82-a8ef-1b646c15bd8f", "token": ""}
        )


def test_hermes_step_runs_a_new_session_and_reads_the_final_reply(trigger_server) -> None:
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    seen = {}

    class FakeHermes(BaseHTTPRequestHandler):
        def do_POST(self):
            seen["start"] = (self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            seen["session_header"] = self.headers["X-Hermes-Session-Key"]
            body = json.dumps({"run_id": "run-1"}).encode()
            self.send_response(202)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            seen["events"] = self.path
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for event in ({"event": "tool.started"}, {"event": "run.completed", "text": "All done"}):
                self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())

        def log_message(self, format, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeHermes)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        trigger_server.RUNTIME_API_URL = f"http://127.0.0.1:{server.server_port}"
        trigger_server._STEPS["a"] = {"run_id": None, "stopped": False}
        assert trigger_server._hermes_step("a", "workflow-a", "Do the step") == "All done"
    finally:
        server.shutdown()
    assert seen["start"] == ("/v1/runs", {"input": "Do the step", "session_id": "workflow-a"})
    assert seen["session_header"] == "workflow-a"
    assert seen["events"] == "/v1/runs/run-1/events"
    assert trigger_server._STEPS["a"]["run_id"] == "run-1"


def test_finished_attempt_is_not_dispatched_again_after_restart(monkeypatch, trigger_server, tmp_path):
    trigger_server.RECEIPT_PATH = tmp_path / "receipts.sqlite3"
    payload = {
        "attempt_id": "018f0f6d-2d51-7d82-a8ef-1b646c15bd8e",
        "token": "token",
        "callback_url": "http://api/attempts/a",
    }

    class Thread:
        def __init__(self, **kwargs):
            pass

        def start(self):
            pass

    monkeypatch.setattr(trigger_server.threading, "Thread", Thread)
    assert trigger_server.start_workflow_step(payload) is True
    trigger_server._STEPS.clear()  # A callback loss or process restart cannot authorize another execution.
    assert trigger_server.start_workflow_step(payload) is False


@pytest.mark.parametrize("failure", ["download", "revoked", "cancelled"])
def test_file_handoff_failure_never_starts_runtime(monkeypatch, trigger_server, tmp_path, failure):
    monkeypatch.setenv("ARTIFACT_UPLOAD_ROOTS", str(tmp_path))
    trigger_server.RUNTIME_KIND = "hermes"
    trigger_server._STEPS["a"] = {"run_id": None, "stopped": False}
    files = [{"artifact_id": "018f0f6d-2d51-7d82-a8ef-1b646c15bd8e", "checksum": "a" * 64}]
    reads, reports, sessions = [], [], []

    def post(url, token, body, *, method="POST"):
        if url.endswith("/handoff"):
            reads.append(url)
            if len(reads) > 1 and failure == "revoked":
                raise RuntimeError("Admission fenced")
            return {"session_id": "s", "prompt": "p", "files": files}
        reports.append(body)

    def retrieve(files, directory, attempt_id):
        if failure == "download":
            raise RuntimeError("File unavailable")
        if failure == "cancelled":
            trigger_server._STEPS["a"]["stopped"] = True
        return []

    monkeypatch.setattr(trigger_server, "_post_json", post)
    monkeypatch.setattr(trigger_server, "_retrieve_workflow_files", retrieve)
    monkeypatch.setattr(trigger_server, "_hermes_step", lambda *args, **kwargs: sessions.append(args))
    trigger_server._run_workflow_step("a", "token", "http://api/attempts/a")
    assert sessions == []
    assert len(reports) == (0 if failure == "cancelled" else 1)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("runtime", ["hermes", "openclaw"])
def test_verified_workflow_inputs_are_readable_but_not_offered_to_file_sync(
    monkeypatch, trigger_server, tmp_path, runtime
):
    import json

    from api.domains.file_sync.rules import rules_manifest

    spec = importlib.util.spec_from_file_location("workflow_file_sync_probe", _SCRIPT.with_name("file-sync.py"))
    assert spec is not None and spec.loader is not None
    sync = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sync)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    ordinary = workspace / "ordinary.csv"
    ordinary.write_bytes(b"normal shared work\n")
    monkeypatch.setenv("ARTIFACT_UPLOAD_ROOTS", str(workspace))
    trigger_server.RUNTIME_KIND = runtime
    trigger_server._STEPS["a"] = {"run_id": None, "stopped": False}
    files = [{"artifact_id": "018f0f6d-2d51-7d82-a8ef-1b646c15bd8e", "checksum": "a" * 64}]
    seen, outcomes = {}, []

    def post(url, token, body, *, method="POST"):
        if url.endswith("/handoff"):
            return {"session_id": "s", "prompt": "Read the input", "files": files}
        outcomes.append(url)

    def retrieve(files, directory, attempt_id):
        destination = Path(directory) / files[0]["artifact_id"]
        destination.write_bytes(b"private pinned input\n")
        return [{**files[0], "path": str(destination)}]

    def step(*arguments, **kwargs):
        prompt = arguments[-1]
        manifest = json.loads(prompt.split("Verified input files (read these actual bytes): ")[1])
        seen["bytes"] = Path(manifest[0]["path"]).read_bytes()
        entries, complete, _ = sync.scan({**rules_manifest(runtime), "root": str(tmp_path)}, {}, settle_seconds=0)
        seen["paths"] = [entry["path"] for entry in entries]
        seen["complete"] = complete
        return '{"summary":"Read the verified input", "criteria_met":true}'

    monkeypatch.setattr(trigger_server, "_post_json", post)
    monkeypatch.setattr(trigger_server, "_retrieve_workflow_files", retrieve)
    monkeypatch.setattr(trigger_server, "_hermes_step" if runtime == "hermes" else "_openclaw_step", step)
    trigger_server._run_workflow_step("a", "token", "http://api/attempts/a")
    assert seen["bytes"] == b"private pinned input\n"
    assert seen["complete"] is True
    assert seen["paths"] == ["workspace/ordinary.csv"]
    assert outcomes == ["http://api/attempts/a/result"]
    assert list(workspace.iterdir()) == [ordinary]


def test_startup_cleans_abandoned_workflow_inputs_without_following_symlinks(monkeypatch, trigger_server, tmp_path):
    monkeypatch.setenv("ARTIFACT_UPLOAD_ROOTS", str(tmp_path))
    abandoned = tmp_path / ".workflow-files-stale"
    abandoned.mkdir()
    (abandoned / "input").write_text("private")
    keep = tmp_path / "ordinary"
    keep.mkdir()
    (keep / "file").write_text("keep")
    (tmp_path / ".workflow-files-link").symlink_to(keep, target_is_directory=True)
    trigger_server._clean_workflow_directories()
    assert not abandoned.exists()
    assert (keep / "file").read_text() == "keep"


@pytest.mark.parametrize("error", [PermissionError("permission denied"), OSError("device busy")])
def test_cleanup_failure_does_not_prevent_trigger_startup(monkeypatch, trigger_server, tmp_path, caplog, error):
    monkeypatch.setenv("ARTIFACT_UPLOAD_ROOTS", str(tmp_path))
    blocked = tmp_path / ".workflow-files-blocked"
    blocked.mkdir()
    removable = tmp_path / ".workflow-files-removable"
    removable.mkdir()
    rmtree = trigger_server.shutil.rmtree

    def remove(path):
        if path == blocked:
            raise error
        rmtree(path)

    # Ensure the failure happens before another directory still needing cleanup.
    monkeypatch.setattr(Path, "glob", lambda self, pattern: iter([blocked, removable]))
    monkeypatch.setattr(trigger_server.shutil, "rmtree", remove)
    started = []

    class Server:
        def __init__(self, *args):
            pass

        def serve_forever(self):
            started.append(True)

    monkeypatch.setattr("http.server.ThreadingHTTPServer", Server)
    runpy.run_path(str(_SCRIPT), run_name="__main__")

    assert started == [True]
    assert blocked.is_dir()
    assert not removable.exists()
    assert str(blocked) in caplog.text
    assert str(error) in caplog.text


def test_oversized_file_manifest_fails_before_download(monkeypatch, trigger_server, tmp_path):
    monkeypatch.setenv("ARTIFACT_UPLOAD_ROOTS", str(tmp_path))
    trigger_server.RUNTIME_KIND = "hermes"
    trigger_server._STEPS["a"] = {"run_id": None, "stopped": False}
    reports, downloads = [], []
    files = [{"artifact_id": "018f0f6d-2d51-7d82-a8ef-1b646c15bd8e", "checksum": "a" * 64}]

    def post(url, token, body, *, method="POST"):
        if url.endswith("/handoff"):
            return {"session_id": "s", "prompt": "x" * 63900, "files": files}
        reports.append(body)

    monkeypatch.setattr(trigger_server, "_post_json", post)
    monkeypatch.setattr(trigger_server, "_retrieve_workflow_files", lambda *args: downloads.append(args))
    trigger_server._run_workflow_step("a", "token", "http://api/attempts/a")
    assert downloads == []
    assert "context exceeds" in reports[0]["reason"]
    assert list(tmp_path.iterdir()) == []


def test_workflow_file_retrieval_runs_concurrently_and_preserves_manifest_order(monkeypatch, trigger_server, tmp_path):
    import threading
    from types import SimpleNamespace

    barrier = threading.Barrier(2, timeout=5)
    files = [
        {"artifact_id": "018f0f6d-2d51-7d82-a8ef-1b646c15bd8e", "checksum": "a" * 64},
        {"artifact_id": "018f0f6d-2d51-7d82-a8ef-1b646c15bd8f", "checksum": "b" * 64},
    ]

    def retrieve(*args, **kwargs):
        barrier.wait()
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(trigger_server.subprocess, "run", retrieve)
    result = trigger_server._retrieve_workflow_files(files, str(tmp_path), "attempt")
    assert [item["artifact_id"] for item in result] == [item["artifact_id"] for item in files]


def test_a_pod_with_bots_names_the_agent_in_the_openclaw_session_header(trigger_server) -> None:
    trigger_server.RUNTIME_SESSION_PREFIX = "agent:bot-1:"

    headers = trigger_server._runtime_headers("workflow-a")

    assert headers["X-OpenClaw-Session-Key"] == "agent:bot-1:workflow-a"


def test_a_pod_without_bots_keeps_the_openclaw_session_header(trigger_server) -> None:
    assert trigger_server._runtime_headers("workflow-a")["X-OpenClaw-Session-Key"] == "workflow-a"


def _created_arguments(monkeypatch, trigger_server, runtime_model: str) -> list[str]:
    calls = []
    monkeypatch.setattr(trigger_server, "_openclaw_json", lambda arguments: calls.append(arguments) or {"id": "job"})
    monkeypatch.setattr(trigger_server, "RUNTIME_MODEL", runtime_model)
    trigger_server._openclaw_create("agentbarn-hook-1", "Do it", "telegram")
    return calls[0]


def _option(arguments: list[str], name: str) -> str | None:
    return arguments[arguments.index(name) + 1] if name in arguments else None


def test_a_bots_trigger_server_schedules_the_job_as_that_bot_on_its_own_account(monkeypatch, trigger_server) -> None:
    bot = "0000000a-0000-4000-8000-00000000000a"

    arguments = _created_arguments(monkeypatch, trigger_server, f"openclaw/{bot}")

    assert (_option(arguments, "--agent"), _option(arguments, "--account")) == (bot, bot)
    assert _option(arguments, "--channel") == "telegram"


def test_a_parent_with_bots_schedules_its_jobs_as_main_on_its_default_account(monkeypatch, trigger_server) -> None:
    arguments = _created_arguments(monkeypatch, trigger_server, "openclaw/main")

    assert (_option(arguments, "--agent"), _option(arguments, "--account")) == ("main", "default")


@pytest.mark.parametrize("runtime_model", ["openclaw/default", ""])
def test_a_pod_without_bots_schedules_jobs_as_before(monkeypatch, trigger_server, runtime_model) -> None:
    arguments = _created_arguments(monkeypatch, trigger_server, runtime_model)

    assert "--agent" not in arguments
    assert "--account" not in arguments


class _FakeHermesWithApproval:
    """Hermes over real HTTP: the first run pauses a command until it is answered or stopped."""

    def __init__(self, *, stop_status: int = 200, resume_status: int = 200, event: dict | None = None):
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        self.requests: list[tuple[str, dict]] = []
        self.answered = threading.Event()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                import json

                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                fake.requests.append((self.path, body))
                status = 200
                if self.path == "/v1/runs":
                    reply = {"run_id": f"run-{sum(path == '/v1/runs' for path, _ in fake.requests)}"}
                    status = resume_status if body.get("resume_session") else 200
                else:
                    reply = {}
                    status = stop_status if self.path.endswith("/stop") else 200
                    fake.answered.set()
                data = json.dumps(reply).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                import json

                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                if self.path == "/v1/runs/run-1/events":
                    approval = event or {"command": "rm -rf ./out"}
                    event_data = {"event": "approval.request", "choices": ["once", "deny"], **approval}
                    self.wfile.write(f"data: {json.dumps(event_data)}\n\n".encode())
                    self.wfile.flush()
                    fake.answered.wait(5)
                    done = {"event": "run.completed", "text": "Deployed"}
                else:
                    done = {"event": "run.completed", "text": "Followed the guidance"}
                self.wfile.write(f"data: {json.dumps(done)}\n\n".encode())

            def log_message(self, format, *args):
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"


def _approval_step(monkeypatch, trigger_server, decision: dict, live_seconds: float = 30, **hermes_options):
    hermes = _FakeHermesWithApproval(**hermes_options)
    platform = []

    def post(url, token, body, *, method="POST"):
        platform.append((method, url.removeprefix("http://api/attempts/a"), body))
        if url.endswith("/approvals"):
            return {"id": "r1", "live_seconds": live_seconds}
        if url.endswith("/park") or method == "GET":
            return decision
        return None

    monkeypatch.setattr(trigger_server, "_post_json", post)
    monkeypatch.setattr(trigger_server, "_APPROVAL_POLL_SECONDS", 0)
    trigger_server.RUNTIME_API_URL = hermes.url
    trigger_server._STEPS["a"] = {"run_id": None, "stopped": False}
    try:
        result = trigger_server._hermes_step(
            "a", "workflow-a", "Do the step", callback=("token", "http://api/attempts/a")
        )
    except Exception as exc:  # returned so each test can assert on the exact outcome
        result = exc
    finally:
        hermes.server.shutdown()
    return result, hermes.requests, platform


def test_a_live_approval_releases_exactly_once_and_the_step_continues(monkeypatch, trigger_server) -> None:
    result, hermes, platform = _approval_step(monkeypatch, trigger_server, {"state": "APPROVED"})
    assert result == "Deployed"
    assert ("/v1/runs/run-1/approval", {"choice": "once"}) in hermes
    assert platform[0] == (
        "POST",
        "/approvals",
        {"command": "rm -rf ./out", "runtime_run_id": "run-1", "age_seconds": 0.0},
    )
    assert platform[-1] == ("POST", "/approvals/r1/released", {})


def test_a_live_decline_continues_the_same_session_with_the_guidance(monkeypatch, trigger_server) -> None:
    decision = {"state": "DECLINED", "prompt": "Do not run it. Their guidance: write to ./tmp instead"}
    result, hermes, _ = _approval_step(monkeypatch, trigger_server, decision)
    assert result == "Followed the guidance"
    assert ("/v1/runs/run-1/approval", {"choice": "once"}) not in hermes
    # Hermes is told no before the run stops, so the command is denied rather than abandoned.
    deny = hermes.index(("/v1/runs/run-1/approval", {"choice": "deny"}))
    assert deny < hermes.index(("/v1/runs/run-1/stop", {}))
    assert hermes[-1] == (
        "/v1/runs",
        {
            "input": decision["prompt"],
            "session_id": "workflow-a",
            "resume_session": True,
            "resume_require_history": True,
        },
    )


def test_a_decline_whose_session_cannot_be_stopped_is_not_resumed(monkeypatch, trigger_server) -> None:
    decision = {"state": "DECLINED", "prompt": "Do not run it."}
    result, hermes, _ = _approval_step(monkeypatch, trigger_server, decision, stop_status=500)
    assert isinstance(result, RuntimeError) and "could not be stopped" in str(result)
    assert [path for path, _ in hermes].count("/v1/runs") == 1


def test_a_continuation_without_session_history_fails_instead_of_starting_blind(monkeypatch, trigger_server) -> None:
    decision = {"state": "DECLINED", "prompt": "Do not run it."}
    result, _, _ = _approval_step(monkeypatch, trigger_server, decision, resume_status=409)
    assert isinstance(result, RuntimeError) and "could not be resumed" in str(result)


def test_the_live_window_is_measured_from_when_hermes_raised_the_request(monkeypatch, trigger_server) -> None:
    import time

    event = {"command": "rm -rf ./out", "timestamp": time.time() - 40}
    _, _, platform = _approval_step(monkeypatch, trigger_server, {"state": "APPROVED"}, event=event)
    assert 39 <= platform[0][2]["age_seconds"] <= 45


def test_a_request_without_an_exact_command_is_never_put_to_a_person(monkeypatch, trigger_server) -> None:
    event = {"description": "recursive delete"}
    result, hermes, platform = _approval_step(monkeypatch, trigger_server, {"state": "APPROVED"}, event=event)
    assert isinstance(result, trigger_server.NeedsAttention) and "recursive delete" in str(result)
    assert platform == []
    assert ("/v1/runs/run-1/stop", {}) in hermes


def test_an_unanswered_approval_parks_and_stops_the_session(monkeypatch, trigger_server) -> None:
    result, hermes, platform = _approval_step(monkeypatch, trigger_server, {"state": "PARKED"}, live_seconds=0)
    assert isinstance(result, trigger_server.ApprovalParked)
    assert ("/v1/runs/run-1/stop", {}) in hermes
    assert ("/v1/runs/run-1/approval", {"choice": "once"}) not in hermes
    assert ("POST", "/approvals/r1/park", {}) in platform


def test_a_decision_that_wins_the_park_race_is_still_honoured(monkeypatch, trigger_server) -> None:
    result, hermes, _ = _approval_step(monkeypatch, trigger_server, {"state": "APPROVED"}, live_seconds=0)
    assert result == "Deployed"
    assert ("/v1/runs/run-1/approval", {"choice": "once"}) in hermes


# --- commands an OpenClaw step asks about --------------------------------------

_STEP_SESSION = "workflow-018f0f6d-2d51-7d82-a8ef-1b646c15bd8e"
_QUESTION = {
    "session_key": f"agent:main:{_STEP_SESSION}",
    "run_id": "turn-1",
    "command": "rm -rf ./out",
    "age_seconds": 12,
}


class _FakeOpenClaw:
    """OpenClaw over real HTTP: the first turn asks about its commands before it answers, or keeps working."""

    def __init__(
        self,
        trigger_server,
        listener,
        questions: list[dict],
        *,
        history_status: int = 200,
        history=("x",),
        working: bool = False,
    ):
        self.turns: list[dict] = []
        self.answers: list[tuple[int, dict]] = []
        self.started = threading.Event()
        self.disconnected = threading.Event()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            timeout = 5

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.turns.append({"key": self.headers["X-OpenClaw-Session-Key"], **body})
                fake.started.set()
                if working:
                    self._wait_for_disconnect()
                    return
                if len(fake.turns) == 1 and questions:
                    with ThreadPoolExecutor() as pool:
                        asked = [pool.submit(_ask_step, listener, question) for question in questions]
                        fake.answers.extend(answer.result() for answer in asked)
                    if any(status != 200 or answer["choice"] != "once" for status, answer in fake.answers):
                        self._wait_for_disconnect()
                        return
                self._reply(200, {"choices": [{"message": {"content": f"Turn {len(fake.turns)}"}}]})

            def do_GET(self):
                fake.turns.append({"history": self.path})
                self._reply(history_status, {"messages": list(history)})

            def _wait_for_disconnect(self):
                with contextlib.suppress(TimeoutError):
                    if self.connection.recv(1) == b"":
                        fake.disconnected.set()

            def _reply(self, status, body):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, format, *args):
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        trigger_server.RUNTIME_API_URL = f"http://127.0.0.1:{self.server.server_port}"


def _ask_step(listener, question: dict, key: str = "runtime-key") -> tuple[int, dict]:
    connection = http.client.HTTPConnection("127.0.0.1", listener.server_port, timeout=10)
    connection.request(
        "POST",
        "/agent-triggers/v1/workflow-steps/approvals",
        json.dumps(question),
        {"Authorization": f"Bearer {key}"},
    )
    response = connection.getresponse()
    return response.status, json.loads(response.read())


@pytest.fixture
def openclaw_listener(monkeypatch, trigger_server):
    monkeypatch.setattr(trigger_server, "RUNTIME_KIND", "openclaw")
    monkeypatch.setattr(trigger_server, "RUNTIME_API_KEY", "runtime-key")
    monkeypatch.setattr(trigger_server, "RUNTIME_SESSION_PREFIX", "agent:main:")
    monkeypatch.setattr(trigger_server, "_APPROVAL_POLL_SECONDS", 0.01)
    listener = ThreadingHTTPServer(("127.0.0.1", 0), trigger_server.TriggerHandler)
    threading.Thread(target=listener.serve_forever, daemon=True).start()
    yield listener
    listener.shutdown()
    listener.server_close()


def _openclaw_approval(monkeypatch, trigger_server, listener, decide, questions=(_QUESTION,), live_seconds=30, **given):
    openclaw = _FakeOpenClaw(trigger_server, listener, list(questions), **given)
    platform = []

    def post(url, token, body, *, method="POST"):
        platform.append((method, url.removeprefix("http://api/attempts/a"), body))
        if url.endswith("/approvals"):
            return {"id": f"r{len(platform)}", "live_seconds": live_seconds}
        return decide() if url.endswith("/park") or method == "GET" else None

    monkeypatch.setattr(trigger_server, "_post_json", post)
    trigger_server._STEPS["a"] = {"run_id": None, "stopped": False}
    try:
        result = trigger_server._openclaw_step(
            "a", _STEP_SESSION, "Do the step", callback=("token", "http://api/attempts/a")
        )
    except Exception as exc:  # returned so each test can assert on the exact outcome
        result = exc
    finally:
        openclaw.server.shutdown()
        openclaw.server.server_close()
    return result, openclaw, platform


def test_an_approved_openclaw_command_runs_once_and_the_turn_continues(
    monkeypatch, trigger_server, openclaw_listener
) -> None:
    result, openclaw, platform = _openclaw_approval(
        monkeypatch, trigger_server, openclaw_listener, lambda: {"state": "APPROVED"}
    )

    assert (result, openclaw.answers) == ("Turn 1", [(200, {"choice": "once"})])
    method, path, raised = platform[0]
    assert (method, path) == ("POST", "/approvals")
    assert (raised["command"], raised["runtime_run_id"]) == ("rm -rf ./out", "turn-1")
    assert 12 <= raised["age_seconds"] < 15
    assert platform[-1] == ("POST", "/approvals/r1/released", {})


def test_a_declined_openclaw_command_ends_the_turn_and_resumes_with_the_guidance(
    monkeypatch, trigger_server, openclaw_listener
) -> None:
    decision = {"state": "DECLINED", "prompt": "Do not run it. Write to ./tmp instead"}
    result, openclaw, platform = _openclaw_approval(monkeypatch, trigger_server, openclaw_listener, lambda: decision)

    assert openclaw.answers == [(200, {"choice": "deny"})]
    assert openclaw.disconnected.wait(5)
    history, resumed = openclaw.turns[1:]
    assert history == {"history": f"/sessions/agent:main:{_STEP_SESSION}/history?limit=1"}
    assert resumed["messages"] == [{"role": "user", "content": decision["prompt"]}]
    assert resumed["key"] == openclaw.turns[0]["key"]
    assert result == f"Turn {len(openclaw.turns)}"
    assert not any(path.endswith("/released") for _, path, _ in platform)


def test_an_unanswered_openclaw_command_parks_and_ends_the_turn(monkeypatch, trigger_server, openclaw_listener) -> None:
    result, openclaw, platform = _openclaw_approval(
        monkeypatch, trigger_server, openclaw_listener, lambda: {"state": "PARKED"}, live_seconds=0
    )

    assert isinstance(result, trigger_server.ApprovalParked)
    assert openclaw.answers[0][0] == 409
    assert openclaw.disconnected.wait(5)
    assert ("POST", "/approvals/r1/park", {}) in platform


def test_two_openclaw_commands_are_asked_about_one_at_a_time(monkeypatch, trigger_server, openclaw_listener) -> None:
    second = {**_QUESTION, "command": "rm -rf ./build"}
    result, openclaw, platform = _openclaw_approval(
        monkeypatch, trigger_server, openclaw_listener, lambda: {"state": "APPROVED"}, questions=(_QUESTION, second)
    )

    assert (result, openclaw.answers) == ("Turn 1", [(200, {"choice": "once"})] * 2)
    steps = [path.rsplit("/", 1)[-1] for method, path, _ in platform if method == "POST"]
    assert steps == ["approvals", "released"] * 2


def test_a_command_queued_behind_a_declined_one_is_never_put_to_a_person(
    monkeypatch, trigger_server, openclaw_listener
) -> None:
    second = {**_QUESTION, "command": "rm -rf ./build"}
    decide_at = time.monotonic() + 1
    declined = {"state": "DECLINED", "prompt": "Do not run it."}
    _, openclaw, platform = _openclaw_approval(
        monkeypatch,
        trigger_server,
        openclaw_listener,
        lambda: declined if time.monotonic() > decide_at else {"state": "LIVE"},
        questions=(_QUESTION, second),
    )

    assert sorted(status for status, _ in openclaw.answers) == [200, 409]
    assert [path for method, path, _ in platform if method == "POST"] == ["/approvals"]


@pytest.mark.parametrize("given", [{"history_status": 404}, {"history": ()}])
def test_an_openclaw_continuation_without_history_fails_instead_of_starting_blind(
    monkeypatch, trigger_server, openclaw_listener, given
) -> None:
    openclaw = _FakeOpenClaw(trigger_server, openclaw_listener, [], **given)
    trigger_server._STEPS["a"] = {"run_id": None, "stopped": False}

    with pytest.raises(RuntimeError, match="could not be resumed"):
        trigger_server._openclaw_step("a", _STEP_SESSION, "Approved", resume=True)

    openclaw.server.shutdown()
    assert [list(turn) for turn in openclaw.turns] == [["history"]]


def test_cancelling_an_openclaw_step_that_waits_for_approval_ends_its_turn(
    monkeypatch, trigger_server, openclaw_listener
) -> None:
    def cancel():
        trigger_server.stop_workflow_step("a")
        return {"state": "LIVE"}

    result, openclaw, _ = _openclaw_approval(monkeypatch, trigger_server, openclaw_listener, cancel)

    assert isinstance(result, RuntimeError) and "cancelled" in str(result)
    assert openclaw.answers[0][0] == 409
    assert openclaw.disconnected.wait(5)


def test_cancelling_an_openclaw_step_while_the_agent_works_ends_its_turn(
    monkeypatch, trigger_server, openclaw_listener
) -> None:
    monkeypatch.setattr(trigger_server, "_STEP_TIMEOUT_SECONDS", 3)
    openclaw = _FakeOpenClaw(trigger_server, openclaw_listener, [], working=True)
    trigger_server._STEPS["a"] = {"run_id": None, "stopped": False}

    with ThreadPoolExecutor() as pool:
        step = pool.submit(trigger_server._openclaw_step, "a", _STEP_SESSION, "Do the step")
        assert openclaw.started.wait(5)
        trigger_server.stop_workflow_step("a")
        with pytest.raises(RuntimeError, match="cancelled"):
            step.result()

    assert openclaw.disconnected.wait(5)
    openclaw.server.shutdown()
    openclaw.server.server_close()


def test_an_openclaw_step_cancelled_before_it_connects_starts_no_turn(trigger_server, openclaw_listener) -> None:
    openclaw = _FakeOpenClaw(trigger_server, openclaw_listener, [])
    trigger_server._STEPS["a"] = {"run_id": None, "stopped": True}

    with pytest.raises(RuntimeError, match="cancelled"):
        trigger_server._openclaw_step("a", _STEP_SESSION, "Do the step")

    openclaw.server.shutdown()
    openclaw.server.server_close()
    assert openclaw.turns == []


def test_a_failed_approval_report_ends_the_openclaw_turn(monkeypatch, trigger_server, openclaw_listener) -> None:
    def unreachable():
        raise trigger_server.DispatchError("Workflow callback is unreachable")

    result, openclaw, _ = _openclaw_approval(monkeypatch, trigger_server, openclaw_listener, unreachable)

    assert isinstance(result, trigger_server.DispatchError)
    assert openclaw.answers[0][0] == 409


def test_waiting_for_a_person_does_not_use_up_an_openclaw_steps_time(
    monkeypatch, trigger_server, openclaw_listener
) -> None:
    monkeypatch.setattr(trigger_server, "_STEP_TIMEOUT_SECONDS", 0.5)
    answer_at = time.monotonic() + 1.5

    result, _, _ = _openclaw_approval(
        monkeypatch,
        trigger_server,
        openclaw_listener,
        lambda: {"state": "APPROVED" if time.monotonic() > answer_at else "LIVE"},
    )

    assert result == "Turn 1"


@pytest.mark.parametrize(
    ("question", "key", "status"),
    [
        (_QUESTION, "wrong", 401),
        (_QUESTION, "runtime-key", 404),
        ({**_QUESTION, "command": " "}, "runtime-key", 400),
        ({**_QUESTION, "command": "x" * 100_001}, "runtime-key", 400),
        ({**_QUESTION, "age_seconds": "soon"}, "runtime-key", 400),
    ],
)
def test_a_step_question_needs_the_runtimes_key_a_running_step_and_a_command(
    trigger_server, openclaw_listener, question, key, status
) -> None:
    trigger_server._STEPS.clear()

    assert _ask_step(openclaw_listener, question, key)[0] == status


def test_hermes_serves_no_step_questions(monkeypatch, trigger_server, openclaw_listener) -> None:
    monkeypatch.setattr(trigger_server, "RUNTIME_KIND", "hermes")

    assert _ask_step(openclaw_listener, _QUESTION)[0] == 404


# --- always-allowed commands ---------------------------------------------------


def _hermes_home(trigger_server, tmp_path, monkeypatch):
    home = tmp_path / "hermes"
    (home / "profiles" / "bot-a").mkdir(parents=True)
    monkeypatch.setattr(trigger_server, "HERMES_HOME", home)
    return home


def _write_config(home, allowlist=None, **other):
    config = {"model": {"default": "m"}, **other}
    if allowlist is not None:
        config["command_allowlist"] = allowlist
    (home / "config.yaml").write_text(yaml.safe_dump(config, sort_keys=False))


def test_command_approvals_join_the_agent_and_its_bots(trigger_server, tmp_path, monkeypatch) -> None:
    home = _hermes_home(trigger_server, tmp_path, monkeypatch)
    _write_config(home, ["git push *", "rm -rf ./build"])
    bot = home / "profiles" / "bot-a"
    _write_config(bot)
    (bot / "agentbarn-command-allowlist.json").write_text(json.dumps(["git push *", "npm publish"]))

    assert trigger_server.command_approvals() == ["git push *", "npm publish", "rm -rf ./build"]


def test_revoking_removes_the_pattern_from_every_home(trigger_server, tmp_path, monkeypatch) -> None:
    home = _hermes_home(trigger_server, tmp_path, monkeypatch)
    _write_config(home, ["git push *", "rm -rf ./build"], approvals={"mode": "smart"})
    (home / "agentbarn-command-allowlist.json").write_text(json.dumps(["git push *"]))
    bot = home / "profiles" / "bot-a"
    _write_config(bot, ["git push *"])

    assert trigger_server.revoke_command_approval("git push *") is True

    assert trigger_server.command_approvals() == ["rm -rf ./build"]
    kept = yaml.safe_load((home / "config.yaml").read_text())
    assert kept["approvals"] == {"mode": "smart"}
    assert json.loads((home / "agentbarn-command-allowlist.json").read_text()) == []
    assert yaml.safe_load((bot / "config.yaml").read_text())["command_allowlist"] == []


def test_revoking_a_pattern_nobody_holds_changes_nothing(trigger_server, tmp_path, monkeypatch) -> None:
    home = _hermes_home(trigger_server, tmp_path, monkeypatch)
    _write_config(home, ["git push *"])
    before = (home / "config.yaml").read_text()

    assert trigger_server.revoke_command_approval("never granted") is False
    assert (home / "config.yaml").read_text() == before


def test_only_hermes_serves_command_approvals(trigger_server, monkeypatch) -> None:
    monkeypatch.setattr(trigger_server, "RUNTIME_KIND", "openclaw")
    assert trigger_server._keeps_command_approvals() is False
    monkeypatch.setattr(trigger_server, "RUNTIME_KIND", "hermes")
    assert trigger_server._keeps_command_approvals() is True


def _serve(trigger_server, monkeypatch):
    monkeypatch.setattr(trigger_server, "TRIGGER_KEY", "trigger-key")
    monkeypatch.setattr(trigger_server, "RUNTIME_KIND", "hermes")
    server = trigger_server.ThreadingHTTPServer(("127.0.0.1", 0), trigger_server.TriggerHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _request(server, method, path, body=None, key="trigger-key"):
    request = urllib.request.Request(
        f"http://127.0.0.1:{server.server_address[1]}{path}",
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def test_the_trigger_server_lists_and_revokes_with_the_trigger_key(trigger_server, tmp_path, monkeypatch) -> None:
    home = _hermes_home(trigger_server, tmp_path, monkeypatch)
    _write_config(home, ["git push *"])
    server = _serve(trigger_server, monkeypatch)
    try:
        assert _request(server, "GET", "/agent-triggers/v1/command-approvals", key="wrong")[0] == 401
        assert _request(server, "GET", "/agent-triggers/v1/command-approvals") == (
            200,
            b'{"patterns":["git push *"]}',
        )
        revoke = "/agent-triggers/v1/command-approvals/revoke"
        assert _request(server, "POST", revoke, {"pattern": "git push *"}, key="wrong")[0] == 401
        assert _request(server, "POST", revoke, {"pattern": ""})[0] == 400
        assert _request(server, "POST", revoke, {"pattern": "x" * 2_001})[0] == 400
        assert _request(server, "POST", revoke, {"pattern": "git push *"})[0] == 204
        assert _request(server, "POST", revoke, {"pattern": "git push *"})[0] == 404
    finally:
        server.shutdown()
