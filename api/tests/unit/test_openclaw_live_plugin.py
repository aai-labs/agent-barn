import json
import os
import shutil
import socket
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, cast

from hamcrest import assert_that, equal_to

_PLUGIN = Path(__file__).parents[2] / "domains" / "agents" / "scripts" / "openclaw" / "plugins" / "agentbarn-live"
_DRIVER = Path(__file__).parents[1] / "fixtures" / "openclaw_live_driver.mjs"


class _Collector(HTTPServer):
    posts: list[tuple[str, dict]]


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        server = cast(_Collector, self.server)
        server.posts.append((self.path, json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))))
        self.send_response(204)
        self.end_headers()

    def log_message(self, format: str, *args: Any) -> None:
        pass


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _write_json(value: Any) -> str:
    fd, path = tempfile.mkstemp(suffix=".json")
    with os.fdopen(fd, "w") as f:
        json.dump(value, f)
    return path


def _drive(events: list[dict], *, port: int, config: dict | None = None) -> subprocess.CompletedProcess:
    node = shutil.which("node")
    assert node is not None, "node is required to exercise the OpenClaw plugin"
    events_path = _write_json(events)
    config_args = [_write_json(config)] if config is not None else []
    try:
        return subprocess.run(
            [node, str(_DRIVER), str(_PLUGIN / "index.js"), events_path, *config_args],
            env={**os.environ, "AGENTBARN_LIVE_PORT": str(port)},
            check=False,
            capture_output=True,
            text=True,
            timeout=20,
        )
    finally:
        for path in [events_path, *config_args]:
            os.unlink(path)


def _collector() -> _Collector:
    server = _Collector(("127.0.0.1", _free_port()), _Handler)
    server.posts = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _run(events: list[dict]) -> list[tuple[str, dict]]:
    server = _collector()
    try:
        finished = _drive(events, port=server.server_address[1])
    finally:
        server.shutdown()
        server.server_close()
    assert finished.returncode == 0, finished.stderr
    return server.posts


def _event(run_id: str, stream: str, **data: Any) -> dict:
    return {"runId": run_id, "stream": stream, "data": data}


def test_a_run_posts_each_tool_it_starts_for_its_session_in_order() -> None:
    session = "agent:main:connection:c1:u1:main"
    posts = _run(
        [
            {**_event("run-1", "lifecycle", phase="start"), "sessionKey": session},
            _event("run-1", "assistant", text="Let me check.", delta="Let me check."),
            _event("run-1", "item", kind="tool", phase="start", name="exec", meta="ls -la", title="exec ls -la"),
            _event("run-1", "item", kind="tool", phase="end", name="exec", meta="ls -la"),
            _event("run-1", "item", kind="tool", phase="start", name="memory", hideFromChannelProgress=True),
            _event("run-1", "item", kind="preamble", phase="update", progressText="Reading the notes."),
            _event("run-1", "item", kind="tool", phase="start", name="web_search"),
            _event("run-1", "lifecycle", phase="end"),
            _event("run-1", "item", kind="tool", phase="start", name="exec", meta="too late"),
        ]
    )

    assert_that(
        posts,
        equal_to(
            [
                ("/live", {"session_key": session, "tool": "exec", "detail": "ls -la"}),
                ("/live", {"session_key": session, "tool": "web_search", "detail": ""}),
            ]
        ),
    )


def test_a_run_without_a_known_session_posts_nothing_until_an_event_names_one() -> None:
    posts = _run(
        [
            _event("run-1", "item", kind="tool", phase="start", name="exec", meta="whoami"),
            {**_event("run-1", "item", kind="tool", phase="start", name="exec", meta="date"), "sessionKey": "web"},
            _event("run-1", "item", kind="tool", phase="start", name="exec", meta="uptime"),
        ]
    )

    assert_that(
        [body for _, body in posts],
        equal_to(
            [
                {"session_key": "web", "tool": "exec", "detail": "date"},
                {"session_key": "web", "tool": "exec", "detail": "uptime"},
            ]
        ),
    )


def test_each_agents_tools_go_to_its_own_adapter() -> None:
    bot = "0198a6f2-5c3e-7d41-9b2a-3f6e8c1d4a57"
    parent, bot_adapter = _collector(), _collector()
    try:
        finished = _drive(
            [
                {**_event("run-1", "lifecycle", phase="start"), "sessionKey": "agent:main:connection:c1:u1:main"},
                {
                    **_event("run-2", "lifecycle", phase="start"),
                    "sessionKey": f"agent:{bot.upper()}:connection:c2:u1:main",
                },
                _event("run-1", "item", kind="tool", phase="start", name="exec", meta="date"),
                _event("run-2", "item", kind="tool", phase="start", name="exec", meta="hostname"),
            ],
            port=parent.server_address[1],
            config={"agentPorts": {bot: bot_adapter.server_address[1]}},
        )
    finally:
        for server in (parent, bot_adapter):
            server.shutdown()
            server.server_close()

    assert finished.returncode == 0, finished.stderr
    assert_that([body["detail"] for _, body in parent.posts], equal_to(["date"]))
    assert_that([body["detail"] for _, body in bot_adapter.posts], equal_to(["hostname"]))


def test_an_unreachable_adapter_does_not_break_the_plugin() -> None:
    finished = _drive(
        [
            {**_event("run-1", "lifecycle", phase="start"), "sessionKey": "web"},
            _event("run-1", "item", kind="tool", phase="start", name="exec", meta="date"),
            _event("run-1", "item", kind="tool", phase="start", name="exec", meta="uptime"),
        ],
        port=_free_port(),
    )

    assert_that((finished.returncode, finished.stderr), equal_to((0, "")))
