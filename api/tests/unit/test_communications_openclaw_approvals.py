import json
import threading
import time
import urllib.error
import urllib.request
from types import ModuleType
from typing import Any

import pytest
from hamcrest import assert_that, contains_string, equal_to, has_entries, has_length, not_

from api.tests.unit.test_communications_runtime_adapter import _load_adapter

_SESSION = "connection:connection-1:user-1:thread-1"
_SESSION_KEY = f"agent:main:{_SESSION}"
_WAIT = 5


def _delivery(delivery_id: str, text: str = "tidy up", *, thread: str = "thread-1", **given) -> dict:
    metadata = {"approval_id": given.pop("approval_id")} if "approval_id" in given else {}
    return {
        "delivery_id": delivery_id,
        "connection_id": "connection-1",
        "envelope": {"text": text, "location": {"id": "user-1", "thread_id": thread}, "provider_metadata": metadata},
        **given,
    }


class _Pod:
    """The real adapter and its local listener, with Agent Barn and the runtime's reply faked."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.adapter: ModuleType = _load_adapter(monkeypatch)
        self.replies: list[dict] = []
        self.completed: dict[str, dict] = {}
        self.renewals: list[str] = []
        self.calls: list[str] = []
        self.finish = threading.Event()
        self.started: list[str] = []
        self.changed = threading.Condition()
        monkeypatch.setattr(self.adapter, "http_request", self._agent_barn)
        monkeypatch.setattr(self.adapter, "runtime_turn_request", self._runtime)
        self.server = self.adapter.live_events().serve(0)

    def _agent_barn(self, _method, url, *, headers, payload: Any = None, **_):
        del headers
        with self.changed:
            self.calls.append(url.rsplit("/", 1)[-1])
            if url.endswith("/replies"):
                self.replies.append({**payload, "delivery": url.split("/")[-2]})
            elif url.endswith("/complete"):
                self.completed[url.split("/")[-2]] = payload
            elif "/renew" in url:
                self.renewals.append(url.split("/deliveries/")[1])
            self.changed.notify_all()
        return {"cancel_requested": False} if "/renew" in url else None

    def _runtime(self, _url, *, payload, **_):
        with self.changed:
            self.started.append(payload["user"])
            self.changed.notify_all()
        assert self.finish.wait(_WAIT)
        return {"choices": [{"message": {"content": "done"}}]}

    def until(self, ready) -> None:
        with self.changed:
            assert self.changed.wait_for(ready, _WAIT), (self.replies, self.completed, self.renewals)

    def ask(self, command: str = "rm notes.md", *, choices=("once", "session", "deny"), **given) -> dict:
        """Ask as the plugin does, off the test's thread; `answer` fills in when the adapter responds."""
        body = {"session_key": _SESSION_KEY, "command": command, "choices": list(choices), "timeout_ms": 4_000, **given}
        outcome: dict = {}

        def post() -> None:
            request = urllib.request.Request(
                f"http://127.0.0.1:{self.server.server_address[1]}/approval", data=json.dumps(body).encode()
            )
            try:
                with urllib.request.urlopen(request, timeout=_WAIT) as response:
                    outcome["answer"] = json.loads(response.read())["choice"]
            except urllib.error.HTTPError as exc:
                outcome["status"] = exc.code

        outcome["thread"] = threading.Thread(target=post, daemon=True)
        outcome["thread"].start()
        return outcome

    def asked(self, count: int = 1) -> dict:
        self.until(lambda: len([reply for reply in self.replies if reply.get("approval")]) >= count)
        return [reply for reply in self.replies if reply.get("approval")][-1]


@pytest.fixture
def pod(monkeypatch: pytest.MonkeyPatch):
    running = _Pod(monkeypatch)
    yield running
    running.finish.set()
    running.server.shutdown()
    running.server.server_close()


def _start(pod: _Pod) -> None:
    pod.adapter.run_delivery(_delivery("delivery-1"))
    pod.until(lambda: pod.started)


def test_a_question_is_posted_in_the_conversation_and_its_answer_reaches_the_plugin(pod: _Pod) -> None:
    _start(pod)
    outcome = pod.ask()
    question = pod.asked()

    pod.adapter.run_delivery(_delivery("delivery-2", "once", approval_id=question["approval"]["approval_id"]))
    outcome["thread"].join(_WAIT)

    assert_that(outcome["answer"], equal_to("once"))
    assert_that(question, has_entries(delivery="delivery-1", text=contains_string("rm notes.md")))
    assert_that(question["approval"], has_entries(command="rm notes.md", choices=["once", "session", "deny"]))
    assert_that(question["approval"]["choice_labels"], has_entries(session="Allow for this conversation"))
    assert_that(pod.completed, equal_to({"delivery-2": {"succeeded": True}}))


@pytest.mark.parametrize(
    ("typed", "choice"),
    [
        ("approve", "once"),
        ("Allow for this conversation", "session"),
        ("deny", "deny"),
        ("<@U1> approve", "once"),
    ],
)
def test_a_typed_answer_counts(pod: _Pod, typed: str, choice: str) -> None:
    _start(pod)
    outcome = pod.ask()
    pod.asked()

    pod.adapter.run_delivery(_delivery("delivery-2", typed))
    outcome["thread"].join(_WAIT)

    assert_that(outcome["answer"], equal_to(choice))


def test_the_answer_agent_barn_read_from_an_email_wins_over_the_framed_text(pod: _Pod) -> None:
    _start(pod)
    outcome = pod.ask()
    pod.asked()

    pod.adapter.run_delivery(_delivery("delivery-2", "You have received the email below", answer="approve"))
    outcome["thread"].join(_WAIT)

    assert_that(outcome["answer"], equal_to("once"))


@pytest.mark.parametrize("typed", ["what does it do?", "allow for this conversation"])
def test_anything_that_was_not_offered_keeps_the_question_open(pod: _Pod, typed: str) -> None:
    _start(pod)
    outcome = pod.ask(choices=("once", "deny"))
    pod.asked()

    pod.adapter.run_delivery(_delivery("delivery-2", typed))
    assert_that(pod.replies[-1], has_entries(delivery="delivery-2", text="Please reply with one of: approve, deny"))
    pod.adapter.run_delivery(_delivery("delivery-3", "deny"))
    outcome["thread"].join(_WAIT)

    assert_that(outcome["answer"], equal_to("deny"))


def test_an_unanswered_question_ends_and_its_button_no_longer_works(pod: _Pod) -> None:
    _start(pod)
    outcome = pod.ask(timeout_ms=100)
    question = pod.asked()
    outcome["thread"].join(_WAIT)

    pod.adapter.run_delivery(_delivery("delivery-2", "once", approval_id=question["approval"]["approval_id"]))

    assert_that(outcome["answer"], equal_to(None))
    assert_that(pod.replies[-1]["text"], equal_to("No command is waiting for approval."))
    assert_that(pod.adapter._PENDING_APPROVALS, equal_to({}))


def test_the_button_of_an_earlier_question_cannot_answer_the_next_one(pod: _Pod) -> None:
    _start(pod)
    first = pod.ask()
    old = pod.asked()["approval"]["approval_id"]
    pod.adapter.run_delivery(_delivery("delivery-2", "deny"))
    first["thread"].join(_WAIT)
    second = pod.ask("rm -r reports")
    pod.asked(2)

    pod.adapter.run_delivery(_delivery("delivery-3", "once", approval_id=old))

    assert_that(pod.replies[-1]["text"], equal_to("That approval is no longer active."))
    assert_that(second, not_(has_entries(answer="once")))


def test_a_question_ends_when_the_turn_stops(pod: _Pod) -> None:
    _start(pod)
    outcome = pod.ask()
    pod.asked()

    pod.adapter.request_local_cancel("delivery-1")
    outcome["thread"].join(_WAIT)

    assert_that(outcome["answer"], equal_to(None))


def test_a_question_ends_when_the_plugin_hangs_up(pod: _Pod) -> None:
    _start(pod)
    connection = pod.adapter.http.client.HTTPConnection("127.0.0.1", pod.server.server_address[1])
    body = {"session_key": _SESSION_KEY, "command": "ls", "choices": ["once", "deny"], "timeout_ms": 60_000}
    connection.request("POST", "/approval", body=json.dumps(body))
    pod.asked()

    connection.close()

    deadline = time.monotonic() + _WAIT
    while pod.adapter._PENDING_APPROVALS and time.monotonic() < deadline:
        time.sleep(0.02)
    assert_that(pod.adapter._PENDING_APPROVALS, equal_to({}))


@pytest.mark.parametrize(
    "given",
    [{"session_key": "agent:main:openai-user:workflow-1"}, {"choices": ["always"]}, {"command": ""}],
    ids=["workflow", "unknown-choice", "no-command"],
)
def test_a_question_that_cannot_be_asked_is_turned_away(pod: _Pod, given: dict) -> None:
    _start(pod)
    outcome = pod.ask(**given)
    outcome["thread"].join(_WAIT)

    assert_that(outcome["status"], equal_to(404 if "session_key" in given else 400))
    assert_that(pod.replies, equal_to([]))


def test_the_thread_is_released_while_waiting_and_held_again_after_the_answer(pod: _Pod) -> None:
    _start(pod)
    outcome = pod.ask()
    pod.asked()
    pod.until(lambda: "delivery-1/renew?awaiting_input=true" in pod.renewals)

    pod.adapter.run_delivery(_delivery("delivery-2", "approve"))
    outcome["thread"].join(_WAIT)

    assert_that(pod.renewals[-1], equal_to("delivery-1/renew?awaiting_input=false&approval_answered=true"))


def test_the_thread_is_released_only_once_the_question_is_posted(pod: _Pod) -> None:
    _start(pod)
    pod.calls.clear()
    pod.adapter._CLAIM_WAKE.clear()

    pod.ask()

    pod.until(lambda: "renew?awaiting_input=true" in pod.calls)
    assert_that(pod.calls[:2], equal_to(["replies", "renew?awaiting_input=true"]))
    assert_that(pod.adapter._CLAIM_WAKE.wait(_WAIT), equal_to(True))


def test_another_conversation_is_not_held_up_by_a_waiting_question(pod: _Pod) -> None:
    _start(pod)
    pod.ask()
    pod.asked()

    pod.adapter.run_delivery(_delivery("delivery-2", thread="thread-2"))

    pod.until(lambda: len(pod.started) == 2)
    assert_that(pod.started, has_length(2))


def test_waiting_for_a_person_does_not_use_up_the_turns_time(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = _load_adapter(monkeypatch)
    clock = [0.0]
    monkeypatch.setattr(adapter.time, "monotonic", lambda: clock[0])
    adapter.IN_FLIGHT.begin("delivery-1")

    adapter.IN_FLIGHT.wait_started("delivery-1")
    clock[0] = 200.0
    while_waiting = adapter.IN_FLIGHT.waited("delivery-1")
    adapter.IN_FLIGHT.wait_ended("delivery-1")
    clock[0] = 500.0

    assert_that((while_waiting, adapter.IN_FLIGHT.waited("delivery-1")), equal_to((200.0, 200.0)))
