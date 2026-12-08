"""Tool starts the OpenClaw agentbarn-live plugin posts, routed to the turn open for their session."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Protocol

MAX_EVENT_BYTES = 200_000


class LiveTurnSink(Protocol):
    lock: threading.Lock
    closed: bool

    def step(self, line: str) -> None: ...


class LiveEvents:
    """The turns open on this adapter, by session key, and the local listener that feeds them."""

    def __init__(self, progress_line: Callable[[str, str], str]) -> None:
        self._progress_line = progress_line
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

    def turn_for(self, session_key: str) -> LiveTurnSink | None:
        key = session_key.lower()
        parts = key.split(":", 2)
        scoped = parts[2] if len(parts) == 3 and parts[0] == "agent" else None
        with self._lock:
            for own, turn in self._turns.items():
                if own.lower() in (key, scoped):
                    return turn
        return None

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

            def log_message(self, format: str, *args) -> None:
                pass

        return LiveEventHandler

    def serve(self, port: int) -> HTTPServer | None:
        try:
            server = HTTPServer(("127.0.0.1", port), self.handler())
        except OSError as exc:
            print(f"[communications-adapter] live listener not started on {port}: {exc}", flush=True)
            return None
        threading.Thread(target=server.serve_forever, name="communications-live", daemon=True).start()
        return server
