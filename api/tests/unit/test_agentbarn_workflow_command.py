"""The in-pod workflow command: it asks for a chat grant for its conversation, then calls the routes."""

import importlib.util
import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from hamcrest import assert_that, contains_string, equal_to, has_entries, has_length, is_

_COMMAND = Path(__file__).parents[2] / "domains/agents/scripts/agentbarn_workflow.py"
_AGENT = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
_SESSION = "agent:main:connection:conn-1:user-1:thread-a"


def _module():
    spec = importlib.util.spec_from_file_location("agentbarn_workflow_command", _COMMAND)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Platform:
    """A stand-in for Agent Barn's ingest app that records what the command sent."""

    def __init__(self, grant_status: int = 200):
        self.calls: list[dict] = []
        platform = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                pass

            def _answer(self, status: int, body) -> None:
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _handle(self, method: str) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length)) if length else None
                platform.calls.append(
                    {
                        "method": method,
                        "path": self.path,
                        "body": body,
                        "authorization": self.headers.get("Authorization"),
                        "grant": self.headers.get("X-Agentbarn-Chat-Grant"),
                    }
                )
                if self.path.endswith("/chat-grants"):
                    if grant_status != 200:
                        return self._answer(grant_status, {"detail": "No Member has messaged this Agent recently"})
                    return self._answer(200, {"grant": "grant-1", "expires_at": "2026-11-23T10:00:00Z"})
                if self.path.startswith(f"/agents/{_AGENT}/workflows/wf-1"):
                    return self._answer(200, {"id": "wf-1", "version": {"id": "version-7"}})
                if self.path.endswith("/workflow-runs") and method == "POST":
                    return self._answer(202, {"id": "run-1", "state": "QUEUED"})
                return self._answer(200, {"items": [], "total": 0})

            def do_GET(self):
                self._handle("GET")

            def do_POST(self):
                self._handle("POST")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def run(
        self, *args: str, stdin: str = "", session: str | None = _SESSION, extra: dict | None = None
    ) -> subprocess.CompletedProcess:
        env = {"AGENT_ID": _AGENT, "INGEST_URL": self.url, "INGEST_API_KEY": "ingest-key", **(extra or {})}
        if session is not None:
            env["AGENTBARN_SESSION_KEY"] = session
        return subprocess.run(
            [sys.executable, str(_COMMAND), *args], input=stdin, capture_output=True, text=True, env=env, check=False
        )


@pytest.fixture
def platform():
    server = _Platform()
    yield server
    server.server.shutdown()


def test_every_call_asks_for_a_grant_for_its_conversation_and_sends_it(platform: _Platform) -> None:
    result = platform.run("list", "--archived")
    assert_that(result.returncode, equal_to(0), result.stderr)
    grant, listing = platform.calls
    assert_that(grant, has_entries(path=f"/agents/{_AGENT}/chat-grants", body={"session_key": _SESSION}))
    assert_that(grant["authorization"], equal_to("Bearer ingest-key"))
    assert_that(listing, has_entries(path=f"/agents/{_AGENT}/workflows?archived=true&page=1", grant="grant-1"))


def test_start_uses_the_latest_version_and_a_fresh_request_id_unless_given(platform: _Platform) -> None:
    result = platform.run("start", "wf-1", "--title=Week 12", stdin='{"period": "This week"}')
    assert_that(result.returncode, equal_to(0), result.stderr)
    started = platform.calls[-1]
    assert_that(started["path"], equal_to(f"/agents/{_AGENT}/workflow-runs"))
    assert_that(
        started["body"],
        has_entries(workflow_id="wf-1", version_id="version-7", title="Week 12", inputs={"period": "This week"}),
    )
    assert_that(len(started["body"]["client_request_id"]), equal_to(36))


def test_without_a_conversation_nothing_is_sent(platform: _Platform) -> None:
    result = platform.run("list", session=None)
    assert_that(result.returncode, equal_to(1))
    assert_that(result.stderr, contains_string("Agent Barn Web Chat"))
    assert_that(platform.calls, has_length(0))


def test_a_refused_grant_is_reported_and_nothing_else_is_called() -> None:
    platform = _Platform(grant_status=403)
    try:
        result = platform.run("runs", "--waiting")
    finally:
        platform.server.shutdown()
    assert_that(result.returncode, equal_to(1))
    assert_that(result.stderr, contains_string("No Member has messaged this Agent recently"))
    assert_that(platform.calls, has_length(1))


def test_a_plan_becomes_a_draft_the_way_the_editor_fills_one_in() -> None:
    draft = _module().draft_from(
        {
            "name": "Publish a test issue",
            "steps": [
                "List the repositories and pick the oldest private one",
                {
                    "goal": "Check it is fine to open an issue there",
                    "type": "approval",
                    "allowed_decisions": ["approve"],
                },
                {"goal": "Open the issue", "name": "Open issue"},
            ],
            "inputs": [{"description": "Which GitHub account to use"}, "Which GitHub account to use"],
        }
    )
    assert_that(draft["name"], equal_to("Publish a test issue"))
    steps = draft["steps"]
    assert_that([step["name"] for step in steps][2], equal_to("Open issue"))
    assert_that(steps[0]["name"], equal_to("List the repositories and pick the oldest private one"))
    assert_that(steps[1], has_entries(type="approval", allowed_decisions=["approve"]))
    assert_that("type" in steps[0], is_(False))
    assert_that(len({step["id"] for step in steps}), equal_to(3))
    assert_that(
        [item["key"] for item in draft["inputs"]],
        equal_to(["which_github_account_to_use", "which_github_account_to_use_2"]),
    )


@pytest.mark.parametrize(
    ("plan", "message"),
    [
        ({"steps": ["x"]}, "needs a name"),
        ({"name": "x", "steps": []}, "at least one step"),
        ({"name": "x", "steps": [{"goal": "y", "type": "bot"}]}, "type must be one of"),
        (
            {"name": "x", "steps": [{"goal": "y", "type": "approval", "allowed_decisions": ["maybe"]}]},
            "allowed_decisions",
        ),
    ],
)
def test_a_plan_that_cannot_become_a_draft_is_refused(plan: dict, message: str) -> None:
    module = _module()
    with pytest.raises(module.Refused, match=message):
        module.draft_from(plan)


def test_a_slack_turn_asks_for_its_grant_by_channel_person_and_thread(platform: _Platform) -> None:
    slack = {"AGENTBARN_SLACK_CHANNEL": "C123", "AGENTBARN_SLACK_USER": "U42", "AGENTBARN_SLACK_THREAD_TS": "1.2"}
    result = platform.run("list", session=None, extra=slack)
    assert_that(result.returncode, equal_to(0), result.stderr)
    assert_that(
        platform.calls[0]["body"], equal_to({"slack": {"channel_id": "C123", "user_id": "U42", "thread_ts": "1.2"}})
    )


def test_link_slack_names_who_typed_the_command_and_needs_no_grant(platform: _Platform) -> None:
    result = platform.run("link-slack", "--user=U42", session=None)
    assert_that(result.returncode, equal_to(0), result.stderr)
    [call] = platform.calls
    assert_that(call, has_entries(path=f"/agents/{_AGENT}/slack-links/requests", body={"user_id": "U42"}))
    assert_that(call["grant"], equal_to(None))


def test_decide_passes_on_the_decision_word_for_agent_barn_to_check(platform: _Platform) -> None:
    result = platform.run("decide", "run-1", "--decision=changes")
    assert_that(result.returncode, equal_to(0), result.stderr)
    [_, call] = platform.calls
    assert_that(
        call,
        has_entries(path=f"/agents/{_AGENT}/workflow-runs/run-1/decision", body={"decision": "request_changes"}),
    )
    assert_that(call["grant"], equal_to("grant-1"))
