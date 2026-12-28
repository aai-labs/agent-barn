"""Bridge the Agent Barn Communications protocol to a local runtime HTTP API."""

from __future__ import annotations

import contextlib
import functools
import hashlib
import http.client
import json
import os
import re
import select
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable

COMMUNICATIONS_URL = os.environ["COMMUNICATIONS_URL"].rstrip("/")
COMMUNICATIONS_API_KEY = os.environ["COMMUNICATIONS_API_KEY"]
COMMUNICATIONS_PROTOCOL_VERSION = os.environ.get("COMMUNICATIONS_PROTOCOL_VERSION", "2")
AGENT_ID = os.environ["AGENT_ID"]
RUNTIME_API_URL = os.environ["RUNTIME_API_URL"].rstrip("/")
RUNTIME_API_KEY = os.environ["RUNTIME_API_KEY"]
RUNTIME_MODEL = os.environ["RUNTIME_MODEL"]
RUNTIME_SESSION_PREFIX = os.environ.get("RUNTIME_SESSION_PREFIX", "")
# "hermes" drives the async /v1/runs API below; anything else keeps the original
# blocking /v1/chat/completions call. Only Hermes exposes the run/event/approval API:
# an OpenClaw plugin asks for approval through this adapter's local listener instead.
RUNTIME_KIND = os.environ.get("RUNTIME_KIND", "openclaw")
VERBOSE_MODE = os.environ.get("VERBOSE_MODE", "false").lower() == "true"
MANUAL_APPROVAL = os.environ.get("APPROVAL_MODE", "").lower() == "manual"
CLAIM_SAFETY_POLL_INTERVAL_SECONDS = 5
PENDING_CANCEL_TTL_SECONDS = 900
MAX_PENDING_CANCEL_REQUESTS = 1_024

# Runs currently waiting on a human approval, keyed by session. Process-local:
# lost on a pod restart, same as an in-flight blocking call is today.
_PENDING_APPROVALS_LOCK = threading.Lock()
_PENDING_APPROVALS: dict[str, dict] = {}

# The thread currently draining a run for a session, if any. Prevents a
# reclaimed delivery (lease expired while a run is still genuinely in
# progress) from starting a second concurrent run against the same session.
_ACTIVE_RUNS_LOCK = threading.Lock()
_ACTIVE_RUNS: dict[str, ActiveRun] = {}
_CLAIM_WAKE = threading.Event()

_LIVE_EVENTS = None

# Communications control-plane calls (claim, reply, complete, renew) and the
# runtime's own run/approval endpoints all answer immediately, so a peer that
# stops responding must surface as an error the surrounding retry loop can act
# on. It cannot be left to block: the delivery worker claims inside this call,
# so a long stall there stops claiming entirely and logs nothing at all --
# indistinguishable from an idle queue.
_REQUEST_TIMEOUT_SECONDS = 30
# The one exception: OpenClaw's blocking turn holds the connection open for the
# whole model response.
_RUNTIME_TURN_TIMEOUT_SECONDS = 900

_LEASE_HEARTBEAT_SECONDS = 60
_LEASE_SECONDS = 120
_PROGRESS_RELAY_MIN_SECONDS = 3
_LIVE_TEXT_MIN_SECONDS = 0.5
_LIVE_TEXT_MAX_CHARS = 100_000
_LIVE_STATUS_MAX_CHARS = 200
_LIVE_PORT = int(os.environ.get("AGENTBARN_LIVE_PORT", "8083"))

_APPROVAL_COMMAND_MAX_CHARS = 2_500
_APPROVAL_CHOICES = frozenset({"once", "session", "always", "deny"})
_APPROVAL_CHOICE_ALIASES = {"approve": "once", "approved": "once", "allow": "once"}
_MANUAL_APPROVAL_CHOICES = ("once", "deny")
_OPENCLAW_CHOICE_LABELS = {"once": "Allow once", "session": "Allow for this conversation", "deny": "Deny"}
_OPENCLAW_ANSWERS = {"once": "approve", "session": "allow for this conversation", "deny": "deny"}
_OPENCLAW_APPROVAL_MAX_SECONDS = 300
_APPROVAL_POLL_SECONDS = 0.5
_APPROVAL_METADATA_KEY = "approval_id"
_INTERRUPTED_CODE = "AGENT_INTERRUPTED"
_EMPTY_REPLY_CODE = "EMPTY_REPLY"
_OPENCLAW_EMPTY_REPLY = "No response from OpenClaw."
_INTERRUPTED_TURNS_DIR = os.environ.get("AGENTBARN_INTERRUPTED_TURNS_DIR", "/tmp/agentbarn-interrupted-turns")
_RUNTIME_GONE = (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, http.client.IncompleteRead)
_RETRY_SECONDS = 2
_CANCELLED_COMPLETION = {
    "succeeded": False,
    "error_code": "CANCELLED",
    "error_message": "Cancelled by user",
}


class ActiveRun:
    def __init__(self, delivery_id: str, thread: threading.Thread) -> None:
        self.delivery_id = delivery_id
        self.thread = thread

    def is_alive(self) -> bool:
        return self.thread.is_alive()

    def join(self, timeout: float | None = None) -> None:
        self.thread.join(timeout)


class _TurnCancelled(Exception):
    pass


class _AgentInterruptedError(RuntimeError):
    pass


class _EmptyReplyError(RuntimeError):
    pass


class _ModelRefusedError(RuntimeError):
    def __init__(self, code: str, notice: str) -> None:
        super().__init__(notice)
        self.code = code


class _NotSentError(RuntimeError):
    pass


class InFlightTurn:
    def __init__(self, cancel_requested: bool) -> None:
        self.cancel_requested = cancel_requested
        self.abort: Callable[[], None] | None = None
        self.aborting = False
        self.aborted = False
        self.lease_deadline = time.monotonic() + _LEASE_SECONDS
        self.renew_now = threading.Event()
        self.waited_seconds = 0.0
        self.waiting_since: float | None = None


class InFlightDeliveries:
    """Turns this adapter is running, so a cancel can stop the runtime's work for one."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._turns: dict[str, InFlightTurn] = {}
        self._pending_cancel_requests: dict[str, float] = {}

    def begin(self, delivery_id: str) -> None:
        with self._lock:
            self._prune_pending_cancels(time.monotonic())
            cancel_requested = self._pending_cancel_requests.pop(delivery_id, None) is not None
            self._turns[delivery_id] = InFlightTurn(cancel_requested)

    def set_abort(self, delivery_id: str, abort: Callable[[], None]) -> bool:
        """Record how to stop the turn's runtime work; True when a cancel already arrived and it should run now."""
        with self._lock:
            turn = self._turns.get(delivery_id)
            if turn is None:
                return False
            turn.abort = abort
            if not turn.cancel_requested or turn.aborting:
                return False
            turn.aborting = True
            return True

    def abort_finished(self, delivery_id: str, *, succeeded: bool) -> None:
        with self._lock:
            turn = self._turns.get(delivery_id)
            if turn is not None:
                turn.aborting = False
                turn.aborted = turn.aborted or succeeded

    def clear(self, delivery_id: str) -> None:
        with self._lock:
            turn = self._turns.pop(delivery_id, None)
            self._pending_cancel_requests.pop(delivery_id, None)
        if turn is not None:
            turn.renew_now.set()

    def lease_renewed(self, delivery_id: str, requested_at: float) -> None:
        """The claim was extended by a renewal sent at `requested_at`, so the server's lease lasts at least that long."""
        with self._lock:
            turn = self._turns.get(delivery_id)
            if turn is not None:
                turn.lease_deadline = max(turn.lease_deadline, requested_at + _LEASE_SECONDS)

    def lease_remaining(self, delivery_id: str) -> float | None:
        with self._lock:
            turn = self._turns.get(delivery_id)
            return turn.lease_deadline - time.monotonic() if turn is not None else None

    def wait_started(self, delivery_id: str) -> None:
        with self._lock:
            turn = self._turns.get(delivery_id)
            if turn is not None:
                turn.waiting_since = time.monotonic()

    def wait_ended(self, delivery_id: str) -> None:
        with self._lock:
            turn = self._turns.get(delivery_id)
            if turn is not None and turn.waiting_since is not None:
                turn.waited_seconds += time.monotonic() - turn.waiting_since
                turn.waiting_since = None

    def waited(self, delivery_id: str) -> float:
        """Seconds this turn has spent waiting for a person, up to now."""
        with self._lock:
            turn = self._turns.get(delivery_id)
            if turn is None:
                return 0.0
            waiting = time.monotonic() - turn.waiting_since if turn.waiting_since is not None else 0.0
            return turn.waited_seconds + waiting

    def renew_signal(self, delivery_id: str) -> threading.Event | None:
        with self._lock:
            turn = self._turns.get(delivery_id)
            return turn.renew_now if turn is not None else None

    def renew_all_now(self) -> None:
        with self._lock:
            for turn in self._turns.values():
                turn.renew_now.set()

    def request_cancel(self, delivery_id: str) -> Callable[[], None] | None:
        """Mark the turn cancelled and return its abort, if one is recorded yet."""
        with self._lock:
            turn = self._turns.get(delivery_id)
            if turn is None:
                now = time.monotonic()
                self._prune_pending_cancels(now)
                self._pending_cancel_requests[delivery_id] = now
                if len(self._pending_cancel_requests) > MAX_PENDING_CANCEL_REQUESTS:
                    oldest_delivery_id = min(self._pending_cancel_requests.items(), key=lambda item: item[1])[0]
                    del self._pending_cancel_requests[oldest_delivery_id]
                return None
            turn.cancel_requested = True
            if turn.abort is None or turn.aborting or turn.aborted:
                return None
            turn.aborting = True
            return turn.abort

    def is_cancel_requested(self, delivery_id: str) -> bool:
        with self._lock:
            turn = self._turns.get(delivery_id)
            return turn is not None and turn.cancel_requested

    def _prune_pending_cancels(self, now: float) -> None:
        cutoff = now - PENDING_CANCEL_TTL_SECONDS
        for delivery_id, requested_at in list(self._pending_cancel_requests.items()):
            if requested_at < cutoff:
                del self._pending_cancel_requests[delivery_id]


IN_FLIGHT = InFlightDeliveries()


def http_request(
    method: str,
    url: str,
    *,
    headers: dict[str, str],
    payload: dict | None = None,
    timeout: float = _REQUEST_TIMEOUT_SECONDS,
):
    body = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, method=method, headers=headers, data=body)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            if response.status == 204:
                return None
            return json.loads(response.read())
    except urllib.error.HTTPError as exc:
        if exc.code == 204:
            return None
        detail = exc.read().decode(errors="replace")[:500]
        raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc


def communications_headers() -> dict[str, str]:
    return {
        "Authorization": f"Bearer {COMMUNICATIONS_API_KEY}",
        "X-AgentBarn-Communications-Version": COMMUNICATIONS_PROTOCOL_VERSION,
        "Content-Type": "application/json",
    }


def runtime_headers(session_key: str, idempotency_key: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {RUNTIME_API_KEY}",
        "Content-Type": "application/json",
        "X-OpenClaw-Session-Key": session_key,
        "X-Hermes-Session-Key": session_key,
        "Idempotency-Key": idempotency_key,
    }


def session_key_for(delivery: dict) -> str:
    envelope = delivery["envelope"]
    return (
        f"{RUNTIME_SESSION_PREFIX}connection:{delivery['connection_id']}:"
        f"{envelope['location']['id']}:{envelope['location'].get('thread_id') or 'root'}"
    )


def request_local_cancel(delivery_id: str) -> None:
    abort = IN_FLIGHT.request_cancel(delivery_id)
    if abort is not None:
        threading.Thread(target=_run_abort, args=(delivery_id, abort), daemon=True).start()


def _run_abort(delivery_id: str, abort: Callable[[], None]) -> None:
    try:
        abort()
    except Exception as exc:
        print(f"[communications-adapter] stopping delivery {delivery_id} failed: {exc}", flush=True)
        IN_FLIGHT.abort_finished(delivery_id, succeeded=False)
        return
    IN_FLIGHT.abort_finished(delivery_id, succeeded=True)


def runtime_turn_request(
    url: str,
    *,
    headers: dict[str, str],
    payload: dict,
    timeout: float,
    on_connected: Callable[[http.client.HTTPConnection], None],
    waited: Callable[[], float],
) -> dict:
    """A blocking runtime call whose connection is handed out first, so a cancel can close it.

    `waited` is the time spent waiting for a person, which does not count towards `timeout`."""
    parts = urllib.parse.urlsplit(url)
    connection_class = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    connection = connection_class(parts.netloc, timeout=timeout)
    try:
        connection.connect()
        on_connected(connection)
        connection.request("POST", parts.path, body=json.dumps(payload).encode(), headers=headers)
        started = time.monotonic()
        while not select.select([connection.sock], [], [], _APPROVAL_POLL_SECONDS)[0]:
            if time.monotonic() - started - waited() >= timeout:
                raise TimeoutError("timed out")
        response = connection.getresponse()
        body = response.read()
        if response.status >= 400:
            raise RuntimeError(f"HTTP {response.status}: {body.decode(errors='replace')[:500]}")
        return json.loads(body)
    finally:
        connection.close()


def _disconnect(connection: http.client.HTTPConnection) -> None:
    if connection.sock is not None:
        connection.sock.shutdown(socket.SHUT_RDWR)


def _stop_hermes_run(run_id: str, session_key: str, delivery_id: str) -> None:
    http_request(
        "POST",
        f"{RUNTIME_API_URL}/v1/runs/{run_id}/stop",
        headers=runtime_headers(session_key, f"{delivery_id}:stop"),
    )


def post_reply(delivery_id: str, text: str, *, suffix: str = "", approval: dict | None = None) -> None:
    idempotency_key = f"{delivery_id}:{suffix}" if suffix else delivery_id
    payload = {"idempotency_key": idempotency_key, "text": text}
    if approval is not None:
        payload["approval"] = approval
    http_request(
        "POST",
        f"{COMMUNICATIONS_URL}/agents/{AGENT_ID}/deliveries/{delivery_id}/replies",
        headers=communications_headers(),
        payload=payload,
    )


# Hermes binds a /v1/runs turn's tools to the run id, not to the conversation. Tools that act for
# the person in the conversation (agentbarn-workflow) look the conversation up here by run id.
# The file names the conversation only; it holds no credential.
_RUN_SESSIONS_DIR = os.environ.get("AGENTBARN_RUN_SESSIONS_DIR", "/tmp/agentbarn-run-sessions")
_RUN_ID = re.compile(r"[A-Za-z0-9_.-]{1,128}")


def _remember_run_session(run_id: object, session_key: str) -> None:
    if not isinstance(run_id, str) or not _RUN_ID.fullmatch(run_id):
        return
    try:
        os.makedirs(_RUN_SESSIONS_DIR, mode=0o700, exist_ok=True)
        path = os.path.join(_RUN_SESSIONS_DIR, run_id)
        with open(f"{path}.tmp", "w", encoding="utf-8") as stream:
            stream.write(session_key)
        os.replace(f"{path}.tmp", path)
    except OSError as exc:
        print(f"[communications-adapter] could not record run {run_id}: {exc}", flush=True)


def _forget_run_session(run_id: object) -> None:
    if isinstance(run_id, str) and _RUN_ID.fullmatch(run_id):
        try:
            os.remove(os.path.join(_RUN_SESSIONS_DIR, run_id))
        except OSError:
            pass


# Written by this container's LLM proxy when it refuses a model call for a reason the
# runtime will not report faithfully (see healthz-server). Read when a turn fails, so
# the person chatting is told the actual reason rather than the runtime's version.
_LLM_ERROR_MARKER = os.environ.get("AGENTBARN_LLM_ERROR_MARKER", "/tmp/agentbarn-llm-terminal-error.json")
if os.environ.get("GATEWAY_MULTIPLEX_PROFILES") == "1":
    _LLM_ERROR_MARKER += "." + hashlib.sha256(os.environ.get("OPENAI_API_KEY", "").encode()).hexdigest()[:16]
elif os.environ.get("RUNTIME_SESSION_PREFIX"):
    _LLM_ERROR_MARKER += "." + hashlib.sha256(os.environ.get("LITELLM_API_KEY", "").encode()).hexdigest()[:16]
_TURN_STARTED: dict[str, float] = {}
_OVERLAPPED_TURNS: set[str] = set()
_TURNS_LOCK = threading.Lock()


def _mark_turn_started(delivery_id: str) -> None:
    with _TURNS_LOCK:
        if _TURN_STARTED:
            _OVERLAPPED_TURNS.update(_TURN_STARTED)
            _OVERLAPPED_TURNS.add(delivery_id)
        _TURN_STARTED[delivery_id] = time.time()


def _mark_turn_ended(delivery_id: str) -> None:
    with _TURNS_LOCK:
        _TURN_STARTED.pop(delivery_id, None)
        _OVERLAPPED_TURNS.discard(delivery_id)


def _terminal_llm_error(delivery_id: str) -> str | None:
    """The code the proxy recorded during this delivery's turn, if any. A record from
    before the turn began belongs to an earlier one and is ignored. The record does not
    say which turn made the call, so a turn that overlapped another ignores it and keeps
    its own reply or error."""
    with _TURNS_LOCK:
        started = _TURN_STARTED.get(delivery_id)
        if started is None or delivery_id in _OVERLAPPED_TURNS:
            return None
    return _code_since(_llm_error_record(), started)


def _llm_error_record() -> dict:
    try:
        with open(_LLM_ERROR_MARKER) as handle:
            recorded = json.load(handle)
    except (OSError, ValueError):
        return {}
    return recorded if isinstance(recorded, dict) else {}


def _code_since(entry: dict, started: float) -> str | None:
    try:
        recorded_at = float(entry.get("at") or 0)
    except (TypeError, ValueError):
        # Anything the file can hold must leave the turn's own error standing.
        return None
    code = entry.get("code")
    return code if recorded_at >= started and isinstance(code, str) and code else None


def _raise_if_model_refused(delivery_id: str, reply: str) -> None:
    """The proxy answers a refused chat completion with a notice as an ordinary reply,
    so native chat can post it. Web Chat keeps it as a terminal failure instead, shown
    under the person's message rather than as something the Agent said. OpenClaw joins
    what the Agent wrote earlier in the turn in front of it."""
    with _TURNS_LOCK:
        started = _TURN_STARTED.get(delivery_id)
    given = _llm_error_record().get("replies")
    if started is None or not isinstance(given, list):
        return
    for entry in given:
        text = entry.get("text") if isinstance(entry, dict) else None
        if not isinstance(text, str) or not (reply == text or reply.endswith(f"\n\n{text}")):
            continue
        code = _code_since(entry, started)
        if code is not None:
            raise _ModelRefusedError(code, text)


def _send_while_claimed(delivery_id: str, send: Callable[[], object]) -> None:
    deadline = time.monotonic() + (IN_FLIGHT.lease_remaining(delivery_id) or 0)
    while True:
        try:
            send()
            return
        except (OSError, http.client.HTTPException, RuntimeError) as exc:
            if isinstance(exc, RuntimeError) and not str(exc).startswith("HTTP 5"):
                raise
            if time.monotonic() >= deadline:
                raise _NotSentError(str(exc)) from exc
            print(f"[communications-adapter] sending the result of {delivery_id}: {exc}", flush=True)
            time.sleep(_RETRY_SECONDS)


def _failure_code(delivery_id: str, error: Exception) -> str:
    if isinstance(error, _AgentInterruptedError):
        return _INTERRUPTED_CODE
    if isinstance(error, _ModelRefusedError):
        return error.code
    fallback = _EMPTY_REPLY_CODE if isinstance(error, _EmptyReplyError) else type(error).__name__
    return _terminal_llm_error(delivery_id) or fallback


def _interrupted_turn_path(session_key: str) -> str:
    return os.path.join(_INTERRUPTED_TURNS_DIR, hashlib.sha256(session_key.encode()).hexdigest())


def _take_interrupted_turn(session_key: str) -> bool:
    try:
        os.remove(_interrupted_turn_path(session_key))
    except OSError:
        return False
    return True


def _failure(delivery_id: str, error: Exception) -> dict:
    return {
        "succeeded": False,
        "error_code": _failure_code(delivery_id, error),
        "error_message": str(error)[:500],
    }


def complete_delivery(delivery_id: str, *, succeeded: bool, error: Exception | None = None) -> None:
    completion: dict = {"succeeded": succeeded}
    if not succeeded and IN_FLIGHT.is_cancel_requested(delivery_id):
        completion = _CANCELLED_COMPLETION
    elif error is not None:
        completion = {**_failure(delivery_id, error), "succeeded": succeeded}
    _mark_turn_ended(delivery_id)
    _free_conversation(delivery_id)
    _send_while_claimed(
        delivery_id,
        functools.partial(
            http_request,
            "POST",
            f"{COMMUNICATIONS_URL}/agents/{AGENT_ID}/deliveries/{delivery_id}/complete",
            headers=communications_headers(),
            payload=completion,
        ),
    )


def renew_delivery_lease(
    delivery_id: str,
    *,
    awaiting_input: bool = False,
    approval_answered: bool = False,
    timeout: float = _REQUEST_TIMEOUT_SECONDS,
) -> dict | None:
    requested_at = time.monotonic()
    renewal = http_request(
        "POST",
        f"{COMMUNICATIONS_URL}/agents/{AGENT_ID}/deliveries/{delivery_id}/renew"
        f"?awaiting_input={'true' if awaiting_input else 'false'}{'&approval_answered=true' if approval_answered else ''}",
        headers=communications_headers(),
        timeout=timeout,
    )
    IN_FLIGHT.lease_renewed(delivery_id, requested_at)
    return renewal


def _is_awaiting_input(session_key: str) -> bool:
    with _PENDING_APPROVALS_LOCK:
        return session_key in _PENDING_APPROVALS


def _publish_awaiting_input(delivery_id: str, session_key: str, *, answered: bool = False) -> None:
    """Push the session's current parked state without waiting for the next
    heartbeat, which would otherwise hold an answer for up to a full interval.

    The value is read here rather than passed in: a run that parks again right
    after an approval resolves must not be un-parked by the resolving call.
    """
    try:
        renew_delivery_lease(delivery_id, awaiting_input=_is_awaiting_input(session_key), approval_answered=answered)
    except Exception as exc:
        # The heartbeat re-sends this state every interval, so a lost
        # transition costs latency, not correctness.
        print(f"[communications-adapter] awaiting-input publish failed: {exc}", flush=True)


def _heartbeat_delivery_lease(delivery_id: str, stopped: threading.Event, session_key: str) -> None:
    renew_now = IN_FLIGHT.renew_signal(delivery_id) or threading.Event()
    while True:
        remaining = IN_FLIGHT.lease_remaining(delivery_id)
        live = remaining is not None and remaining > 0
        renew_now.wait(min(_LEASE_HEARTBEAT_SECONDS, remaining) if live else _LEASE_HEARTBEAT_SECONDS)
        renew_now.clear()
        if stopped.is_set():
            return
        remaining = IN_FLIGHT.lease_remaining(delivery_id)
        live = remaining is not None and remaining > 0
        try:
            renewal = renew_delivery_lease(
                delivery_id,
                awaiting_input=_is_awaiting_input(session_key),
                timeout=min(_REQUEST_TIMEOUT_SECONDS, remaining) if live else _REQUEST_TIMEOUT_SECONDS,
            )
        except Exception as exc:
            print(f"[communications-adapter] lease renewal failed: {exc}", flush=True)
            if str(exc).startswith("HTTP 404") and not stopped.is_set():
                request_local_cancel(delivery_id)
            continue
        if isinstance(renewal, dict) and renewal.get("cancel_requested"):
            request_local_cancel(delivery_id)


def _watch_delivery_lease(delivery_id: str, stopped: threading.Event) -> None:
    """Stop the turn once its claim has run out, however long a renewal is taking."""
    while not stopped.is_set():
        remaining = IN_FLIGHT.lease_remaining(delivery_id)
        if remaining is None:
            return
        if remaining > 0:
            stopped.wait(remaining)
            continue
        print(f"[communications-adapter] the claim on delivery {delivery_id} ran out", flush=True)
        request_local_cancel(delivery_id)
        stopped.wait(_LEASE_HEARTBEAT_SECONDS)


def _start_heartbeat(delivery_id: str, session_key: str) -> threading.Event:
    stopped = threading.Event()
    threading.Thread(
        target=_heartbeat_delivery_lease,
        args=(delivery_id, stopped, session_key),
        daemon=True,
    ).start()
    threading.Thread(target=_watch_delivery_lease, args=(delivery_id, stopped), daemon=True).start()
    return stopped


def post_reply_best_effort(delivery_id: str, text: str, *, suffix: str = "", approval: dict | None = None) -> None:
    try:
        post_reply(delivery_id, text, suffix=suffix, approval=approval)
    except Exception as exc:
        # Progress and approval notices improve visibility, but neither is the
        # turn result. Keep draining so the final response can still arrive.
        print(f"[communications-adapter] progress relay failed: {exc}", flush=True)


class LiveTurn:
    """What a turn is writing and doing: text at most every _LIVE_TEXT_MIN_SECONDS, steps at once."""

    def __init__(self, delivery_id: str) -> None:
        self.delivery_id = delivery_id
        self.text = ""
        self.status: str | None = None
        self.sent: tuple[str | None, str | None] = (None, None)
        self.sent_at = float("-inf")
        self.enabled = True
        self.closed = False
        self.lock = threading.Lock()

    def add(self, delta: str) -> None:
        self.text += delta
        if self.text.strip():
            self.status = None
        if time.monotonic() - self.sent_at >= _LIVE_TEXT_MIN_SECONDS:
            self.flush()

    def step(self, line: str) -> None:
        status = " ".join(self.text.split()) or line
        if len(status) > _LIVE_STATUS_MAX_CHARS:
            status = status[: _LIVE_STATUS_MAX_CHARS - 1].rstrip() + "…"
        self.text = ""
        self.status = status or None
        self.flush()

    def clear(self) -> None:
        self.text = ""
        self.status = None
        self.flush()

    def flush(self) -> None:
        text = self.text[:_LIVE_TEXT_MAX_CHARS] if self.text.strip() else None
        state = (text, self.status)
        if not self.enabled or state == self.sent:
            return
        try:
            http_request(
                "PUT",
                f"{COMMUNICATIONS_URL}/agents/{AGENT_ID}/deliveries/{self.delivery_id}/live",
                headers=communications_headers(),
                payload={"text": text, "status": self.status},
            )
        except Exception as exc:
            self.enabled = False
            print(f"[communications-adapter] live updates stopped for {self.delivery_id}: {exc}", flush=True)
            return
        self.sent = state
        self.sent_at = time.monotonic()


def live_events():
    """The OpenClaw listener's turn registry, loaded only by OpenClaw adapters."""
    global _LIVE_EVENTS
    if _LIVE_EVENTS is None:
        from communications_live_events import LiveEvents

        _LIVE_EVENTS = LiveEvents(
            lambda tool, detail: _progress_line("tool.started", {"tool": tool, "preview": detail}),
            ask_openclaw_approval,
        )
    return _LIVE_EVENTS


def run_delivery_chat_completions(delivery: dict) -> None:
    """Original single blocking-turn path, kept for OpenClaw pods."""
    delivery_id = delivery["delivery_id"]
    envelope = delivery["envelope"]
    session_key = session_key_for(delivery)
    IN_FLIGHT.begin(delivery_id)
    heartbeat_stopped = _start_heartbeat(delivery_id, session_key)
    _mark_turn_started(delivery_id)

    def on_connected(connection: http.client.HTTPConnection) -> None:
        disconnect = functools.partial(_disconnect, connection)
        if IN_FLIGHT.set_abort(delivery_id, disconnect):
            _run_abort(delivery_id, disconnect)

    completion: dict
    try:
        if IN_FLIGHT.is_cancel_requested(delivery_id):
            raise _TurnCancelled
        live = LiveTurn(delivery_id) if delivery.get("live_updates", False) else None
        if live is not None:
            live_events().open(session_key, live)
        try:
            result = runtime_turn_request(
                f"{RUNTIME_API_URL}/v1/chat/completions",
                headers=runtime_headers(session_key, delivery_id),
                timeout=_RUNTIME_TURN_TIMEOUT_SECONDS,
                on_connected=on_connected,
                waited=functools.partial(IN_FLIGHT.waited, delivery_id),
                payload={
                    "model": RUNTIME_MODEL,
                    "stream": False,
                    "user": session_key,
                    "messages": [{"role": "user", "content": envelope.get("text", "")}],
                },
            )
        except _RUNTIME_GONE as exc:
            raise _AgentInterruptedError("The runtime went away during the turn") from exc
        finally:
            if live is not None:
                live_events().close(session_key, live)
        if IN_FLIGHT.is_cancel_requested(delivery_id):
            completion = _CANCELLED_COMPLETION
        else:
            reply = result["choices"][0]["message"]["content"]
            if not (reply or "").strip() or reply == _OPENCLAW_EMPTY_REPLY:
                raise _EmptyReplyError("The turn ended without a reply")
            _raise_if_model_refused(delivery_id, reply)
            post_reply(delivery_id, reply)
            completion = {"succeeded": True}
    except Exception as exc:
        completion = _CANCELLED_COMPLETION if IN_FLIGHT.is_cancel_requested(delivery_id) else _failure(delivery_id, exc)
    _mark_turn_ended(delivery_id)
    _free_conversation(delivery_id)
    try:
        http_request(
            "POST",
            f"{COMMUNICATIONS_URL}/agents/{AGENT_ID}/deliveries/{delivery_id}/complete",
            headers=communications_headers(),
            payload=completion,
        )
    finally:
        heartbeat_stopped.set()
        IN_FLIGHT.clear(delivery_id)


def iter_sse_events(response):
    """Minimal SSE reader: yields (event, data) per blank-line-terminated block."""
    event = "message"
    data_lines: list[str] = []
    for raw_line in response:
        line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
        if line == "":
            if data_lines:
                yield event, "\n".join(data_lines)
            event, data_lines = "message", []
            continue
        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            event = line[len("event:") :].strip()
        elif line.startswith("data:"):
            data_lines.append(line[len("data:") :].strip())
    if data_lines:
        yield event, "\n".join(data_lines)


# Providers wrap mentions and links in their own angle-bracket markup, and a
# reply that answers an approval carries it like any other message
# ("<@U0BTHDYS4TY> always"). A model reading a turn can ignore that; an exact
# choice match cannot, so it is stripped here rather than in any one plugin --
# Slack, Discord, and Teams all reach this same comparison.
_PROVIDER_MARKUP = re.compile(r"<[^>]*>")


def resolve_pending_approval(session_key: str, delivery: dict) -> bool:
    """If session_key has a run waiting on approval, submit this delivery's text
    as the answer. Returns True once this delivery has been fully handled."""
    with _PENDING_APPROVALS_LOCK:
        pending = _PENDING_APPROVALS.get(session_key)

    delivery_id = delivery["delivery_id"]
    envelope = delivery["envelope"]
    answer = delivery.get("answer") or envelope.get("text", "")
    choice = " ".join(_PROVIDER_MARKUP.sub(" ", answer).split()).lower()
    clicked_approval_id = str((envelope.get("provider_metadata") or {}).get(_APPROVAL_METADATA_KEY) or "")

    if pending is None:
        # Only a click is unambiguously an approval answer. A typed word reaches
        # the model as it always did -- "deny" is a normal reply to a normal
        # question.
        if clicked_approval_id:
            post_reply_best_effort(delivery_id, "No command is waiting for approval.")
            complete_delivery(delivery_id, succeeded=True)
            return True
        return False

    if clicked_approval_id and clicked_approval_id != pending["approval_id"]:
        post_reply_best_effort(delivery_id, "That approval is no longer active.")
        complete_delivery(delivery_id, succeeded=True)
        return True

    if "answered" in pending:
        return _answer_openclaw_approval(session_key, delivery_id, pending, choice)

    choice = _APPROVAL_CHOICE_ALIASES.get(choice, choice)
    if choice in _APPROVAL_CHOICES and choice not in pending["choices"]:
        post_reply(delivery_id, f"Please reply with one of: {', '.join(pending['choices'])}")
        complete_delivery(delivery_id, succeeded=True)
        return True

    try:
        http_request(
            "POST",
            f"{RUNTIME_API_URL}/v1/runs/{pending['run_id']}/approval",
            headers=runtime_headers(session_key, delivery_id),
            payload={"choice": choice},
        )
    except RuntimeError as exc:
        message = str(exc)
        if message.startswith("HTTP 400"):
            # Invalid choice: re-prompt, leave the pending entry in place, and
            # treat this delivery as handled (we did get a reply, just not a
            # usable one).
            choices = ", ".join(pending["choices"])
            post_reply(delivery_id, f"Please reply with one of: {choices}")
            complete_delivery(delivery_id, succeeded=True)
            return True
        if message.startswith(("HTTP 404", "HTTP 409")):
            # The run resolved some other way (e.g. Hermes's own approval
            # timeout). Drop the stale entry and let the caller start a fresh run.
            with _PENDING_APPROVALS_LOCK:
                _PENDING_APPROVALS.pop(session_key, None)
            return False
        complete_delivery(delivery_id, succeeded=False, error=exc)
        return True

    with _PENDING_APPROVALS_LOCK:
        _PENDING_APPROVALS.pop(session_key, None)
    _publish_awaiting_input(pending["delivery_id"], session_key, answered=True)
    complete_delivery(delivery_id, succeeded=True)
    return True


def _answer_openclaw_approval(session_key: str, delivery_id: str, pending: dict, choice: str) -> bool:
    typed = {words: value for value, words in _OPENCLAW_ANSWERS.items()}
    choice = typed.get(choice, _APPROVAL_CHOICE_ALIASES.get(choice, choice))
    if choice not in pending["choices"]:
        post_reply(delivery_id, f"Please reply with one of: {_openclaw_answers(pending['choices'])}")
        complete_delivery(delivery_id, succeeded=True)
        return True
    with _PENDING_APPROVALS_LOCK:
        if _PENDING_APPROVALS.get(session_key) is not pending:
            answered = False
        else:
            del _PENDING_APPROVALS[session_key]
            pending["choice"] = choice
            answered = True
    if not answered:
        post_reply_best_effort(delivery_id, "That approval is no longer active.")
        complete_delivery(delivery_id, succeeded=True)
        return True
    _publish_awaiting_input(pending["delivery_id"], session_key, answered=True)
    pending["answered"].set()
    complete_delivery(delivery_id, succeeded=True)
    return True


def _openclaw_answers(choices: list[str]) -> str:
    return ", ".join(_OPENCLAW_ANSWERS[choice] for choice in choices)


def ask_openclaw_approval(request: dict, hung_up: Callable[[], bool]) -> tuple[int, dict]:
    """Ask the person in the conversation of the plugin's session, and wait for the answer."""
    command, choices = request.get("command"), request.get("choices")
    timeout_ms = request.get("timeout_ms")
    if (
        not isinstance(command, str)
        or not command.strip()
        or not isinstance(choices, list)
        or not choices
        or any(choice not in _OPENCLAW_ANSWERS for choice in choices)
        or not isinstance(timeout_ms, int)
    ):
        return 400, {}
    with _ACTIVE_RUNS_LOCK:
        session_key = live_events().own_key(str(request.get("session_key") or ""), _ACTIVE_RUNS)
        run = _ACTIVE_RUNS.get(session_key) if session_key is not None else None
    if session_key is None or run is None:
        return 404, {}
    delivery_id = run.delivery_id
    pending = {
        "approval_id": uuid.uuid4().hex,
        "delivery_id": delivery_id,
        "choices": choices,
        "choice": None,
        "answered": threading.Event(),
    }
    with _PENDING_APPROVALS_LOCK:
        if session_key in _PENDING_APPROVALS:
            return 409, {}
        _PENDING_APPROVALS[session_key] = pending
    seconds = min(timeout_ms / 1000, _OPENCLAW_APPROVAL_MAX_SECONDS)
    deadline = time.monotonic() + seconds
    IN_FLIGHT.wait_started(delivery_id)
    try:
        live_events().clear(session_key)
        _post_openclaw_question(pending, _bounded_command(command), seconds)
        _publish_awaiting_input(delivery_id, session_key)
        _CLAIM_WAKE.set()
        while not pending["answered"].wait(_APPROVAL_POLL_SECONDS):
            if (
                time.monotonic() >= deadline
                or hung_up()
                or not run.is_alive()
                or IN_FLIGHT.is_cancel_requested(delivery_id)
            ):
                break
    finally:
        IN_FLIGHT.wait_ended(delivery_id)
        with _PENDING_APPROVALS_LOCK:
            unanswered = _PENDING_APPROVALS.get(session_key) is pending
            if unanswered:
                del _PENDING_APPROVALS[session_key]
        if unanswered and run.is_alive():
            _publish_awaiting_input(delivery_id, session_key)
    return 200, {"choice": pending["choice"]}


def _post_openclaw_question(pending: dict, command: str, seconds: float) -> None:
    minutes = max(1, round(seconds / 60))
    choices = pending["choices"]
    post_reply(
        pending["delivery_id"],
        f"This command needs approval:\n```\n{command}\n```\n"
        f"Reply with one of: {_openclaw_answers(choices)}. "
        f"It won't run without an answer within {minutes} {'minute' if minutes == 1 else 'minutes'}.",
        suffix=f"approval:{pending['approval_id']}",
        approval={
            "approval_id": pending["approval_id"],
            "command": command,
            "choices": choices,
            "choice_labels": {choice: _OPENCLAW_CHOICE_LABELS[choice] for choice in choices},
        },
    )


def run_delivery_hermes(delivery: dict) -> None:
    _start_turn(delivery, _run_and_drain)


def run_delivery_openclaw(delivery: dict) -> None:
    _start_turn(delivery, _run_openclaw_turn)


def _run_openclaw_turn(delivery: dict, session_key: str) -> None:
    try:
        run_delivery_chat_completions(delivery)
    except Exception as exc:
        print(f"[communications-adapter] the result of {delivery['delivery_id']} was not sent: {exc}", flush=True)
    finally:
        _forget_active_run(session_key)


def _free_conversation(delivery_id: str) -> None:
    """Let the next message start a turn. Called before the completion that makes it claimable."""
    with _ACTIVE_RUNS_LOCK:
        for session_key, active in list(_ACTIVE_RUNS.items()):
            if active.delivery_id == delivery_id:
                del _ACTIVE_RUNS[session_key]


def _forget_active_run(session_key: str) -> None:
    with _ACTIVE_RUNS_LOCK:
        active = _ACTIVE_RUNS.get(session_key)
        if active is not None and active.thread is threading.current_thread():
            del _ACTIVE_RUNS[session_key]
    _CLAIM_WAKE.set()


def _start_turn(delivery: dict, run: Callable[[dict, str], None]) -> None:
    session_key = session_key_for(delivery)
    if resolve_pending_approval(session_key, delivery):
        return
    active_delivery_id: str | None = None
    with _ACTIVE_RUNS_LOCK:
        existing = _ACTIVE_RUNS.get(session_key)
        if existing is not None and existing.is_alive():
            if existing.delivery_id == delivery["delivery_id"]:
                # This is the same lease-reclaimed delivery. Its live owner
                # will produce the reply and completion once the run ends.
                return
            active_delivery_id = existing.delivery_id
        else:
            thread = threading.Thread(target=run, args=(delivery, session_key), daemon=True)
            _ACTIVE_RUNS[session_key] = ActiveRun(delivery_id=delivery["delivery_id"], thread=thread)
    if active_delivery_id is not None:
        # A later message is a distinct durable delivery, not a reclaim.
        # Acknowledge it immediately instead of letting it churn through lease
        # expiry while preserving session ordering.
        post_reply(delivery["delivery_id"], "I'm still working on your previous message. Please try again shortly.")
        complete_delivery(delivery["delivery_id"], succeeded=True)
        return
    thread.start()


def _run_and_drain(delivery: dict, session_key: str) -> None:
    delivery_id = delivery["delivery_id"]
    text = delivery["envelope"].get("text", "")
    IN_FLIGHT.begin(delivery_id)
    heartbeat_stopped = _start_heartbeat(delivery_id, session_key)
    _mark_turn_started(delivery_id)
    run_id = None
    try:
        if IN_FLIGHT.is_cancel_requested(delivery_id):
            raise _TurnCancelled
        _take_interrupted_turn(session_key)
        started = http_request(
            "POST",
            f"{RUNTIME_API_URL}/v1/runs",
            headers=runtime_headers(session_key, delivery_id),
            payload={"input": text, "session_id": session_key, "resume_session": True},
        )
        run_id = started["run_id"]
        _remember_run_session(run_id, session_key)
        stop_run = functools.partial(_stop_hermes_run, run_id, session_key, delivery_id)
        if IN_FLIGHT.set_abort(delivery_id, stop_run):
            _run_abort(delivery_id, stop_run)
        _drain_run(
            started["run_id"],
            delivery_id,
            session_key,
            progress_updates=delivery.get("progress_updates", True),
            live_updates=delivery.get("live_updates", False),
        )
    except _NotSentError as exc:
        print(f"[communications-adapter] the result of {delivery_id} was not sent: {exc}", flush=True)
    except Exception as exc:
        with _PENDING_APPROVALS_LOCK:
            _PENDING_APPROVALS.pop(session_key, None)
        try:
            complete_delivery(delivery_id, succeeded=False, error=exc)
        except Exception as report_exc:
            # The delivery's lease expired and it was reclaimed (then completed by a
            # later attempt) while this run was still genuinely in progress -- the
            # same race resolve_pending_approval already handles for approvals.
            # Nothing left to report.
            print(f"[communications-adapter] delivery {delivery_id} already resolved: {report_exc}", flush=True)
    finally:
        heartbeat_stopped.set()
        IN_FLIGHT.clear(delivery_id)
        _forget_run_session(run_id)
        _forget_active_run(session_key)


# Hermes's tool.started "preview" is a bare argument (a search query, a
# "file.py L1-120" range, a path) with no sentence around it — relayed as-is
# it reads as disconnected noise ("rbac", "catalog.py L1-120"). Each of these
# turns the argument into a full, self-explanatory sentence instead of just
# a verb stuck in front of the raw value.
_READ_FILE_RANGE = re.compile(r"^(?P<path>.+) L(?P<start>\d+)-(?P<end>\d+)$")


def _progress_line(event: str, payload: dict) -> str:
    if event in ("subagent.start", "subagent.complete"):
        goal = payload.get("goal") or "a subtask"
        return f"Starting a subagent to work on: {goal}" if event == "subagent.start" else f"Subagent finished: {goal}"

    tool = payload.get("tool")
    preview = (payload.get("preview") or "").strip()

    if tool == "search_files":
        return f'Searching the codebase for files matching "{preview}"' if preview else "Searching the codebase"
    if tool == "read_file":
        match = _READ_FILE_RANGE.match(preview)
        if match:
            return f"Reading {match['path']} (lines {match['start']}-{match['end']})"
        return f"Reading {preview}" if preview else "Reading a file"
    if tool == "write_file":
        return f"Writing changes to {preview}" if preview else "Writing a file"
    if tool == "memory":
        note = preview.removeprefix("+memory:").strip().strip('"')
        return f"Saving a note to memory: {note}" if note else "Saving a note to memory"

    if tool and preview:
        return f"Running {tool}: {preview}"
    return preview or tool or event


def _bounded_command(command) -> str:
    fenced = str(command).replace("```", "`\u200b``")
    if len(fenced) > _APPROVAL_COMMAND_MAX_CHARS:
        hidden = len(fenced) - _APPROVAL_COMMAND_MAX_CHARS
        fenced = f"{fenced[:_APPROVAL_COMMAND_MAX_CHARS]}\n[{hidden} more characters not shown]"
    return fenced


def _approval_prompt(command: str, choices: list) -> str:
    return f"```\n{command}\n```\nReply with one of: {', '.join(choices)}"


def _approval_id(run_id: str, payload: dict, sequence: int) -> str:
    return f"{run_id}:{payload.get('timestamp') or sequence}"


def _runtime_events(request: urllib.request.Request):
    try:
        with urllib.request.urlopen(request, timeout=900) as response:
            yield from iter_sse_events(response)
    except _RUNTIME_GONE as exc:
        raise _AgentInterruptedError("The runtime went away during the turn") from exc


def _drain_run(
    run_id: str,
    delivery_id: str,
    session_key: str,
    *,
    progress_updates: bool = True,
    live_updates: bool = False,
) -> None:
    req = urllib.request.Request(
        f"{RUNTIME_API_URL}/v1/runs/{run_id}/events",
        method="GET",
        headers={
            "Authorization": f"Bearer {RUNTIME_API_KEY}",
            "Accept": "text/event-stream",
            "X-Hermes-Session-Key": session_key,
        },
    )
    sequence = 0
    last_progress_at = float("-inf")
    live = LiveTurn(delivery_id) if live_updates else None
    with contextlib.closing(_runtime_events(req)) as events:
        for sse_event, data in events:
            if not data:
                continue
            sequence += 1
            payload = json.loads(data)
            # Hermes never sends an `event:` SSE field — every frame is a bare
            # `data:` line whose JSON body carries the type in "event".
            event = payload.get("event", sse_event)

            if event == "approval.request":
                if live is not None:
                    live.clear()
                choices = payload.get("choices") or ["once", "session", "always", "deny"]
                if MANUAL_APPROVAL:
                    choices = [choice for choice in choices if choice in _MANUAL_APPROVAL_CHOICES] or choices
                approval_id = _approval_id(run_id, payload, sequence)
                with _PENDING_APPROVALS_LOCK:
                    _PENDING_APPROVALS[session_key] = {
                        "run_id": run_id,
                        "approval_id": approval_id,
                        "delivery_id": delivery_id,
                        "choices": choices,
                    }
                description = payload.get("command") or payload.get("description") or "A command needs approval"
                command = _bounded_command(description)
                post_reply_best_effort(
                    delivery_id,
                    _approval_prompt(command, choices),
                    suffix=f"approval:{approval_id}",
                    approval={"approval_id": approval_id, "command": command, "choices": choices},
                )
                # Release this delivery's hold on the thread: the answer can
                # only arrive as the next message here, and it cannot be
                # claimed while this run counts as blocking.
                _publish_awaiting_input(delivery_id, session_key)
                _CLAIM_WAKE.set()
                continue

            # reasoning.available is deliberately not relayed here: it's a
            # preview of the eventual answer truncated at a fixed length (not
            # a distinct "thinking" step), so it always either duplicates or
            # cuts off the real final reply below.
            if event == "message.delta":
                if live is not None:
                    live.add(payload.get("delta") or "")
                continue

            if event in ("tool.started", "subagent.start", "subagent.complete"):
                if (
                    VERBOSE_MODE
                    and progress_updates
                    and time.monotonic() - last_progress_at >= _PROGRESS_RELAY_MIN_SECONDS
                ):
                    post_reply_best_effort(delivery_id, _progress_line(event, payload), suffix=str(sequence))
                    last_progress_at = time.monotonic()
                if live is not None:
                    live.step(_progress_line(event, payload))
                continue

            if event == "run.completed":
                with _PENDING_APPROVALS_LOCK:
                    _PENDING_APPROVALS.pop(session_key, None)
                if _take_interrupted_turn(session_key):
                    raise _AgentInterruptedError("The runtime stopped during the turn")
                reply = payload.get("text") or payload.get("output") or ""
                if not reply.strip():
                    raise _EmptyReplyError("The turn ended without a reply")
                _raise_if_model_refused(delivery_id, reply)
                _send_while_claimed(
                    delivery_id, functools.partial(post_reply, delivery_id, reply, suffix=str(sequence))
                )
                complete_delivery(delivery_id, succeeded=True)
                return

            if event in ("run.failed", "run.cancelled"):
                with _PENDING_APPROVALS_LOCK:
                    _PENDING_APPROVALS.pop(session_key, None)
                interrupted = _take_interrupted_turn(session_key) or event == "run.cancelled"
                error_type = _AgentInterruptedError if interrupted else RuntimeError
                complete_delivery(
                    delivery_id, succeeded=False, error=error_type(payload.get("error") or f"Run {event}")
                )
                return

    # The stream closed without a terminal event: fail the delivery instead of
    # silently returning, so it dead-letters on retry exhaustion rather than
    # spinning on the lease-expiry reclaim forever.
    with _PENDING_APPROVALS_LOCK:
        _PENDING_APPROVALS.pop(session_key, None)
    complete_delivery(
        delivery_id, succeeded=False, error=_AgentInterruptedError(f"Run {run_id} events stream ended early")
    )


def run_delivery(delivery: dict) -> None:
    if RUNTIME_KIND == "hermes":
        run_delivery_hermes(delivery)
    else:
        run_delivery_openclaw(delivery)


def wait_for_runtime() -> None:
    parts = urllib.parse.urlsplit(RUNTIME_API_URL)
    address = (parts.hostname or "", parts.port or (443 if parts.scheme == "https" else 80))
    while True:
        try:
            socket.create_connection(address, timeout=_REQUEST_TIMEOUT_SECONDS).close()
            return
        except OSError:
            time.sleep(_RETRY_SECONDS)


def report_interrupted_deliveries() -> None:
    while True:
        try:
            http_request(
                "POST",
                f"{COMMUNICATIONS_URL}/agents/{AGENT_ID}/deliveries/interrupted",
                headers=communications_headers(),
            )
            return
        except Exception as exc:
            if str(exc).startswith("HTTP 404"):
                print("[communications-adapter] this API does not take interrupted messages", flush=True)
                return
            print(f"[communications-adapter] reporting interrupted messages: {exc}", flush=True)
            time.sleep(_RETRY_SECONDS)


class DeliveryWorker:
    """Drain durable claims on signals, with a bounded lost-wakeup fallback."""

    def __init__(self) -> None:
        self._wake = _CLAIM_WAKE
        self._thread = threading.Thread(target=self._run, name="communications-delivery", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def wake(self) -> None:
        self._wake.set()

    def _run(self) -> None:
        report_interrupted_deliveries()
        wait_for_runtime()
        while True:
            # Redis is only a wakeup optimization. A publish can fail after
            # PostgreSQL commits, so periodically retry the durable claim even
            # when the control stream has not delivered a signal.
            self._wake.wait(timeout=CLAIM_SAFETY_POLL_INTERVAL_SECONDS)
            self._wake.clear()
            try:
                self._drain()
            except Exception as exc:
                print(f"[communications-adapter] delivery worker: {exc}", flush=True)
                time.sleep(2)
                self._wake.set()

    def _drain(self) -> None:
        while True:
            delivery = http_request(
                "POST",
                f"{COMMUNICATIONS_URL}/agents/{AGENT_ID}/deliveries/claim",
                headers=communications_headers(),
            )
            if delivery is None:
                return
            run_delivery(delivery)


def consume_control_stream(worker: DeliveryWorker) -> None:
    req = urllib.request.Request(
        f"{COMMUNICATIONS_URL}/agents/{AGENT_ID}/control",
        method="GET",
        headers={
            "Authorization": f"Bearer {COMMUNICATIONS_API_KEY}",
            "X-AgentBarn-Communications-Version": COMMUNICATIONS_PROTOCOL_VERSION,
            "Accept": "text/event-stream",
        },
    )
    with urllib.request.urlopen(req, timeout=60) as response:
        IN_FLIGHT.renew_all_now()
        for raw_line in response:
            line = raw_line.decode(errors="replace").strip()
            if not line.startswith("data: "):
                continue
            try:
                event = json.loads(line[6:])
            except json.JSONDecodeError:
                continue
            if event.get("type") == "delivery_available":
                worker.wake()
            elif event.get("type") == "delivery_cancelled" and event.get("delivery_id"):
                request_local_cancel(event["delivery_id"])


def main() -> None:
    if RUNTIME_KIND != "hermes":
        live_events().serve(_LIVE_PORT)
    worker = DeliveryWorker()
    worker.start()
    reconnect_delay = 1
    while True:
        try:
            consume_control_stream(worker)
            print("[communications-adapter] control stream closed; reconnecting", flush=True)
        except Exception as exc:
            print(f"[communications-adapter] control stream: {exc}", flush=True)
        time.sleep(reconnect_delay)
        reconnect_delay = min(15, reconnect_delay * 2)


if __name__ == "__main__":
    main()
