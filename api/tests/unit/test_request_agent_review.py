"""The pull request workflow's review request: what Agent Barn receives, and when the step fails."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from hamcrest import assert_that, contains_string, equal_to, has_entries, has_length, not_

from api.domains.agent_webhooks.models import WebhookInvocationCreate
from api.request_agent_review import main
from api.tests.core.givenpy import LambdaWith, given, then, when

_SHA = "0123456789abcdef0123456789abcdef01234567"
_INVOCATION = "11111111-2222-3333-4444-555555555555"
_TOKEN = "abwh_test-token"


def webhook_answers(status, body):
    def step(context):
        context.requests = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                pass

            def do_POST(self) -> None:
                raw = self.rfile.read(int(self.headers["Content-Length"]))
                context.requests.append({"headers": dict(self.headers), "body": json.loads(raw)})
                self.send_response(status)
                self.end_headers()
                self.wfile.write(body if isinstance(body, bytes) else json.dumps(body).encode())

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        context.url = f"http://127.0.0.1:{server.server_address[1]}/agent-hooks/v1/webhook"

        def stop():
            server.shutdown()
            server.server_close()

        return LambdaWith(lambda: None, stop)

    return step


def workflow_environment(monkeypatch, **overrides):
    def step(context):
        values = {
            "AGENT_BARN_WEBHOOK_URL": context.url,
            "AGENT_BARN_WEBHOOK_SECRET": _TOKEN,
            "REPOSITORY": "aai-labs/agent-barn",
            "PR_NUMBER": "650",
            "HEAD_SHA": _SHA,
        } | overrides
        for name, value in values.items():
            monkeypatch.setenv(name, value)

    return step


def accepted(status="SUBMITTED", duplicate=False):
    return {"invocation_id": _INVOCATION, "status": status, "duplicate": duplicate}


def test_requests_one_review_of_the_pull_request_commit(monkeypatch, capsys):
    with given([webhook_answers(202, accepted()), workflow_environment(monkeypatch)]) as context:
        with when("the workflow asks for a review"):
            exit_code = main()

        with then("the step passes and names the invocation"):
            assert_that(exit_code, equal_to(0))
            assert_that(capsys.readouterr().out, contains_string(_INVOCATION))

        with then("Agent Barn receives one authenticated request it can accept"):
            assert_that(context.requests, has_length(1))
            request = context.requests[0]
            assert_that(
                request["headers"],
                has_entries({"Authorization": f"Bearer {_TOKEN}", "X-Agentbarn-Webhook-Version": "1"}),
            )
            payload = WebhookInvocationCreate.model_validate(request["body"])
            assert_that(payload.event_id, equal_to(f"aai-labs/agent-barn#650@{_SHA}"))
            assert_that(payload.prompt, contains_string("https://github.com/aai-labs/agent-barn/pull/650"))
            assert_that(payload.prompt, contains_string(_SHA))


def test_a_repeat_for_the_same_commit_passes(monkeypatch, capsys):
    with given([webhook_answers(202, accepted(duplicate=True)), workflow_environment(monkeypatch)]):
        with when("the workflow is run again"):
            exit_code = main()

        with then("the step passes and says the review was already requested"):
            assert_that(exit_code, equal_to(0))
            assert_that(capsys.readouterr().out, contains_string("already requested"))


@pytest.mark.parametrize("status", ["DISPATCH_FAILED", "RECEIVED"])
def test_fails_when_the_agent_did_not_take_the_job(monkeypatch, capsys, status):
    with given([webhook_answers(202, accepted(status)), workflow_environment(monkeypatch)]):
        with when("the workflow asks for a review"):
            exit_code = main()

        with then("the step fails with the status and invocation"):
            output = capsys.readouterr().out
            assert_that(exit_code, equal_to(1))
            assert_that(output, contains_string(status))
            assert_that(output, contains_string(_INVOCATION))


@pytest.mark.parametrize(
    "status,body,reason",
    [
        (401, {"detail": "Webhook authentication failed"}, "401"),
        (429, {"detail": "Too many webhook requests"}, "429"),
        (200, b"<html>maintenance</html>", "unexpected answer"),
        (200, [], "unexpected answer"),
        (200, {"status": "SUBMITTED"}, "unexpected answer"),
    ],
)
def test_fails_when_agent_barn_does_not_confirm(monkeypatch, capsys, status, body, reason):
    with given([webhook_answers(status, body), workflow_environment(monkeypatch)]):
        with when("the workflow asks for a review"):
            exit_code = main()

        with then("the step fails with the reason and never prints the token"):
            output = capsys.readouterr().out
            assert_that(exit_code, equal_to(1))
            assert_that(output, contains_string(reason))
            assert_that(output, not_(contains_string(_TOKEN)))


def test_fails_when_agent_barn_cannot_be_reached(monkeypatch, capsys):
    with given([webhook_answers(202, accepted())]) as context:
        url = context.url
    with given([lambda context: setattr(context, "url", url), workflow_environment(monkeypatch)]):
        with when("the workflow asks for a review"):
            exit_code = main()

        with then("the step fails with the reason"):
            assert_that(exit_code, equal_to(1))
            assert_that(capsys.readouterr().out, contains_string("not requested"))


@pytest.mark.parametrize("name", ["AGENT_BARN_WEBHOOK_URL", "AGENT_BARN_WEBHOOK_SECRET"])
def test_fails_without_sending_when_a_secret_is_not_set(monkeypatch, capsys, name):
    with given([webhook_answers(202, accepted()), workflow_environment(monkeypatch, **{name: ""})]) as context:
        with when("the workflow asks for a review"):
            exit_code = main()

        with then("the step names the missing secret and sends nothing"):
            assert_that(exit_code, equal_to(1))
            assert_that(capsys.readouterr().out, contains_string(name))
            assert_that(context.requests, has_length(0))
