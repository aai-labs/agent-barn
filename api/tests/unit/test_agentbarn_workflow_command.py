"""The in-pod workflow command: it asks for a chat grant for its conversation, then calls the routes."""

import importlib.util
import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from hamcrest import assert_that, contains_string, equal_to, has_entries, has_length, is_, not_

from api.domains.agents.builders.workflows import WORKFLOW_TOOL_INSTRUCTIONS
from api.tests.core.givenpy import then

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

    def __init__(self, grant_status: int = 200, start_status: int = 202):
        self.calls: list[dict] = []
        # The message the next grant rests on, as Agent Barn names it.
        self.message_id = "delivery-1"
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
                    return self._answer(
                        200,
                        {"grant": "grant-1", "expires_at": "2026-11-23T10:00:00Z", "message_id": platform.message_id},
                    )
                if self.path.startswith(f"/agents/{_AGENT}/workflows/wf-1"):
                    return self._answer(200, {"id": "wf-1", "version": {"id": "version-7"}})
                if self.path.endswith("/workflow-runs") and method == "POST":
                    if start_status != 202:
                        return self._answer(start_status, {"detail": "Internal Server Error"})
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


def test_start_uses_the_latest_version(platform: _Platform) -> None:
    result = platform.run("start", "wf-1", "--title=Week 12", stdin='{"period": "This week"}')
    assert_that(result.returncode, equal_to(0), result.stderr)
    started = platform.calls[-1]
    assert_that(started["path"], equal_to(f"/agents/{_AGENT}/workflow-runs"))
    assert_that(
        started["body"],
        has_entries(workflow_id="wf-1", version_id="version-7", title="Week 12", inputs={"period": "This week"}),
    )


def test_repeating_a_start_for_the_same_message_sends_the_same_request(platform: _Platform) -> None:
    def started_id(*args: str, stdin: str = '{"period": "This week"}') -> str:
        result = platform.run("start", "wf-1", *args, stdin=stdin)
        assert_that(result.returncode, equal_to(0), result.stderr)
        return platform.calls[-1]["body"]["client_request_id"]

    first = started_id()
    with then("a retry of the same start for the same message is the same request, so it is proposed once"):
        assert_that(started_id(), equal_to(first))
        assert_that(started_id("--title=Reworded"), equal_to(first))
    with then("other inputs, or a start for a later message, are another request"):
        assert_that(started_id(stdin='{"period": "Last week"}'), is_(not_(equal_to(first))))
        platform.message_id = "delivery-2"
        assert_that(started_id(), is_(not_(equal_to(first))))
    with then("an id given on purpose is used as given"):
        assert_that(started_id("--request-id=chosen"), equal_to("chosen"))


def test_a_proposal_whose_answer_is_lost_is_not_reported_as_safe_to_retry() -> None:
    server = _Platform(start_status=503)
    try:
        result = server.run("start", "wf-1", "--version-id=version-7")
    finally:
        server.server.shutdown()
    assert_that(result.returncode, equal_to(1))
    assert_that(result.stderr, contains_string("did not confirm whether it took the proposal"))
    with then("the answer names the request id, so trying again with it proposes the run once"):
        sent = server.calls[-1]["body"]["client_request_id"]
        assert_that(result.stderr, contains_string(f"request id {sent}"))


def test_no_request_is_made_once_the_time_budget_is_spent(platform: _Platform) -> None:
    import urllib.request

    command = _module()
    # Less than a second left: too little for any request to be answered.
    command._DEADLINE = command.time.monotonic() + 0.5
    ok, answer = command.fetch(urllib.request.Request(f"{platform.url}/agents/{_AGENT}/chat-grants", method="POST"))
    assert_that(ok, equal_to(False))
    assert_that(answer, equal_to(command.UNCONFIRMED))
    assert_that(platform.calls, has_length(0))


def test_an_id_that_looks_like_an_option_is_still_an_id(platform: _Platform) -> None:
    result = platform.run("show", "--", "-h")
    assert_that(result.returncode, equal_to(0), result.stderr)
    assert_that(platform.calls[-1]["path"], equal_to(f"/agents/{_AGENT}/workflows/-h"))


@pytest.mark.parametrize(
    ("slack", "session", "expected"),
    [
        ({"AGENTBARN_SLACK_CHANNEL": "C1"}, _SESSION, {"session_key": _SESSION}),
        ({"AGENTBARN_SLACK_USER": "U1"}, _SESSION, {"session_key": _SESSION}),
        ({"AGENTBARN_SLACK_CHANNEL": "C1"}, None, None),
        ({"AGENTBARN_SLACK_USER": "U1"}, None, None),
    ],
    ids=["channel only", "person only", "channel only, no session", "person only, no session"],
)
def test_a_slack_turn_named_only_in_part_never_asks_as_slack(
    platform: _Platform, slack: dict, session: str | None, expected: dict | None
) -> None:
    result = platform.run("list", session=session, extra=slack)
    if expected is None:
        assert_that(result.returncode, equal_to(1))
        assert_that(platform.calls, has_length(0))
    else:
        assert_that(result.returncode, equal_to(0), result.stderr)
        assert_that(platform.calls[0]["body"], equal_to(expected))


def test_without_a_conversation_nothing_is_sent(platform: _Platform) -> None:
    result = platform.run("list", session=None)
    assert_that(result.returncode, equal_to(1))
    assert_that(result.stderr, contains_string("Agent Barn Web Chat"))
    assert_that(platform.calls, has_length(0))


def test_a_refused_grant_is_reported_as_agent_barn_gave_it_and_nothing_else_is_called() -> None:
    platform = _Platform(grant_status=403)
    try:
        result = platform.run("runs", "--waiting")
    finally:
        platform.server.shutdown()
    assert_that(result.returncode, equal_to(1))
    # Nothing is added: the refusal says what to do next, and an added "ask in Web Chat or Slack"
    # would contradict one that says to offer a link to someone already in Slack.
    assert_that(result.stderr.strip(), equal_to("No Member has messaged this Agent recently"))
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


def test_link_slack_passes_on_the_slack_turn_s_own_person_and_conversation(platform: _Platform) -> None:
    slack = {"AGENTBARN_SLACK_CHANNEL": "C123", "AGENTBARN_SLACK_USER": "U42", "AGENTBARN_SLACK_THREAD_TS": "1.2"}
    result = platform.run("link-slack", session=None, extra=slack)
    assert_that(result.returncode, equal_to(0), result.stderr)
    [call] = platform.calls
    assert_that(
        call,
        has_entries(
            path=f"/agents/{_AGENT}/slack-links/asks",
            body={"channel_id": "C123", "user_id": "U42", "thread_ts": "1.2"},
            grant=None,
        ),
    )


def test_link_slack_works_only_in_slack(platform: _Platform) -> None:
    result = platform.run("link-slack")
    assert_that(result.returncode, equal_to(1))
    assert_that(result.stderr, contains_string("only in Slack"))
    assert_that(platform.calls, equal_to([]))


def test_decide_passes_on_the_decision_word_for_agent_barn_to_check(platform: _Platform) -> None:
    result = platform.run("decide", "run-1", "--decision=changes")
    assert_that(result.returncode, equal_to(0), result.stderr)
    [_, call] = platform.calls
    assert_that(
        call,
        has_entries(path=f"/agents/{_AGENT}/workflow-runs/run-1/decision", body={"decision": "request_changes"}),
    )
    assert_that(call["grant"], equal_to("grant-1"))


def test_repeating_a_create_for_the_same_message_sends_the_same_request(platform: _Platform) -> None:
    def created(plan: str, *args: str) -> dict:
        result = platform.run("create", *args, stdin=plan)
        assert_that(result.returncode, equal_to(0), result.stderr)
        return platform.calls[-1]["body"]

    plan = '{"name": "Weekly", "steps": ["Write the report"]}'
    first = created(plan)
    with then("the same plan for the same message is the same request, though its step ids are new"):
        again = created(plan)
        assert_that(again["client_request_id"], equal_to(first["client_request_id"]))
        assert_that(again["draft"]["steps"][0]["id"], is_(not_(equal_to(first["draft"]["steps"][0]["id"]))))
    with then("another plan is another request, and an id given on purpose is used as given"):
        other = created('{"name": "Weekly", "steps": ["Write it shorter"]}')
        assert_that(other["client_request_id"], is_(not_(equal_to(first["client_request_id"]))))
        assert_that(created(plan, "--request-id=chosen")["client_request_id"], equal_to("chosen"))


def test_proposal_and_confirm_pass_the_proposal_on_with_the_grant(platform: _Platform) -> None:
    for args, method, path in (
        (("proposal", "p-1"), "GET", f"/agents/{_AGENT}/workflow-proposals/p-1"),
        (("confirm", "p-1"), "POST", f"/agents/{_AGENT}/workflow-proposals/p-1/confirmation"),
    ):
        result = platform.run(*args)
        assert_that(result.returncode, equal_to(0), result.stderr)
        assert_that(platform.calls[-1], has_entries(method=method, path=path, grant="grant-1"))


def test_the_instructions_ask_for_a_run_s_inputs_in_one_message() -> None:
    assert_that(
        " ".join(WORKFLOW_TOOL_INSTRUCTIONS.split()),
        contains_string("ask the person for every required input in one message, then `start` it"),
    )


def test_the_instructions_leave_the_proposal_s_link_to_agent_barn() -> None:
    instructions = " ".join(WORKFLOW_TOOL_INSTRUCTIONS.split())
    assert_that(
        instructions,
        contains_string("Agent Barn itself posts the proposal with its link in the conversation, so do not repeat"),
    )
    assert_that(instructions, contains_string("Share workflow and run links as they are"))
