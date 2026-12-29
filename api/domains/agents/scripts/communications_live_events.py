"""What OpenClaw plugins post to this adapter: tool starts (agentbarn-live), routed to the turn open for
their session, and approval questions (agentbarn-approvals), answered once a person has."""

from __future__ import annotations

import json
import select
import socket
import threading
from collections.abc import Callable, Iterable
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from typing import Protocol

MAX_EVENT_BYTES = 200_000


class LiveTurnSink(Protocol):
    lock: threading.Lock
    closed: bool

    def step(self, line: str) -> None: ...

    def clear(self) -> None: ...


class LiveEvents:
    """The turns open on this adapter, by session key, and the local listener that feeds them."""

    def __init__(
        self,
        progress_line: Callable[[str, str], str],
        ask: Callable[[dict, Callable[[], bool]], tuple[int, dict]],
    ) -> None:
        self._progress_line = progress_line
        self._ask = ask
        self._lock = threading.Lock()
        self._turns: dict[str, LiveTurnSink] = {}

    def open(self, session_key: str, turn: LiveTurnSink) -> None:
        with self._lock:
            self._turns[session_key] = turn

    def close(self, session_key: str, turn: LiveTurnSink) -> None:
        with self._lock:
            if self._turns.get(session_key) is turn:
                del self._turns[session_key]
        with turn.lock:
            turn.closed = True

    @staticmethod
    def own_key(session_key: str, keys: Iterable[str]) -> str | None:
        """The one of `keys` OpenClaw means, whose own form can add `agent:<id>:` and lower-case the rest."""
        key = session_key.lower()
        parts = key.split(":", 2)
        scoped = parts[2] if len(parts) == 3 and parts[0] == "agent" else None
        return next((own for own in keys if own.lower() in (key, scoped)), None)

    def turn_for(self, session_key: str) -> LiveTurnSink | None:
        with self._lock:
            own = self.own_key(session_key, self._turns)
            return self._turns[own] if own is not None else None

    def clear(self, session_key: str) -> None:
        turn = self.turn_for(session_key)
        if turn is not None:
            with turn.lock:
                if not turn.closed:
                    turn.clear()

    def apply(self, event: dict) -> None:
        turn = self.turn_for(str(event.get("session_key") or ""))
        if turn is None:
            return
        with turn.lock:
            if turn.closed:
                return
            tool, detail = event.get("tool"), event.get("detail")
            if isinstance(tool, str) and tool:
                turn.step(self._progress_line(tool, detail if isinstance(detail, str) else ""))

    def handler(self) -> type[BaseHTTPRequestHandler]:
        events = self

        class LiveEventHandler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                if length > MAX_EVENT_BYTES:
                    self.send_response(413)
                    self.send_header("Connection", "close")
                    self.end_headers()
                    return
                body = self.rfile.read(length)
                if self.path == "/approval":
                    self._answer(body)
                    return
                if self.path != "/live":
                    self.send_response(404)
                    self.end_headers()
                    return
                try:
                    event = json.loads(body)
                    if isinstance(event, dict):
                        events.apply(event)
                except Exception as exc:
                    print(f"[communications-adapter] live event ignored: {exc}", flush=True)
                self.send_response(204)
                self.end_headers()

            def _answer(self, body: bytes) -> None:
                try:
                    request = json.loads(body)
                    status, answer = events._ask(request, self._hung_up) if isinstance(request, dict) else (400, {})
                except Exception as exc:
                    print(f"[communications-adapter] approval not asked for: {exc}", flush=True)
                    status, answer = 500, {}
                payload = json.dumps(answer).encode()
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                except OSError:
                    self.close_connection = True

            def _hung_up(self) -> bool:
                try:
                    readable = select.select([self.connection], [], [], 0)[0]
                    return bool(readable) and self.connection.recv(1, socket.MSG_PEEK) == b""
                except OSError:
                    return True

            def log_message(self, format: str, *args) -> None:
                pass

        return LiveEventHandler

    def serve(self, port: int) -> HTTPServer | None:
        try:
            server = ThreadingHTTPServer(("127.0.0.1", port), self.handler())
        except OSError as exc:
            print(f"[communications-adapter] live listener not started on {port}: {exc}", flush=True)
            return None
        threading.Thread(target=server.serve_forever, name="communications-live", daemon=True).start()
        return server
