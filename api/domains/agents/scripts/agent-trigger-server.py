"""Private, authenticated ingress for immediate one-shot Agent triggers and workflow steps.

Agent Barn only learns whether the native scheduler accepted the trigger. Hermes or
OpenClaw owns execution, delivery through the selected native channel (or none, for a
"No channel post" webhook), and run history.

A workflow step runs as a new session in this Agent's own runtime, under the Agent's
configured tools, integrations, approval mode and spend limits. Its outcome is reported
to the attempt's callback URL with the attempt's capability token.
"""

import hashlib
import hmac
import http.client
import json
import logging
import os
import re
import select
import shutil
import socket
import sqlite3
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from uuid import UUID

try:
    import yaml
except ImportError:  # The OpenClaw image has no PyYAML; only Hermes keeps a command allowlist.
    yaml: Any = None

_LOGGER = logging.getLogger(__name__)

PORT = int(os.environ.get("AGENT_TRIGGER_PORT", "8082"))
TRIGGER_KEY = os.environ.get("AGENT_TRIGGER_KEY", "")
RUNTIME_KIND = os.environ.get("RUNTIME_KIND", "")
RUNTIME_API_KEY = os.environ.get("RUNTIME_API_KEY", "")
RUNTIME_API_URL = os.environ.get("RUNTIME_API_URL", "").rstrip("/")
RUNTIME_MODEL = os.environ.get("RUNTIME_MODEL", "")
RUNTIME_SESSION_PREFIX = os.environ.get("RUNTIME_SESSION_PREFIX", "")
RECEIPT_PATH = Path(os.environ.get("AGENT_TRIGGER_RECEIPT_PATH", "/tmp/agent-trigger-receipts.sqlite3"))
MAX_BODY_BYTES = 128 * 1024
_LLM_ERROR_MARKER = os.environ.get("AGENTBARN_LLM_ERROR_MARKER", "/tmp/agentbarn-llm-terminal-error.json")
if os.environ.get("GATEWAY_MULTIPLEX_PROFILES") == "1":
    _LLM_ERROR_MARKER += "." + hashlib.sha256(os.environ.get("OPENAI_API_KEY", "").encode()).hexdigest()[:16]
elif RUNTIME_SESSION_PREFIX:
    _LLM_ERROR_MARKER += "." + hashlib.sha256(os.environ.get("LITELLM_API_KEY", "").encode()).hexdigest()[:16]
PLATFORMS = {"slack", "discord", "telegram", "teams"}
# The commands someone answered "Always" for. Hermes keeps them in each home's config.yaml,
# and in a sidecar while manual mode keeps them out of it (see config-merge.py).
COMMAND_APPROVALS_PATH = "/agent-triggers/v1/command-approvals"
COMMAND_APPROVALS_REVOKE_PATH = f"{COMMAND_APPROVALS_PATH}/revoke"
HERMES_HOME = Path(os.environ.get("HERMES_HOME", "/opt/data"))
_ALLOWLIST_KEY = "command_allowlist"
_ALLOWLIST_SIDECAR = "agentbarn-command-allowlist.json"
_MAX_PATTERN_LENGTH = 2_000
_APPROVALS_LOCK = threading.Lock()
# ponytail: one process-wide lock serializes every dispatch, including its runtime
# calls (up to ~15s). Fine at webhook volume; lock per idempotency key if it queues.
_LOCK = threading.Lock()


class DispatchError(RuntimeError):
    pass


class NotSubmittedError(DispatchError):
    """The runtime certainly created no job, so the same key may safely try again."""


class RuntimeRejectedError(ValueError):
    """The runtime refused the job (4xx); it created nothing and will refuse again."""


class ConflictError(ValueError):
    pass


def _database() -> sqlite3.Connection:
    RECEIPT_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(RECEIPT_PATH)
    # native_job_id is NULL while a create is in flight or its outcome is unknown.
    db.execute(
        "CREATE TABLE IF NOT EXISTS trigger_receipts ("
        "idempotency_key TEXT PRIMARY KEY, payload_hash TEXT NOT NULL, native_job_id TEXT)"
    )
    db.execute("CREATE TABLE IF NOT EXISTS workflow_step_receipts (attempt_id TEXT PRIMARY KEY)")
    db.commit()
    return db


def _request_json(method: str, path: str, body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(
        f"{RUNTIME_API_URL}{path}",
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {RUNTIME_API_KEY}",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            decoded = json.loads(response.read())
    except urllib.error.HTTPError as exc:
        # A 4xx (e.g. Hermes' 5,000-character prompt cap) will fail the same way on retry.
        if 400 <= exc.code < 500:
            raise RuntimeRejectedError(f"Hermes rejected the trigger with HTTP {exc.code}") from exc
        raise DispatchError("Hermes scheduler rejected the trigger") from exc
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, ConnectionRefusedError):
            raise NotSubmittedError("Hermes scheduler is not accepting connections") from exc
        raise DispatchError("Hermes scheduler rejected the trigger") from exc
    except (OSError, ValueError) as exc:
        raise DispatchError("Hermes scheduler rejected the trigger") from exc
    if not isinstance(decoded, dict):
        raise DispatchError("Hermes scheduler returned an invalid response")
    return decoded


def _job_name(invocation_id: str, generation: int) -> str:
    return f"agentbarn-hook-{invocation_id.replace('-', '')}-{generation}"


def _run_at() -> str:
    # The native scheduler fires the one-shot itself. A forced "run now" is avoided:
    # OpenClaw preserves a future one-shot schedule after a forced run (so the job
    # would fire again later), and OpenClaw never schedules an `at` in the past.
    return (datetime.now(UTC) + timedelta(seconds=5)).isoformat().replace("+00:00", "Z")


def _job_id(job: object, runtime: str) -> str:
    job_id = str(job.get("id") or job.get("jobId") or "") if isinstance(job, dict) else ""
    if not job_id:
        raise DispatchError(f"{runtime} job has no identifier")
    return job_id


def _hermes_find(name: str) -> str | None:
    jobs = _request_json("GET", "/api/jobs?include_disabled=true").get("jobs", [])
    existing = next((job for job in jobs if isinstance(job, dict) and job.get("name") == name), None)
    return None if existing is None else _job_id(existing, "Hermes")


def _hermes_create(name: str, prompt: str, platform: str | None) -> str:
    created = _request_json(
        "POST",
        "/api/jobs",
        {
            "name": name,
            "schedule": _run_at(),
            "prompt": prompt,
            # "local" resolves no delivery target; the run's output stays with the job.
            "deliver": platform or "local",
            "repeat": 1,
        },
    ).get("job")
    return _job_id(created, "Hermes")


# Each `openclaw` CLI call is a separate Node process of about 165 MiB, beside a gateway that
# already holds most of the pod's memory limit; a few at once get the pod OOM-killed.
_OPENCLAW_CLI_LOCK = threading.Lock()
# Job id -> (the lastRunAtMs its run history was read at, that history).
_OPENCLAW_RUNS_CACHE: dict[str, tuple[int, list[tuple[datetime, str | None]]]] = {}


def _openclaw_json(arguments: list[str]) -> object:
    try:
        with _OPENCLAW_CLI_LOCK:
            completed = subprocess.run(
                ["openclaw", "automations", *arguments, "--json"],
                check=True,
                capture_output=True,
                text=True,
                timeout=15,
            )
        return json.loads(completed.stdout)
    except FileNotFoundError as exc:
        raise NotSubmittedError("OpenClaw CLI is not available") from exc
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise DispatchError("OpenClaw scheduler rejected the trigger") from exc


def _openclaw_gateway(method: str, params: dict) -> object:
    """Call an OpenClaw Gateway method, one CLI process at a time like every other call."""
    try:
        with _OPENCLAW_CLI_LOCK:
            completed = subprocess.run(
                ["openclaw", "gateway", "call", method, "--params", json.dumps(params), "--json"],
                check=True,
                capture_output=True,
                text=True,
                timeout=15,
            )
        return json.loads(completed.stdout)
    except FileNotFoundError as exc:
        raise NotSubmittedError("OpenClaw CLI is not available") from exc
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise DispatchError("OpenClaw Gateway did not answer") from exc


def _openclaw_jobs(payload: object) -> list[dict]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        values = payload.get("jobs")
        if isinstance(values, list):
            return [item for item in values if isinstance(item, dict)]
    return []


def _openclaw_find(name: str) -> str | None:
    existing = next((job for job in _openclaw_jobs(_openclaw_json(["list", "--all"])) if job.get("name") == name), None)
    return None if existing is None else _job_id(existing, "OpenClaw")


def _openclaw_owner() -> list[str]:
    runtime, _, agent = RUNTIME_MODEL.partition("/")
    if runtime != "openclaw" or agent in ("", "default"):
        return []
    return ["--agent", agent, "--account", "default" if agent == "main" else agent]


def _openclaw_create(name: str, prompt: str, platform: str | None) -> str:
    if platform is None:
        # Without a delivery flag OpenClaw defaults an isolated job to announcing its final text.
        delivery = ["--no-deliver"]
    else:
        delivery = ["--announce", "--channel", "msteams" if platform == "teams" else platform]
    created = _openclaw_json(
        [
            "create",
            *_openclaw_owner(),
            "--at",
            _run_at(),
            "--message",
            prompt,
            "--name",
            name,
            "--session",
            "isolated",
            *delivery,
        ]
    )
    return _job_id(created.get("job", created) if isinstance(created, dict) else None, "OpenClaw")


def dispatch(idempotency_key: str, payload: dict) -> str:
    """Submit at most one native job per idempotency key.

    A pending receipt is committed before the create call. If a retry finds it
    pending and the runtime has no job by that name, the first create may still
    have run (one-shot jobs delete themselves), so the outcome is reported as
    unknown instead of risking a second run. A failure that proves nothing was
    created drops the receipt, so a retry of the same key submits normally.
    """
    if RUNTIME_KIND == "hermes":
        find, create = _hermes_find, _hermes_create
    elif RUNTIME_KIND == "openclaw":
        find, create = _openclaw_find, _openclaw_create
    else:
        raise DispatchError("Unsupported Agent runtime")
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    payload_hash = hashlib.sha256(encoded).hexdigest()
    with _LOCK, closing(_database()) as db:
        receipt = db.execute(
            "SELECT payload_hash, native_job_id FROM trigger_receipts WHERE idempotency_key = ?",
            (idempotency_key,),
        ).fetchone()
        if receipt is not None:
            if not hmac.compare_digest(receipt[0], payload_hash):
                raise ConflictError("Idempotency key was already used for another trigger")
            if receipt[1] is not None:
                return str(receipt[1])

        name = _job_name(payload["invocation_id"], payload["dispatch_generation"])
        native_job_id = find(name)
        if native_job_id is None:
            if receipt is not None:
                raise ConflictError("Submission outcome is unknown; check the runtime's jobs before retrying")
            db.execute(
                "INSERT INTO trigger_receipts (idempotency_key, payload_hash) VALUES (?, ?)",
                (idempotency_key, payload_hash),
            )
            db.commit()
            try:
                native_job_id = create(name, payload["prompt"], payload["delivery_platform"])
            except (NotSubmittedError, RuntimeRejectedError):
                db.execute("DELETE FROM trigger_receipts WHERE idempotency_key = ?", (idempotency_key,))
                db.commit()
                raise
        db.execute(
            "INSERT INTO trigger_receipts (idempotency_key, payload_hash, native_job_id) VALUES (?, ?, ?) "
            "ON CONFLICT (idempotency_key) DO UPDATE SET native_job_id = excluded.native_job_id",
            (idempotency_key, payload_hash, native_job_id),
        )
        db.commit()
        return native_job_id


# Workflow steps -----------------------------------------------------------------

WORKFLOW_STEPS_PATH = "/agent-triggers/v1/workflow-steps"
STEP_APPROVALS_PATH = f"{WORKFLOW_STEPS_PATH}/approvals"
_STEP_PATH = re.compile(r"^/agent-triggers/v1/workflow-steps/([0-9a-f-]{36})/stop$")
_STEP_TIMEOUT_SECONDS = 900
_APPROVAL_POLL_SECONDS = 2
# The platform stores the verbatim command up to this size; a longer one is never shown truncated.
_APPROVAL_COMMAND_LIMIT = 100_000
_APPROVAL_BODY_LIMIT = 6 * _APPROVAL_COMMAND_LIMIT + 4_096
_SUMMARY_LIMIT = 4000
_FILE_HANDOFF_TIMEOUT_SECONDS = 120
# In-flight steps by attempt id. Process-local: a pod restart ends the session, and the
# platform blocks the run when the attempt expires.
_STEPS_LOCK = threading.Lock()
_STEPS: dict[str, dict] = {}


class InvalidWorkflowResult(RuntimeError):
    """The model response cannot be safely admitted as a result."""


class NeedsAttention(RuntimeError):
    """The session stopped for something only a person can resolve, such as an approval."""


def _post_json(url: str, token: str, body: dict | None, *, method: str = "POST") -> dict | None:
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    for attempt in range(5):
        request = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                raw = response.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as exc:
            if exc.code < 500 and exc.code != 429:
                raise
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(2**attempt)
    raise DispatchError("Workflow callback is unreachable")


def _runtime_headers(session_id: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {RUNTIME_API_KEY}",
        "Content-Type": "application/json",
        "X-Hermes-Session-Key": session_id,
        "X-OpenClaw-Session-Key": f"{RUNTIME_SESSION_PREFIX}{session_id}",
    }


def _sse_events(response):
    data_lines: list[str] = []
    for raw_line in response:
        line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
        if line == "":
            if data_lines:
                yield "\n".join(data_lines)
            data_lines = []
        elif line.startswith("data:"):
            data_lines.append(line[len("data:") :].strip())
    if data_lines:
        yield "\n".join(data_lines)


class ApprovalParked(RuntimeError):
    """The live approval window closed; the platform holds the request and stopped this session."""


def _hermes_step(
    attempt_id: str,
    session_id: str,
    prompt: str,
    *,
    resume: bool = False,
    callback: tuple[str, str] | None = None,
) -> str:
    """Run one Hermes turn. With a callback, approvals are decided through the platform; otherwise they stop it."""
    body: dict = {"input": prompt, "session_id": session_id}
    if resume:
        # A continuation must see the step's earlier turns; an empty history fails instead.
        body["resume_session"] = True
        body["resume_require_history"] = True
    request = urllib.request.Request(
        f"{RUNTIME_API_URL}/v1/runs",
        data=json.dumps(body).encode(),
        method="POST",
        headers=_runtime_headers(session_id),
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            run_id = json.loads(response.read())["run_id"]
    except urllib.error.HTTPError as exc:
        if resume:
            raise RuntimeError(
                f"The step's earlier session could not be resumed (HTTP {exc.code}); it was not continued"
            ) from exc
        raise
    with _STEPS_LOCK:
        if attempt_id in _STEPS:
            _STEPS[attempt_id]["run_id"] = run_id
            _STEPS[attempt_id]["session_id"] = session_id
        stopped = _STEPS.get(attempt_id, {}).get("stopped", False)
    if stopped:
        _stop_hermes(run_id, session_id)
        raise RuntimeError("Agent session cancelled")
    events = urllib.request.Request(
        f"{RUNTIME_API_URL}/v1/runs/{run_id}/events",
        method="GET",
        headers={**_runtime_headers(session_id), "Accept": "text/event-stream"},
    )
    with urllib.request.urlopen(events, timeout=_STEP_TIMEOUT_SECONDS) as response:
        for data in _sse_events(response):
            payload = json.loads(data)
            event = payload.get("event")
            if event == "approval.request":
                command = payload.get("command")
                exact = isinstance(command, str) and bool(command.strip()) and len(command) <= _APPROVAL_COMMAND_LIMIT
                if callback is None or not exact:
                    # Only the verbatim command may be put to a person; anything else stops for chat.
                    _stop_hermes(run_id, session_id)
                    shown = str(command or payload.get("description") or "a command")[:500]
                    raise NeedsAttention(f"The Agent needs approval to run {shown}. Approve it in chat, then rerun.")
                guidance = _await_approval(attempt_id, callback, run_id, session_id, str(command), _event_age(payload))
                if guidance is not None:
                    # Declined, denied and stopped: the same session continues with the guidance.
                    return _hermes_step(attempt_id, session_id, guidance, resume=True, callback=callback)
                continue
            if event == "run.completed":
                return str(payload.get("text") or payload.get("output") or "")
            if event in ("run.failed", "run.cancelled"):
                raise RuntimeError(str(payload.get("error") or f"Agent session {event.split('.')[1]}"))
    raise RuntimeError("The Agent session ended without a result")


def _event_age(payload: dict) -> float:
    """Seconds since Hermes raised the event; its approval timeout runs from then, not from when we read it."""
    stamp = payload.get("timestamp")
    try:
        if isinstance(stamp, (int, float)) and not isinstance(stamp, bool):
            raised_at = float(stamp)
        elif isinstance(stamp, str):
            parsed = datetime.fromisoformat(stamp)
            raised_at = (parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)).timestamp()
        else:
            return 0.0
    except ValueError:
        return 0.0
    return min(max(time.time() - raised_at, 0.0), 3600.0)


def _answer_hermes(run_id: str, session_id: str, choice: str) -> None:
    answer = urllib.request.Request(
        f"{RUNTIME_API_URL}/v1/runs/{run_id}/approval",
        data=json.dumps({"choice": choice}).encode(),
        method="POST",
        headers=_runtime_headers(session_id),
    )
    urllib.request.urlopen(answer, timeout=30).close()


def _decision(
    attempt_id: str,
    callback: tuple[str, str],
    run_id: str,
    command: str,
    age: float,
    ended: Callable[[], bool] = lambda: False,
) -> tuple[dict, str]:
    """Put a command to a person and wait. Returns their decision and the request's URL; raises when it parks."""
    token, callback_url = callback
    raised = (
        _post_json(
            f"{callback_url}/approvals",
            token,
            {"command": command, "runtime_run_id": run_id, "age_seconds": round(age, 3)},
        )
        or {}
    )
    request_url = f"{callback_url}/approvals/{raised['id']}"
    deadline = time.monotonic() + float(raised["live_seconds"])
    while True:
        with _STEPS_LOCK:
            stopped = _STEPS.get(attempt_id, {}).get("stopped", False)
        if stopped or ended():
            raise RuntimeError("Agent session cancelled")
        if time.monotonic() >= deadline:
            # Park first: a decision that arrived meanwhile wins and is acted on below.
            status = _post_json(f"{request_url}/park", token, {}) or {}
            if status.get("state") == "PARKED":
                raise ApprovalParked()
        else:
            status = _post_json(request_url, token, None, method="GET") or {}
        if status.get("state") in ("APPROVED", "DECLINED"):
            return status, request_url
        time.sleep(_APPROVAL_POLL_SECONDS)


def _await_approval(
    attempt_id: str, callback: tuple[str, str], run_id: str, session_id: str, command: str, age: float = 0.0
) -> str | None:
    """Hold the live request until a person decides. Returns None once approved, or the decline prompt."""
    try:
        status, request_url = _decision(attempt_id, callback, run_id, command, age)
        if status["state"] == "APPROVED":
            _answer_hermes(run_id, session_id, "once")
            _post_json(f"{request_url}/released", callback[0], {})
            return None
        # Deny, then stop: two runs must never share the session the guidance resumes.
        _answer_hermes(run_id, session_id, "deny")
        if not _stop_hermes(run_id, session_id):
            raise RuntimeError("The Agent session could not be stopped after a declined command")
        return str(status["prompt"])
    except BaseException:
        # Never leave a held command behind: parked, fenced or failed, the session stops here.
        _stop_hermes(run_id, session_id)
        raise


def _stop_hermes(run_id: str, session_id: str) -> bool:
    """Stop a Hermes run; True once it is stopped or had already ended."""
    try:
        stop = urllib.request.Request(
            f"{RUNTIME_API_URL}/v1/runs/{run_id}/stop", data=b"{}", method="POST", headers=_runtime_headers(session_id)
        )
        urllib.request.urlopen(stop, timeout=10).close()
        return True
    except urllib.error.HTTPError as exc:
        return exc.code in (404, 409)
    except (urllib.error.URLError, OSError):
        return False


class _OpenClawTurn:
    """One blocking OpenClaw turn. OpenClaw stops a turn, and its running command, when its connection closes."""

    def __init__(self, attempt_id: str, session_id: str, callback: tuple[str, str] | None) -> None:
        self.attempt_id = attempt_id
        self.session_id = session_id
        self.callback = callback
        self.asking = threading.Lock()
        self._over = False
        self._lock = threading.Lock()
        self._ending: Exception | str | None = None
        self._waited = 0.0
        self._waiting_since: float | None = None
        parts = urllib.parse.urlsplit(RUNTIME_API_URL)
        self._connection = http.client.HTTPConnection(parts.netloc, timeout=_STEP_TIMEOUT_SECONDS)

    @property
    def ended(self) -> bool:
        return self._over or self._ending is not None

    def waited(self) -> float:
        with self._lock:
            since = self._waiting_since
            return self._waited + (time.monotonic() - since if since is not None else 0.0)

    def wait_starts(self) -> None:
        with self._lock:
            self._waiting_since = time.monotonic()

    def wait_ends(self) -> None:
        with self._lock:
            self._waited += time.monotonic() - (self._waiting_since or time.monotonic())
            self._waiting_since = None

    def end(self, ending: Exception | str) -> None:
        """Stop the turn: with what it fails with, or with the prompt its session continues with."""
        with self._lock:
            if self._ending is None:
                self._ending = ending
            connected = self._connection.sock
        if connected is not None:
            try:
                connected.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass  # already closed

    def run(self, prompt: str) -> tuple[str, str | None]:
        """Returns the reply, or the prompt the session continues with when a person declined a command."""
        try:
            self._connection.connect()
            with _STEPS_LOCK:
                step = _STEPS.setdefault(self.attempt_id, {"run_id": None, "stopped": False})
                step["turn"] = self
                stopped = step["stopped"]
            if stopped:
                raise RuntimeError("Agent session cancelled")
            reply = self._request(prompt)
        except Exception:
            if self._ending is None:
                raise
            reply = ""
        finally:
            self._over = True
            self._connection.close()
        if isinstance(self._ending, Exception):
            raise self._ending
        return reply, self._ending

    def _request(self, prompt: str) -> str:
        body = {
            "model": RUNTIME_MODEL or "openclaw/default",
            "stream": False,
            "user": self.session_id,
            "messages": [{"role": "user", "content": prompt}],
        }
        self._connection.request(
            "POST", "/v1/chat/completions", json.dumps(body).encode(), _runtime_headers(self.session_id)
        )
        started = time.monotonic()
        while not select.select([self._connection.sock], [], [], _APPROVAL_POLL_SECONDS)[0]:
            if time.monotonic() - started - self.waited() >= _STEP_TIMEOUT_SECONDS:
                raise TimeoutError("timed out")
        response = self._connection.getresponse()
        raw = response.read()
        if response.status >= 400:
            raise RuntimeError(f"HTTP {response.status}: {raw.decode(errors='replace')[:500]}")
        return str(json.loads(raw)["choices"][0]["message"]["content"] or "")


def _openclaw_step(
    attempt_id: str,
    session_id: str,
    prompt: str,
    *,
    resume: bool = False,
    callback: tuple[str, str] | None = None,
) -> str:
    """Run one OpenClaw turn. The approvals plugin asks about its commands through `answer_step_question`."""
    if resume:
        _require_openclaw_history(session_id)
    reply, guidance = _OpenClawTurn(attempt_id, session_id, callback).run(prompt)
    if guidance is not None:
        return _openclaw_step(attempt_id, session_id, guidance, resume=True, callback=callback)
    return reply


def _require_openclaw_history(session_id: str) -> None:
    """OpenClaw starts an unknown session afresh; a continuation must see the step's earlier turns."""
    headers = _runtime_headers(session_id)
    session = urllib.parse.quote(headers["X-OpenClaw-Session-Key"], safe=":")
    request = urllib.request.Request(f"{RUNTIME_API_URL}/sessions/{session}/history?limit=1", headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            if json.loads(response.read())["messages"]:
                return
        cause = "it has no history"
    except urllib.error.HTTPError as exc:
        cause = f"HTTP {exc.code}"
    raise RuntimeError(f"The step's earlier session could not be resumed ({cause}); it was not continued")


def answer_step_question(question: dict, respond: Callable[[int, dict], None]) -> None:
    """Hold an OpenClaw step's command until a person decides, one command of a step at a time."""
    received = time.monotonic()
    session_id = question["session_key"].rsplit(":", 1)[-1]
    with _STEPS_LOCK:
        turns = [step.get("turn") for step in _STEPS.values()]
    turn = next((turn for turn in turns if turn and turn.session_id == session_id and not turn.ended), None)
    if turn is None or turn.callback is None:
        respond(404, {"error": "no workflow step is running in this session"})
        return
    with turn.asking:
        if turn.ended:
            respond(409, {"error": "the turn ended before this command was asked about"})
            return
        turn.wait_starts()
        try:
            age = question["age_seconds"] + time.monotonic() - received
            status, request_url = _decision(
                turn.attempt_id, turn.callback, question["run_id"], question["command"], age, lambda: turn.ended
            )
            if status["state"] == "APPROVED":
                respond(200, {"choice": "once"})
                _post_json(f"{request_url}/released", turn.callback[0], {})
                return
            turn.end(str(status["prompt"]))
            respond(200, {"choice": "deny"})
        except Exception as exc:
            # Never leave a held command behind: parked, fenced or failed, the turn stops here.
            turn.end(exc)
            respond(409, {"error": "the command was not approved"})
        finally:
            turn.wait_ends()


def _step_question(payload: object) -> dict:
    if not isinstance(payload, dict):
        raise TypeError("body must be an object")
    question = {name: payload.get(name) for name in ("session_key", "run_id", "command")}
    if not all(isinstance(value, str) and value.strip() for value in question.values()):
        raise ValueError("invalid step question")
    if len(str(question["command"])) > _APPROVAL_COMMAND_LIMIT:
        raise ValueError("the command is too long to be shown in full")
    age = payload.get("age_seconds")
    if isinstance(age, bool) or not isinstance(age, (int, float)) or not 0 <= age <= 3600:
        raise ValueError("invalid step question")
    return {**question, "age_seconds": float(age)}


def _raise_if_model_refused(reply: str, started: float) -> None:
    try:
        given = json.loads(Path(_LLM_ERROR_MARKER).read_text(encoding="utf-8"))["replies"]
        texts = [str(entry["text"]) for entry in given if float(entry["at"]) >= started]
    except (OSError, ValueError, TypeError, KeyError):
        return
    for text in texts:
        if reply == text or reply.endswith(f"\n\n{text}"):
            raise RuntimeError(text)


def _parse_step_reply(text: str, *, require_envelope: bool = False) -> tuple[bool, str]:
    """The Agent is asked for {"summary", "criteria_met"}; plain prose still counts as the summary."""
    if not text.strip():
        raise RuntimeError("The Agent returned an empty reply")
    # Models often write a multi-line Markdown summary with raw line breaks inside the string.
    decoder = json.JSONDecoder(strict=False)
    # Repair the specific extra quote observed in a model response.
    candidate = re.sub(r',\s*"\s*"criteria_met"\s*:', ', "criteria_met":', text)
    looks_like_envelope = bool(re.search(r'"(?:summary|criteria_met)"\s*:', candidate))
    for match in re.finditer(r"\{", candidate):
        try:
            reply, _ = decoder.raw_decode(candidate, match.start())
        except ValueError:
            continue
        if isinstance(reply, dict) and ("summary" in reply or "criteria_met" in reply):
            if (
                isinstance(reply.get("summary"), str)
                and reply["summary"].strip()
                and isinstance(reply.get("criteria_met"), bool)
            ):
                return reply["criteria_met"], reply["summary"].strip()[:_SUMMARY_LIMIT]
            raise InvalidWorkflowResult("The Agent returned an invalid workflow result")
    if looks_like_envelope or require_envelope:
        raise InvalidWorkflowResult("The Agent returned a malformed workflow result")
    return True, text.strip()[:_SUMMARY_LIMIT]


def _retrieve_workflow_files(files: list[dict], directory: str, attempt_id: str) -> list[dict]:
    deadline = time.monotonic() + _FILE_HANDOFF_TIMEOUT_SECONDS

    def retrieve(item: dict) -> dict:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError("Workflow file retrieval timed out")
        artifact_id = str(UUID(item["artifact_id"]))
        destination = str(Path(directory) / artifact_id)
        result = subprocess.run(
            [
                "/usr/local/bin/agentbarn-artifacts",
                "retrieve",
                artifact_id,
                destination,
                "--checksum",
                item["checksum"],
                "--attempt-id",
                attempt_id,
            ],
            capture_output=True,
            timeout=remaining,
            check=False,
        )
        if result.returncode:
            raise RuntimeError("Workflow input file retrieval failed; check access and storage availability")
        return {**item, "path": destination}

    with ThreadPoolExecutor(max_workers=4) as pool:
        return list(pool.map(retrieve, files))


def _run_workflow_step(attempt_id: str, token: str, callback_url: str) -> None:
    directory = None
    try:
        handoff = _post_json(f"{callback_url}/handoff", token, None, method="GET") or {}
        session_id, prompt = str(handoff["session_id"]), str(handoff["prompt"])
        resume = bool(handoff.get("resume"))
        if handoff.get("files"):
            workspace = os.environ.get("ARTIFACT_UPLOAD_ROOTS", "").split(":")[0]
            if not workspace:
                raise RuntimeError("Workflow file workspace is unavailable")
            directory = tempfile.mkdtemp(prefix=".workflow-files-", dir=workspace)
            files = [
                {**item, "path": str(Path(directory) / str(UUID(item["artifact_id"])))} for item in handoff["files"]
            ]
            manifest = "\nVerified input files (read these actual bytes): " + json.dumps(files)
            if len((prompt + manifest).encode()) > 64000:
                raise RuntimeError("Workflow context exceeds the context limit")
            _retrieve_workflow_files(handoff["files"], directory, attempt_id)
            _post_json(f"{callback_url}/handoff", token, None, method="GET")
            prompt += manifest
        with _STEPS_LOCK:
            if _STEPS.get(attempt_id, {}).get("stopped"):
                return
        if len(prompt.encode()) > 64000:
            raise RuntimeError("Workflow context exceeds the context limit")
        started = time.time()
        if RUNTIME_KIND == "hermes":
            text = _hermes_step(attempt_id, session_id, prompt, resume=resume, callback=(token, callback_url))
        elif RUNTIME_KIND == "openclaw":
            text = _openclaw_step(attempt_id, session_id, prompt, resume=resume, callback=(token, callback_url))
        else:
            raise RuntimeError("Unsupported Agent runtime")
        _raise_if_model_refused(text, started)
        try:
            met, summary = _parse_step_reply(text)
        except InvalidWorkflowResult:
            # Revalidate admission before another model turn; never repeat the step's work.
            _post_json(f"{callback_url}/handoff", token, None, method="GET")
            with _STEPS_LOCK:
                if _STEPS.get(attempt_id, {}).get("stopped"):
                    return
            correction = (
                "Your previous workflow result was malformed. Do not use tools or repeat any work. "
                "Correct only the response format, preserving the actual result and whether the criteria were met. "
                'Reply with ONLY valid JSON: {"summary": string, "criteria_met": boolean}. '
                "Previous response:\n" + text[:8000]
            )
            if RUNTIME_KIND == "hermes":
                corrected = _hermes_step(attempt_id, session_id, correction, callback=(token, callback_url))
            else:
                corrected = _openclaw_step(attempt_id, session_id, correction, callback=(token, callback_url))
            _raise_if_model_refused(corrected, started)
            met, summary = _parse_step_reply(corrected, require_envelope=True)
        if met:
            _post_json(f"{callback_url}/result", token, {"summary": summary, "criteria_met": True})
        else:
            _post_json(f"{callback_url}/failure", token, {"reason": summary[:2000], "retryable": False})
    except ApprovalParked:
        pass  # the platform already moved the run to Awaiting Approval
    except InvalidWorkflowResult as exc:
        _post_json(f"{callback_url}/failure", token, {"reason": str(exc), "retryable": False})
    except NeedsAttention as exc:
        _report_failure(attempt_id, token, callback_url, str(exc), needs_attention=True)
    except Exception as exc:  # every failure is reported, never swallowed silently
        _report_failure(attempt_id, token, callback_url, str(exc) or exc.__class__.__name__)
    finally:
        if directory:
            shutil.rmtree(directory, ignore_errors=True)
        with _STEPS_LOCK:
            _STEPS.pop(attempt_id, None)


def _report_failure(
    attempt_id: str, token: str, callback_url: str, reason: str, *, needs_attention: bool = False
) -> None:
    with _STEPS_LOCK:
        stopped = _STEPS.get(attempt_id, {}).get("stopped", False)
    if stopped:
        return
    try:
        _post_json(
            f"{callback_url}/failure",
            token,
            {"reason": reason[:2000].replace(token, "[redacted]"), "needs_attention": needs_attention},
        )
    except Exception:  # the platform expires and blocks the uncertain attempt
        pass


def start_workflow_step(payload: dict) -> bool:
    """Start the step once per attempt; returns False when it is already running here."""
    attempt_id = str(UUID(str(payload.get("attempt_id", ""))))
    token = str(payload.get("token", ""))
    callback_url = str(payload.get("callback_url", "")).rstrip("/")
    if not token or not callback_url.startswith(("http://", "https://")):
        raise ValueError("invalid workflow step")
    with _STEPS_LOCK:
        if attempt_id in _STEPS:
            return False
        # Persist admission before starting any I/O. An uncertain/crashed dispatch never replays tools.
        with closing(_database()) as db:
            cursor = db.execute("INSERT OR IGNORE INTO workflow_step_receipts(attempt_id) VALUES (?)", (attempt_id,))
            db.commit()
            if cursor.rowcount == 0:
                return False
        _STEPS[attempt_id] = {"run_id": None, "stopped": False}
    threading.Thread(target=_run_workflow_step, args=(attempt_id, token, callback_url), daemon=True).start()
    return True


def stop_workflow_step(attempt_id: str) -> None:
    with _STEPS_LOCK:
        step = _STEPS.get(attempt_id)
        if step is None:
            return
        step["stopped"] = True
        run_id = step.get("run_id")
        session_id = step.get("session_id")
        turn = step.get("turn")
    if turn is not None:
        turn.end(RuntimeError("Agent session cancelled"))
    if run_id and session_id and RUNTIME_KIND == "hermes":
        _stop_hermes(run_id, session_id)


def _hermes_homes() -> list[Path]:
    """The Agent's home and each Bot's profile: they share one allowlist (bot-setup.py)."""
    profiles = HERMES_HOME / "profiles"
    bots = sorted(home for home in profiles.iterdir() if home.is_dir()) if profiles.is_dir() else []
    return [HERMES_HOME, *bots]


def _read_config(path: Path) -> dict:
    try:
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _read_sidecar(path: Path) -> list[str]:
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [entry for entry in loaded if isinstance(entry, str)] if isinstance(loaded, list) else []


def _replace_file(path: Path, text: str) -> None:
    staged = path.with_name(f"{path.name}.agentbarn-tmp")
    staged.write_text(text, encoding="utf-8")
    os.replace(staged, path)


def command_approvals() -> list[str]:
    """Every pattern the Agent or one of its Bots always allows, the sidecar standing in for a
    config.yaml that has none (manual mode)."""
    patterns: set[str] = set()
    with _APPROVALS_LOCK:
        for home in _hermes_homes():
            entries = _read_config(home / "config.yaml").get(_ALLOWLIST_KEY)
            if not isinstance(entries, list):
                entries = _read_sidecar(home / _ALLOWLIST_SIDECAR)
            patterns.update(entry for entry in entries if isinstance(entry, str))
    return sorted(patterns)


def revoke_command_approval(pattern: str) -> bool:
    """Remove the pattern from every home's config.yaml and sidecar. Hermes still holds it in
    memory until it restarts, which the caller arranges. True when it was held anywhere.

    The lock only orders this server's own reads and writes: a grant Hermes saves between
    a read here and its replace is lost, and asked for again the next time."""
    found = False
    with _APPROVALS_LOCK:
        for home in _hermes_homes():
            config_path = home / "config.yaml"
            config = _read_config(config_path)
            entries = config.get(_ALLOWLIST_KEY)
            if isinstance(entries, list) and pattern in entries:
                config[_ALLOWLIST_KEY] = [entry for entry in entries if entry != pattern]
                _replace_file(config_path, yaml.safe_dump(config, default_flow_style=False, sort_keys=False))
                found = True
            sidecar = home / _ALLOWLIST_SIDECAR
            saved = _read_sidecar(sidecar)
            if pattern in saved:
                _replace_file(sidecar, json.dumps([entry for entry in saved if entry != pattern]))
                found = True
    return found


# Schedules ---------------------------------------------------------------------
# The Agent's own native scheduled jobs: listed, paused, resumed and removed here so Agent
# Barn never edits a runtime's job store itself. Each trigger server answers for its own
# Agent only; a Bot's runs on the Bot's port.

SCHEDULES_PATH = "/agent-triggers/v1/schedules"
SKILLS_PATH = "/agent-triggers/v1/skills"
TOOLS_PATH = "/agent-triggers/v1/tools"
_SCHEDULE_PATH = re.compile(r"^/agent-triggers/v1/schedules/([A-Za-z0-9_-]{1,128})(?:/(pause|resume))?$")
_SCHEDULE_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
_EVERY = re.compile(r"every ([1-9][0-9]{0,4}[mhd])")
SCHEDULE_OUTPUT_PREVIEW = 500
SCHEDULE_RUN_HISTORY = 50
REMOVED_SCHEDULES_FILE = "REMOVED-SCHEDULES.md"
# Platform webhook one-shots are Agent Barn's own and never listed.
_PLATFORM_JOB_PREFIX = "agentbarn-hook-"
_SILENT_REPLIES = {"", "NO_REPLY", "[SILENT]", "(NO RESPONSE GENERATED)"}
# Hermes titles a failed run's output file `# Cron Job: <name> (FAILED)`. Only the title is read,
# since a reply may well contain its own `## Error` heading.
_HERMES_FAILED = re.compile(r"\A# Cron Job: .*\(FAILED\)[ \t]*$", re.MULTILINE)
_HERMES_BOT_URL = re.compile(r"/p/([0-9a-f-]{36})$")
_REMOVED_LOCK = threading.Lock()
OPENCLAW_OVERLAY_PATH = Path("/app/config/openclaw-config-overlay.json")
_OPENCLAW_UNCHECKED_KINDS = {"stream", "on-exit", "command"}


class ScheduleNotFoundError(LookupError):
    pass


class ScheduleConflictError(ValueError):
    pass


class ScheduleNeedsApprovalsOffError(ValueError):
    pass


def _useful(text: str | None) -> bool:
    """A reply that says nothing (a runtime's silent token, or no reply) is not useful output."""
    first_line = (text or "").strip().split("\n", 1)[0].strip()
    return first_line.upper() not in _SILENT_REPLIES


def _iso_from_ms(value: object) -> str | None:
    if not isinstance(value, int | float) or isinstance(value, bool):
        return None
    return datetime.fromtimestamp(value / 1000, UTC).isoformat()


def _hermes_bot_id() -> str | None:
    match = _HERMES_BOT_URL.search(RUNTIME_API_URL)
    return match.group(1) if match else None


def _schedule_workspace() -> Path:
    """Where the Agent's BOOT.md sits, which is where its seeds look for the removed list."""
    bot = _hermes_bot_id() if RUNTIME_KIND == "hermes" else None
    if bot:
        return HERMES_HOME / "profiles" / bot
    root = os.environ.get("ARTIFACT_UPLOAD_ROOTS", "").split(":")[0]
    return Path(root) if root else Path.cwd()


def removed_schedule_names() -> list[str]:
    try:
        text = (_schedule_workspace() / REMOVED_SCHEDULES_FILE).read_text(encoding="utf-8")
    except OSError:
        return []
    return [line[2:].strip() for line in text.splitlines() if line.startswith("- ") and line[2:].strip()]


def _record_removed(name: str) -> None:
    clean = " ".join(name.split())[:200]
    if not clean:
        return
    with _REMOVED_LOCK:
        names = removed_schedule_names()
        if clean in names:
            return
        names.append(clean)
        workspace = _schedule_workspace()
        workspace.mkdir(parents=True, exist_ok=True)
        _replace_file(
            workspace / REMOVED_SCHEDULES_FILE,
            "# Removed schedules\n\n"
            "Someone removed these scheduled jobs in Agent Barn. Do not create them again.\n\n"
            + "".join(f"- {entry}\n" for entry in names),
        )


def _hermes_runs(job_id: str) -> list[tuple[datetime, str | None]]:
    """Each kept run's time and reply, newest first. Hermes writes one file per run and keeps
    the newest 50; its `## Response` section is the reply (a script job's follows `---`)."""
    bot = _hermes_bot_id()
    home = HERMES_HOME / "profiles" / bot if bot else HERMES_HOME
    directory = home / "cron" / "output" / job_id
    try:
        files = [
            (path.stat().st_mtime, path) for path in directory.glob("*.md") if path.is_file() and not path.is_symlink()
        ]
    except OSError:
        return []
    runs = []
    for mtime, path in sorted(files, reverse=True)[:SCHEDULE_RUN_HISTORY]:
        try:
            with path.open(encoding="utf-8", errors="replace") as handle:
                text = handle.read(64 * 1024)
        except OSError:
            continue
        reply: str | None = ""
        if _HERMES_FAILED.search(text):
            runs.append((datetime.fromtimestamp(mtime, UTC), None))
            continue
        for marker in ("\n## Response\n", "\n---\n"):
            if marker in text:
                reply = text.split(marker, 1)[1].strip()
                break
        runs.append((datetime.fromtimestamp(mtime, UTC), reply))
    return runs


def _schedule_entry(
    job: dict,
    *,
    state: str,
    managed: bool,
    schedule: str,
    prompt: str | None,
    runs: list[tuple[datetime, str | None]],
    skills: list[str] | None = None,
    tools: list[str] | None = None,
    needs_approvals_off: bool = False,
    **times: object,
) -> dict:
    useful = next(((at, reply) for at, reply in runs if _useful(reply)), None)
    return {
        "id": str(job["id"]),
        "name": str(job.get("name") or job["id"]),
        "schedule": schedule,
        "state": state,
        "managed": managed,
        # The API keeps at most this much of a prompt an Agent wrote.
        "prompt": prompt[:20_000] if prompt else None,
        # Skills attached to a Hermes job; a tool limit on an OpenClaw job, None when it may use every tool.
        "skills": skills,
        "tools": tools,
        "needs_approvals_off": needs_approvals_off,
        **times,
        # A reply of None is a run that failed: neither useful nor silent.
        "runs": [{"at": at.isoformat(), "useful": _useful(reply), "failed": reply is None} for at, reply in runs],
        "last_output": (useful[1] or "")[:SCHEDULE_OUTPUT_PREVIEW] if useful else None,
        "last_output_at": useful[0].isoformat() if useful else None,
    }


def _hermes_own_jobs() -> list[dict]:
    jobs = _request_json("GET", "/api/jobs?include_disabled=true").get("jobs", [])
    return [
        job
        for job in (jobs if isinstance(jobs, list) else [])
        if isinstance(job, dict)
        and _SCHEDULE_ID.fullmatch(str(job.get("id", "")))
        and not str(job.get("name", "")).startswith(_PLATFORM_JOB_PREFIX)
    ]


def _hermes_prompt(job: dict) -> str | None:
    """What a job asks the Agent to do; a script-only job has none."""
    prompt = job.get("prompt")
    return prompt if isinstance(prompt, str) and prompt.strip() and not job.get("no_agent") else None


def _openclaw_prompt(job: dict) -> str | None:
    """An agent turn's message; other payloads (commands, heartbeats, reviews) have none."""
    payload = job.get("payload")
    if not isinstance(payload, dict) or payload.get("kind") != "agentTurn":
        return None
    message = payload.get("message")
    return message if isinstance(message, str) and message.strip() else None


def _hermes_finished(job: dict) -> bool:
    return str(job.get("state") or "") in ("completed", "error") and not job.get("enabled", True)


def _openclaw_tools(job: dict) -> list[str] | None:
    payload = job.get("payload")
    allowed = payload.get("toolsAllow") if isinstance(payload, dict) else None
    if not isinstance(allowed, list) or "*" in allowed:
        return None
    # OpenClaw stores any name; an over-long one is cut rather than failing the whole listing.
    return [str(name)[:100] for name in allowed]


def _names(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(name, str) and name for name in value)


def installed_skills() -> list[dict]:
    """The skills a Hermes job can attach: those installed for the Agent. OpenClaw jobs use the
    Agent's skills as they are, so it has none to attach."""
    if RUNTIME_KIND != "hermes":
        raise ScheduleConflictError("This agent's jobs use all of its skills")
    listed = _request_json("GET", "/v1/skills").get("data")
    return [
        {"name": item["name"], "description": item.get("description") or "", "category": item.get("category") or ""}
        for item in listed or []
        if isinstance(item, dict) and isinstance(item.get("name"), str)
    ]


_TOOL_ID = re.compile(r"[A-Za-z0-9._:-]{1,100}")


def _dicts(value: object) -> list[dict]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def installed_tools() -> list[dict]:
    """The tools an OpenClaw job can be limited to: the Agent's own tool catalog, plugins'
    included. Hermes fixes a job's tools when it is created, so it has none to offer."""
    if RUNTIME_KIND == "hermes":
        raise ScheduleConflictError("This agent's jobs keep the tools they were created with")
    _, _, agent = RUNTIME_MODEL.partition("/")
    catalog = _openclaw_gateway("tools.catalog", {} if agent in ("", "default") else {"agentId": agent})
    groups = _dicts(catalog.get("groups") if isinstance(catalog, dict) else None)
    return [
        {
            "name": tool["id"],
            # Plugins' and MCP servers' descriptions can run long; the API takes 2,000 characters.
            "description": str(tool.get("description") or "")[:2000],
            # A plugin's group is named after the plugin, so its tools are listed without one.
            "group": str(group.get("label") or "") if group.get("source") == "core" else "",
        }
        for group in groups
        for tool in _dicts(group.get("tools"))
        # An id the API would refuse is left out rather than failing the whole list.
        if isinstance(tool.get("id"), str) and _TOOL_ID.fullmatch(tool["id"])
    ]


def _hermes_schedules() -> list[dict]:
    entries = []
    for job in _hermes_own_jobs():
        if _hermes_finished(job):
            state = "finished"
        elif str(job.get("state") or "") == "paused" or not job.get("enabled", True):
            state = "paused"
        else:
            state = "active"
        entries.append(
            _schedule_entry(
                job,
                state=state,
                managed=False,
                schedule=str(job.get("schedule_display") or ""),
                prompt=_hermes_prompt(job),
                skills=[str(name) for name in job.get("skills") or [] if name],
                runs=_hermes_runs(str(job["id"])),
                last_run_at=job.get("last_run_at") or None,
                last_status=job.get("last_status") or None,
                next_run_at=job.get("next_run_at") or None,
            )
        )
    return entries


def _openclaw_schedule_text(schedule: Any) -> str:
    fields = schedule if isinstance(schedule, dict) else {}
    kind = fields.get("kind")
    if kind == "cron":
        expr = str(fields.get("expr") or "")
        return f"{expr} ({fields['tz']})" if fields.get("tz") else expr
    every = fields.get("everyMs")
    if kind == "every" and isinstance(every, int):
        minutes = every // 60_000
        for unit, size in (("d", 1440), ("h", 60)):
            if minutes and minutes % size == 0:
                return f"every {minutes // size}{unit}"
        return f"every {minutes}m" if minutes else f"every {every // 1000}s"
    if kind == "at":
        return f"once at {fields['at']}" if fields.get("at") else "once"
    return str(kind or "")


def _openclaw_owns(job: dict) -> bool:
    """A pod without Bots owns every job; with Bots, a job with no agent runs as `main`."""
    _, _, agent = RUNTIME_MODEL.partition("/")
    if agent in ("", "default"):
        return True
    return str(job.get("agentId") or "main") == agent


def _openclaw_needs_approvals_off(job: dict) -> bool:
    """Whether the job runs a command OpenClaw never shows the approvals plugin, for an Agent that uses it."""
    kinds = {part.get("kind") for part in (job.get("schedule"), job.get("payload")) if isinstance(part, dict)}
    if not kinds & _OPENCLAW_UNCHECKED_KINDS:
        return False
    try:
        plugins = json.loads(OPENCLAW_OVERLAY_PATH.read_text(encoding="utf-8"))["plugins"]["entries"]
    except (OSError, ValueError, KeyError, TypeError):
        return False
    approvals = plugins.get("agentbarn-approvals")
    if approvals is None:
        return False
    return approvals["config"]["modes"].get(str(job.get("agentId") or "main")) != "off"


def _openclaw_own_jobs() -> list[dict]:
    return [
        job
        for job in _openclaw_jobs(_openclaw_json(["list", "--all"]))
        if _SCHEDULE_ID.fullmatch(str(job.get("id", "")))
        and not str(job.get("name", "")).startswith(_PLATFORM_JOB_PREFIX)
        and _openclaw_owns(job)
    ]


def _openclaw_runs(job_id: str, last_run_ms: object) -> list[tuple[datetime, str | None]]:
    """A job's run history only changes when it runs, so it is read once per run: a job that has
    never run has none, and a cached one holds until the job's last run time moves on."""
    if not isinstance(last_run_ms, int) or isinstance(last_run_ms, bool):
        return []
    cached = _OPENCLAW_RUNS_CACHE.get(job_id)
    if cached is not None and cached[0] == last_run_ms:
        return cached[1]
    try:
        payload = _openclaw_json(["runs", "--id", job_id, "--limit", str(SCHEDULE_RUN_HISTORY)])
    except DispatchError:
        return []
    entries = payload.get("entries") if isinstance(payload, dict) else None
    runs = []
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict):
            continue
        at = _iso_from_ms(entry.get("runAtMs") or entry.get("ts"))
        if at is None:
            continue
        status = entry.get("status")
        reply = str(entry.get("summary") or "") if status == "ok" else None if status == "error" else ""
        runs.append((datetime.fromisoformat(at), reply))
    runs.sort(key=lambda run: run[0], reverse=True)
    if runs and runs[0][0] >= datetime.fromtimestamp(last_run_ms / 1000, UTC):
        _OPENCLAW_RUNS_CACHE[job_id] = (last_run_ms, runs)
    return runs


def _openclaw_schedules() -> list[dict]:
    entries = []
    for job in _openclaw_own_jobs():
        stored = job.get("state")
        state: dict[str, Any] = stored if isinstance(stored, dict) else {}
        runs = _openclaw_runs(str(job["id"]), state.get("lastRunAtMs"))
        entries.append(
            _schedule_entry(
                job,
                state="active" if job.get("enabled", True) else "paused",
                managed=bool(job.get("declarationKey")),
                schedule=_openclaw_schedule_text(job.get("schedule")),
                prompt=_openclaw_prompt(job),
                tools=_openclaw_tools(job),
                needs_approvals_off=_openclaw_needs_approvals_off(job),
                runs=runs,
                last_run_at=_iso_from_ms(state.get("lastRunAtMs")),
                last_status=state.get("lastRunStatus") or None,
                next_run_at=_iso_from_ms(state.get("nextRunAtMs")),
            )
        )
    return entries


def list_schedules() -> list[dict]:
    if RUNTIME_KIND == "hermes":
        return _hermes_schedules()
    if RUNTIME_KIND == "openclaw":
        return _openclaw_schedules()
    raise DispatchError("Unsupported Agent runtime")


def _own_changeable_job(job_id: str) -> dict:
    if RUNTIME_KIND == "hermes":
        jobs = _hermes_own_jobs()
    elif RUNTIME_KIND == "openclaw":
        jobs = _openclaw_own_jobs()
    else:
        raise DispatchError("Unsupported Agent runtime")
    job = next((item for item in jobs if str(item.get("id")) == job_id), None)
    if job is None:
        raise ScheduleNotFoundError(job_id)
    if job.get("declarationKey"):
        raise ScheduleConflictError("The runtime manages this job from its configuration")
    return job


def edit_schedule(
    job_id: str,
    *,
    schedule: str | None,
    prompt: str | None,
    timezone: str | None = None,
    skills: list[str] | None = None,
    tools: list[str] | str | None = None,
) -> None:
    """Change one of the Agent's own jobs: its timing (`every <n>m|h|d` or a five-field cron
    expression) and what it asks the Agent to do. Any may be None to leave it as it is.
    `timezone` (an IANA name) is the zone a cron schedule runs in, which only OpenClaw keeps per job.
    `skills` are attached to a Hermes job; `tools` limits an OpenClaw job to these tool names, or
    "all" gives it every tool again. Each runtime keeps only its own one per job."""
    if schedule is not None and not (_EVERY.fullmatch(schedule) or len(schedule.split()) == 5):
        raise ValueError("A schedule is `every <n>m|h|d` or a five-field cron expression")
    if timezone is not None and (schedule is None or _EVERY.fullmatch(schedule)):
        raise ValueError("A timezone goes with a cron schedule")
    job = _own_changeable_job(job_id)
    if timezone is not None and RUNTIME_KIND == "hermes":
        # Hermes runs every job on the Agent's own clock.
        raise ScheduleConflictError("This agent's schedules run on its own clock")
    if skills is not None and RUNTIME_KIND != "hermes":
        raise ScheduleConflictError("This agent's jobs use all of its skills")
    if tools is not None and RUNTIME_KIND == "hermes":
        # Hermes fixes a job's tools when the job is created.
        raise ScheduleConflictError("This agent's jobs keep the tools they were created with")
    if tools is not None and tools != "all" and not (isinstance(tools, list) and tools):
        raise ValueError("Give tool names, or all")
    runs_prompt = (_hermes_prompt(job) if RUNTIME_KIND == "hermes" else _openclaw_prompt(job)) is not None
    if not runs_prompt and (prompt is not None or skills is not None or tools is not None):
        raise ScheduleConflictError("This job does not run a prompt")
    if RUNTIME_KIND == "hermes":
        if skills is not None:
            # Only newly attached skills are checked: one the job already has may since have been removed.
            unknown = set(skills) - set(job.get("skills") or []) - {item["name"] for item in installed_skills()}
            if unknown:
                raise ValueError(f"This agent has no skill named {', '.join(sorted(unknown))}")
        # Hermes parses both schedule forms itself and works out the next run.
        changes = {
            key: value
            for key, value in (("schedule", schedule), ("prompt", prompt), ("skills", skills))
            if value is not None
        }
        _request_json("PATCH", f"/api/jobs/{job_id}", changes)
        return
    arguments = ["edit", job_id]
    if schedule is not None:
        every = _EVERY.fullmatch(schedule)
        if every:
            arguments += ["--every", every.group(1)]
        else:
            arguments += ["--cron", schedule]
            # Without --tz OpenClaw drops the job's timezone and runs it on the Gateway's clock.
            stored = job.get("schedule")
            zone = timezone or (stored.get("tz") if isinstance(stored, dict) else None)
            if isinstance(zone, str) and zone:
                arguments += ["--tz", zone]
    if prompt is not None:
        arguments += ["--message", prompt]
    if tools == "all":
        arguments += ["--clear-tools"]
    elif tools is not None:
        # OpenClaw stores any name, so newly named tools are checked against the Agent's catalog;
        # one the job already has may since have gone.
        known = set(_openclaw_tools(job) or []) | {tool["name"] for tool in installed_tools()}
        unknown = set(tools) - known
        if unknown:
            raise ValueError(f"This agent has no tool named {', '.join(sorted(unknown))}")
        arguments += ["--tools", ",".join(tools)]
    _openclaw_json(arguments)


def change_schedule(job_id: str, action: str) -> None:
    """Pause, resume or remove one of the Agent's own jobs. A removed job's name is recorded so
    the Agent's startup checklist does not create it again."""
    job = _own_changeable_job(job_id)
    if RUNTIME_KIND == "hermes" and action == "resume" and _hermes_finished(job):
        raise ScheduleConflictError("This job has finished and cannot run again")
    if RUNTIME_KIND == "openclaw" and action == "resume" and _openclaw_needs_approvals_off(job):
        raise ScheduleNeedsApprovalsOffError("This job runs a command without a check")
    if action == "remove":
        # Recorded first: a job deleted without its name on the list would be created again by
        # the Agent's startup checklist. A name listed for a job still there is harmless.
        try:
            _record_removed(str(job.get("name") or ""))
        except OSError as exc:
            raise DispatchError("Could not record the removed schedule") from exc
    if RUNTIME_KIND == "hermes":
        if action == "remove":
            _request_json("DELETE", f"/api/jobs/{job_id}")
        else:
            _request_json("POST", f"/api/jobs/{job_id}/{action}")
    else:
        _openclaw_json([{"pause": "disable", "resume": "enable", "remove": "rm"}[action], job_id])


def _keeps_command_approvals() -> bool:
    return RUNTIME_KIND == "hermes" and yaml is not None


class TriggerHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path in (SKILLS_PATH, TOOLS_PATH):
            if not self._authorized():
                self._respond(401, {"error": "unauthorized"})
                return
            key = "skills" if self.path == SKILLS_PATH else "tools"
            try:
                self._respond(200, {key: installed_skills() if key == "skills" else installed_tools()})
            except ScheduleConflictError:
                # This runtime's jobs take none. A 404 means a trigger server too old to list them.
                self._respond(200, {key: []})
            except (DispatchError, RuntimeRejectedError, ValueError) as exc:
                self._respond(503, {"error": str(exc)})
            return
        if self.path == SCHEDULES_PATH:
            if not self._authorized():
                self._respond(401, {"error": "unauthorized"})
                return
            try:
                self._respond(200, {"schedules": list_schedules()})
            except (DispatchError, ValueError) as exc:
                self._respond(503, {"error": str(exc)})
            return
        if self.path != COMMAND_APPROVALS_PATH or not _keeps_command_approvals():
            self._respond(404, {"error": "not found"})
            return
        if not self._authorized():
            self._respond(401, {"error": "unauthorized"})
            return
        self._respond(200, {"patterns": command_approvals()})

    def do_DELETE(self) -> None:
        match = _SCHEDULE_PATH.match(self.path)
        if not match or match.group(2):
            self._respond(404, {"error": "not found"})
            return
        self._change_schedule(match.group(1), "remove")

    def do_PATCH(self) -> None:
        match = _SCHEDULE_PATH.match(self.path)
        if not match or match.group(2):
            self._respond(404, {"error": "not found"})
            return
        if not self._authorized():
            self._respond(401, {"error": "unauthorized"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length)) if 0 < length <= MAX_BODY_BYTES else None
        except (ValueError, OSError):
            body = None
        body = body if isinstance(body, dict) else {}
        fields = {key: body.get(key) for key in ("schedule", "prompt", "timezone")}
        skills, tools = body.get("skills"), body.get("tools")
        if (
            all(body.get(key) is None for key in ("schedule", "prompt", "skills", "tools"))
            or not all(value is None or (isinstance(value, str) and value.strip()) for value in fields.values())
            or not (skills is None or _names(skills))
            or not (tools is None or tools == "all" or _names(tools))
        ):
            self._respond(400, {"error": "give a schedule, prompt, skills or tools"})
            return
        try:
            edit_schedule(
                match.group(1),
                schedule=fields["schedule"],
                prompt=fields["prompt"],
                timezone=fields["timezone"],
                skills=skills,
                tools=tools,
            )
        except ScheduleNotFoundError:
            self._respond(404, {"error": "not found"})
            return
        except ScheduleConflictError as exc:
            self._respond(409, {"error": str(exc)})
            return
        except RuntimeRejectedError as exc:
            self._respond(422, {"error": str(exc)})
            return
        except ValueError as exc:
            self._respond(400, {"error": str(exc)})
            return
        except DispatchError as exc:
            self._respond(503, {"error": str(exc)})
            return
        self.send_response(204)
        self.end_headers()

    def _change_schedule(self, job_id: str, action: str) -> None:
        if not self._authorized():
            self._respond(401, {"error": "unauthorized"})
            return
        try:
            change_schedule(job_id, action)
        except ScheduleNotFoundError:
            self._respond(404, {"error": "not found"})
            return
        except ScheduleNeedsApprovalsOffError as exc:
            self._respond(423, {"error": str(exc)})
            return
        except ScheduleConflictError as exc:
            self._respond(409, {"error": str(exc)})
            return
        except (DispatchError, ValueError) as exc:
            self._respond(503, {"error": str(exc)})
            return
        self.send_response(204)
        self.end_headers()

    def do_POST(self) -> None:
        schedule = _SCHEDULE_PATH.match(self.path)
        if schedule and schedule.group(2):
            self._change_schedule(schedule.group(1), schedule.group(2))
            return
        if self.path == STEP_APPROVALS_PATH and RUNTIME_KIND == "openclaw":
            self._step_approval()
            return
        stop = _STEP_PATH.match(self.path)
        if self.path == COMMAND_APPROVALS_REVOKE_PATH and _keeps_command_approvals():
            if not self._authorized():
                self._respond(401, {"error": "unauthorized"})
                return
            self._revoke_command_approval()
            return
        if self.path not in ("/agent-triggers/v1/invocations", WORKFLOW_STEPS_PATH) and not stop:
            self._respond(404, {"error": "not found"})
            return
        if not self._authorized():
            self._respond(401, {"error": "unauthorized"})
            return
        if stop:
            stop_workflow_step(stop.group(1))
            self._respond(202, {})
            return
        if self.path == WORKFLOW_STEPS_PATH:
            self._workflow_step()
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0 or length > MAX_BODY_BYTES:
            self._respond(413, {"error": "invalid body size"})
            return
        idempotency_key = self.headers.get("Idempotency-Key", "").strip()
        try:
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict):
                raise TypeError("body must be an object")
            invocation_id = str(UUID(str(payload.get("invocation_id", ""))))
            generation = int(payload.get("dispatch_generation", 0))
            prompt = str(payload.get("prompt", "")).strip()
            # null means "No channel post"; an absent field is still invalid.
            platform = payload.get("delivery_platform", "")
            if platform is not None:
                platform = str(platform)
            if (
                generation < 1
                or not prompt
                or len(prompt) > 5_000
                or (platform is not None and platform not in PLATFORMS)
            ):
                raise ValueError("invalid trigger")
            expected_key = f"{invocation_id}:{generation}"
            if not idempotency_key or not hmac.compare_digest(idempotency_key, expected_key):
                raise ValueError("invalid idempotency key")
            native_job_id = dispatch(
                idempotency_key,
                {
                    "invocation_id": invocation_id,
                    "dispatch_generation": generation,
                    "prompt": prompt,
                    "delivery_platform": platform,
                },
            )
        except (TypeError, ValueError) as exc:
            self._respond(409 if isinstance(exc, ConflictError) else 400, {"error": str(exc)})
            return
        except DispatchError as exc:
            self._respond(503, {"error": str(exc)})
            return
        self._respond(202, {"native_job_id": native_job_id})

    def _authorized(self) -> bool:
        authorization = self.headers.get("Authorization", "")
        return bool(TRIGGER_KEY) and hmac.compare_digest(authorization, f"Bearer {TRIGGER_KEY}")

    def _revoke_command_approval(self) -> None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0 or length > MAX_BODY_BYTES:
            self._respond(413, {"error": "invalid body size"})
            return
        try:
            payload = json.loads(self.rfile.read(length))
            pattern = payload.get("pattern") if isinstance(payload, dict) else None
            if not isinstance(pattern, str) or not pattern or len(pattern) > _MAX_PATTERN_LENGTH:
                raise ValueError("invalid pattern")
        except ValueError as exc:
            self._respond(400, {"error": str(exc)})
            return
        if not revoke_command_approval(pattern):
            self._respond(404, {"error": "not found"})
            return
        self.send_response(204)
        self.end_headers()

    def _step_approval(self) -> None:
        """The approvals plugin asks here from inside the pod, with the key it shares with this server."""
        authorization = self.headers.get("Authorization", "")
        if not RUNTIME_API_KEY or not hmac.compare_digest(authorization, f"Bearer {RUNTIME_API_KEY}"):
            self._respond(401, {"error": "unauthorized"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= _APPROVAL_BODY_LIMIT:
                raise ValueError("invalid body size")
            question = _step_question(json.loads(self.rfile.read(length)))
        except (TypeError, ValueError) as exc:
            self._respond(400, {"error": str(exc)})
            return
        answer_step_question(question, self._respond)

    def _workflow_step(self) -> None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0 or length > MAX_BODY_BYTES:
            self._respond(413, {"error": "invalid body size"})
            return
        try:
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict):
                raise TypeError("body must be an object")
            started = start_workflow_step(payload)
        except (TypeError, ValueError) as exc:
            self._respond(400, {"error": str(exc)})
            return
        self._respond(202 if started else 409, {})

    def log_message(self, format: str, *args: object) -> None:
        return

    def _respond(self, status: int, body: dict) -> None:
        encoded = json.dumps(body, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)


def _clean_workflow_directories() -> None:
    root = os.environ.get("ARTIFACT_UPLOAD_ROOTS", "").split(":")[0]
    if not root:
        return
    workspace = Path(root)
    if not workspace.is_dir():
        return
    for item in workspace.glob(".workflow-files-*"):
        if item.is_dir() and not item.is_symlink():
            try:
                shutil.rmtree(item)
            except OSError as error:
                _LOGGER.warning("Could not clean abandoned workflow directory %s: %s", item, error)


if __name__ == "__main__":
    _clean_workflow_directories()
    ThreadingHTTPServer(("0.0.0.0", PORT), TriggerHandler).serve_forever()
