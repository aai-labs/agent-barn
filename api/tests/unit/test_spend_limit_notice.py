"""A turn stopped by a model spend limit must tell the person chatting why (AF-337).

The runtime cannot be relied on to carry the reason out: OpenClaw rewrites an
error into its own billing text and Hermes aborts the turn. So the in-pod proxy
answers a refused chat completion with the notice as an ordinary reply, which native
chat posts in the channel, and records the refusal. The adapter in the same container
reports a Web Chat turn that hit the limit as SPEND_LIMIT_REACHED, whether the turn
failed or ended with the notice, and Communications shows the notice under the message.
"""

import json
import os
import time

import pytest
from hamcrest import assert_that, contains_exactly, equal_to, has_entries, is_, starts_with

from api.domains.communications.error_details import normalize_communication_error
from api.tests.unit.test_agent_llm_error_proxy import BUDGET_BODY, UNKNOWN_MODEL_BODY, _post, _proxy, _upstream
from api.tests.unit.test_communications_runtime_adapter import _DELIVERY, _fake_urlopen, _load_adapter

SPEND_LIMIT_NOTICE = (
    "A model spend limit has been reached, so this agent cannot reply right now. "
    "Contact your administrator to raise it or wait for the limit to renew."
)


@pytest.fixture
def marker(tmp_path, monkeypatch):
    path = tmp_path / "llm-terminal-error.json"
    monkeypatch.setenv("AGENTBARN_LLM_ERROR_MARKER", str(path))
    return path


def write_marker(path, *, at: float, code: str = "SPEND_LIMIT_REACHED", reply: str | None = None) -> None:
    replies = [] if reply is None else [{"code": code, "text": reply, "at": at}]
    path.write_text(json.dumps({"code": code, "at": at, "replies": replies}))


# On credit the proxies record CREDIT_EXHAUSTED instead (AF-381); Web Chat treats both alike.
SPENT_CODES = pytest.mark.parametrize("code", ["SPEND_LIMIT_REACHED", "CREDIT_EXHAUSTED"])


# --- the in-pod proxy records why it refused --------------------------------------


@pytest.mark.parametrize("runtime", ["hermes", "openclaw"])
def test_a_spend_limit_refusal_is_recorded_for_the_adapter(runtime, marker):
    with _upstream(429, BUDGET_BODY) as target, _proxy(runtime, target) as proxy:
        before = time.time()
        _post(proxy)
    recorded = json.loads(marker.read_text())
    assert_that(recorded["code"], equal_to("SPEND_LIMIT_REACHED"))
    assert_that(recorded["at"] >= before - 1, is_(True))


@pytest.mark.parametrize("runtime", ["hermes", "openclaw"])
def test_other_provider_errors_leave_no_record(runtime, marker):
    with _upstream(400, UNKNOWN_MODEL_BODY) as target, _proxy(runtime, target) as proxy:
        _post(proxy)
    assert_that(marker.exists(), is_(False))


# --- the adapter reports it when the turn fails -----------------------------------


def completions(calls):
    return [payload for url, payload in calls if url.endswith("/complete")]


def stub_openclaw_turn(monkeypatch, adapter, fake_http_request):
    def fake_turn(url, *, headers, payload, timeout, on_connected, waited):
        return fake_http_request("POST", url, headers=headers, payload=payload, timeout=timeout)

    monkeypatch.setattr(adapter, "http_request", fake_http_request)
    monkeypatch.setattr(adapter, "runtime_turn_request", fake_turn)


@SPENT_CODES
def test_an_openclaw_turn_stopped_by_the_limit_is_reported_as_such(monkeypatch, marker, code):
    adapter = _load_adapter(monkeypatch, runtime_kind="openclaw")
    calls = []

    def fake_http_request(method, url, *, headers, payload=None, timeout=None):
        calls.append((url, payload))
        if url.endswith("/v1/chat/completions"):
            # The proxy refused a model call during this turn; OpenClaw then
            # answered with its own, unrelated error.
            write_marker(marker, at=time.time(), code=code)
            raise RuntimeError("HTTP 402: returned a billing error")

    stub_openclaw_turn(monkeypatch, adapter, fake_http_request)
    adapter.run_delivery_chat_completions(_DELIVERY)

    assert_that(completions(calls), contains_exactly(has_entries(succeeded=False, error_code=code)))


def replies(calls):
    return [payload for url, payload in calls if url.endswith("/replies")]


@SPENT_CODES
def test_an_openclaw_turn_answered_with_the_notice_is_still_a_spend_limit_failure(monkeypatch, marker, code):
    """The proxy answered the refused call with the notice as a reply so native chat can
    post it; Web Chat must keep it as a failure under the message, not an Agent reply."""
    adapter = _load_adapter(monkeypatch, runtime_kind="openclaw")
    calls = []

    def fake_http_request(method, url, *, headers, payload=None, timeout=None):
        calls.append((url, payload))
        if url.endswith("/v1/chat/completions"):
            write_marker(marker, at=time.time(), code=code, reply=SPEND_LIMIT_NOTICE)
            return {"choices": [{"message": {"content": SPEND_LIMIT_NOTICE}}]}
        return None

    stub_openclaw_turn(monkeypatch, adapter, fake_http_request)
    adapter.run_delivery_chat_completions(_DELIVERY)

    assert_that(replies(calls), equal_to([]))
    assert_that(completions(calls), contains_exactly(has_entries(succeeded=False, error_code=code)))


@SPENT_CODES
def test_a_hermes_run_completed_with_the_notice_is_still_a_spend_limit_failure(monkeypatch, marker, code):
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes")
    calls = []

    def fake_http_request(method, url, *, headers, payload=None, timeout=None):
        calls.append((url, payload))
        if url.endswith("/v1/runs"):
            write_marker(marker, at=time.time(), code=code, reply=SPEND_LIMIT_NOTICE)
            return {"run_id": "run-1"}
        return None

    monkeypatch.setattr(adapter, "http_request", fake_http_request)
    monkeypatch.setattr(
        adapter.urllib.request, "urlopen", _fake_urlopen([("run.completed", {"text": SPEND_LIMIT_NOTICE})])
    )
    adapter._run_and_drain(_DELIVERY, adapter.session_key_for(_DELIVERY))

    assert_that(replies(calls), equal_to([]))
    assert_that(completions(calls), contains_exactly(has_entries(succeeded=False, error_code=code)))


@pytest.mark.parametrize(
    ("answer", "refused_ago", "code"),
    [
        (f"Let me check that first.\n\n{SPEND_LIMIT_NOTICE}", 0, "SPEND_LIMIT_REACHED"),
        ("The report is ready.", 0, None),
        (f'The channel says "{SPEND_LIMIT_NOTICE}"', 0, None),
        (SPEND_LIMIT_NOTICE, 3600, None),
    ],
    ids=["after other text", "recovered", "quoted", "from an earlier turn"],
)
def test_only_a_turn_that_ends_with_the_sentence_the_relay_gave_it_fails(
    monkeypatch, marker, answer, refused_ago, code
):
    adapter = _load_adapter(monkeypatch, runtime_kind="openclaw")
    calls = []

    def fake_http_request(method, url, *, headers, payload=None, timeout=None):
        calls.append((url, payload))
        if url.endswith("/v1/chat/completions"):
            write_marker(marker, at=time.time() - refused_ago, reply=SPEND_LIMIT_NOTICE)
            return {"choices": [{"message": {"content": answer}}]}
        return None

    stub_openclaw_turn(monkeypatch, adapter, fake_http_request)
    adapter.run_delivery_chat_completions(_DELIVERY)

    assert_that([reply["text"] for reply in replies(calls)], equal_to([] if code else [answer]))
    (completion,) = completions(calls)
    assert_that((completion["succeeded"], completion.get("error_code")), equal_to((code is None, code)))


def test_an_ordinary_successful_turn_still_posts_its_reply(monkeypatch, marker):
    adapter = _load_adapter(monkeypatch, runtime_kind="openclaw")
    calls = []

    def fake_http_request(method, url, *, headers, payload=None, timeout=None):
        calls.append((url, payload))
        if url.endswith("/v1/chat/completions"):
            return {"choices": [{"message": {"content": "hello"}}]}
        return None

    stub_openclaw_turn(monkeypatch, adapter, fake_http_request)
    adapter.run_delivery_chat_completions(_DELIVERY)

    assert_that([reply.get("text") for reply in replies(calls)], equal_to(["hello"]))
    assert_that(completions(calls), contains_exactly(has_entries(succeeded=True)))


def test_a_refusal_from_an_earlier_turn_is_not_blamed_for_this_one(monkeypatch, marker):
    adapter = _load_adapter(monkeypatch, runtime_kind="openclaw")
    write_marker(marker, at=time.time() - 3600)
    calls = []

    def fake_http_request(method, url, *, headers, payload=None, timeout=None):
        calls.append((url, payload))
        if url.endswith("/v1/chat/completions"):
            raise RuntimeError("HTTP 500: internal error")

    stub_openclaw_turn(monkeypatch, adapter, fake_http_request)
    adapter.run_delivery_chat_completions(_DELIVERY)

    assert_that(completions(calls), contains_exactly(has_entries(succeeded=False, error_code="RuntimeError")))


@SPENT_CODES
def test_a_hermes_run_stopped_by_the_limit_is_reported_as_such(monkeypatch, marker, code):
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes")
    calls = []

    def fake_http_request(method, url, *, headers, payload=None, timeout=None):
        calls.append((url, payload))
        if url.endswith("/v1/runs"):
            write_marker(marker, at=time.time(), code=code)
            return {"run_id": "run-1"}
        return None

    monkeypatch.setattr(adapter, "http_request", fake_http_request)
    monkeypatch.setattr(
        adapter.urllib.request,
        "urlopen",
        _fake_urlopen([("run.failed", {"error": "Error code: 402 - billing"})]),
    )
    adapter._run_and_drain(_DELIVERY, adapter.session_key_for(_DELIVERY))

    assert_that(completions(calls), contains_exactly(has_entries(succeeded=False, error_code=code)))


def test_no_record_at_all_keeps_the_runtimes_own_error(monkeypatch, marker):
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes")
    calls = []

    def fake_http_request(method, url, *, headers, payload=None, timeout=None):
        calls.append((url, payload))
        return {"run_id": "run-1"} if url.endswith("/v1/runs") else None

    monkeypatch.setattr(adapter, "http_request", fake_http_request)
    monkeypatch.setattr(adapter.urllib.request, "urlopen", _fake_urlopen([("run.failed", {"error": "boom"})]))
    adapter._run_and_drain(_DELIVERY, adapter.session_key_for(_DELIVERY))

    assert_that(
        completions(calls),
        equal_to([{"succeeded": False, "error_code": "RuntimeError", "error_message": "boom"}]),
    )


# --- Communications turns the code into the notice --------------------------------


def test_the_code_becomes_the_spend_limit_notice_and_is_not_retried():
    normalized = normalize_communication_error(
        error_code="SPEND_LIMIT_REACHED",
        error_message="HTTP 402: returned a billing error — your API key has run out of credits",
        operation="runtime_processing",
    )
    assert_that(normalized.code, equal_to("SPEND_LIMIT_REACHED"))
    # Said plainly, without "(HTTP 402, ...)": this is read by the person chatting.
    assert_that(normalized.summary, equal_to(SPEND_LIMIT_NOTICE))
    assert normalized.details is not None
    assert_that(normalized.details.retryable, is_(False))


def test_running_out_of_credit_becomes_the_add_credit_notice_and_is_not_retried():
    normalized = normalize_communication_error(
        error_code="CREDIT_EXHAUSTED",
        error_message="HTTP 402: returned a billing error — your API key has run out of credits",
        operation="runtime_processing",
    )
    assert_that(normalized.code, equal_to("CREDIT_EXHAUSTED"))
    assert_that(
        normalized.summary,
        equal_to(
            "This organization has used all its credit, so this agent cannot reply right now. "
            "Ask the organization's owner to add more credit."
        ),
    )
    assert normalized.details is not None
    assert_that(normalized.details.retryable, is_(False))


@pytest.mark.parametrize(
    ("code", "summary", "retryable"),
    [
        (
            "MODEL_KEY_REJECTED",
            (
                "The model service rejected this agent's access key, so it cannot reply right now. "
                "Ask your administrator to check the agent's model setup."
            ),
            False,
        ),
        (
            "MODEL_ACCESS_DENIED",
            (
                "The model service denied this agent access to its model, so it cannot reply right now. "
                "Ask your administrator to check which models the agent may use."
            ),
            False,
        ),
        (
            "MODEL_UNAVAILABLE",
            "The model service is not responding, so this agent could not reply. Try again in a few minutes.",
            True,
        ),
        (
            "MODEL_CREDIT_EXHAUSTED",
            "The model provider's account has run out of credit. Ask a Platform Administrator to add credit.",
            False,
        ),
        (
            "MODEL_NOT_FOUND",
            (
                "The model this agent uses isn't available, so it cannot reply right now. "
                "Ask your administrator to check the agent's model setup."
            ),
            False,
        ),
        (
            "MODEL_BUSY",
            "The model service is busy right now, so this agent could not reply. Try again in a few minutes.",
            True,
        ),
    ],
)
def test_a_failed_model_call_becomes_plain_words_and_only_a_passing_failure_is_retried(code, summary, retryable):
    normalized = normalize_communication_error(
        error_code=code, error_message="HTTP 502: upstream unreachable", operation="runtime_processing"
    )
    assert_that(normalized.code, equal_to(code))
    assert_that(normalized.summary, equal_to(summary))
    assert normalized.details is not None
    assert_that(normalized.details.retryable, is_(retryable))


def test_a_hermes_run_that_failed_on_an_unreachable_model_is_reported_as_such(monkeypatch, marker):
    adapter = _load_adapter(monkeypatch, runtime_kind="hermes")
    calls = []

    def fake_http_request(method, url, *, headers, payload=None, timeout=None):
        calls.append((url, payload))
        if url.endswith("/v1/runs"):
            write_marker(marker, at=time.time(), code="MODEL_UNAVAILABLE")
            return {"run_id": "run-1"}
        return None

    monkeypatch.setattr(adapter, "http_request", fake_http_request)
    monkeypatch.setattr(
        adapter.urllib.request,
        "urlopen",
        _fake_urlopen([("run.failed", {"error": "Error code: 502 - upstream unreachable"})]),
    )
    adapter._run_and_drain(_DELIVERY, adapter.session_key_for(_DELIVERY))

    assert_that(completions(calls), contains_exactly(has_entries(succeeded=False, error_code="MODEL_UNAVAILABLE")))


def test_a_genuine_provider_billing_error_keeps_its_own_notice():
    normalized = normalize_communication_error(
        error_code="RuntimeError", error_message="HTTP 402: insufficient credits", operation="runtime_processing"
    )
    assert_that(normalized.summary or "", starts_with("The provider reports exhausted credits"))


def test_the_marker_path_is_shared_by_proxy_and_adapter():
    """Both sides must agree on the default, or the record is written where nobody reads."""
    from pathlib import Path

    scripts = Path(__file__).parents[2] / "domains" / "agents" / "scripts"
    default = "/tmp/agentbarn-llm-terminal-error.json"
    for script in ("hermes/healthz-server.py", "openclaw/healthz-server.js", "communications-runtime-adapter.py"):
        assert_that(default in (scripts / script).read_text(), is_(True), script)
    assert_that(os.path.basename(default), equal_to("agentbarn-llm-terminal-error.json"))


@pytest.mark.parametrize(
    "content",
    ['{"code": "SPEND_LIMIT_REACHED", "at": "soon"}', '{"code": "SPEND_LIMIT_REACHED", "at": [1]}', "[1, 2]", "{"],
)
def test_a_malformed_record_is_ignored_rather_than_breaking_the_turn(monkeypatch, marker, content):
    """The runtime shares the container and could leave anything in the file; the
    delivery must still complete with the runtime's own error."""
    adapter = _load_adapter(monkeypatch, runtime_kind="openclaw")
    calls = []

    def fake_http_request(method, url, *, headers, payload=None, timeout=None):
        calls.append((url, payload))
        if url.endswith("/v1/chat/completions"):
            marker.write_text(content)
            raise RuntimeError("HTTP 500: internal error")

    stub_openclaw_turn(monkeypatch, adapter, fake_http_request)
    adapter.run_delivery_chat_completions(_DELIVERY)

    assert_that(completions(calls), contains_exactly(has_entries(succeeded=False, error_code="RuntimeError")))


@pytest.mark.parametrize("given", ["text", [1], [{"code": "X", "text": "hello", "at": "soon"}], [{"text": "hello"}]])
def test_malformed_replies_in_the_record_leave_the_turn_successful(monkeypatch, marker, given):
    adapter = _load_adapter(monkeypatch, runtime_kind="openclaw")
    calls = []

    def fake_http_request(method, url, *, headers, payload=None, timeout=None):
        calls.append((url, payload))
        if url.endswith("/v1/chat/completions"):
            marker.write_text(json.dumps({"code": "X", "at": time.time(), "replies": given}))
            return {"choices": [{"message": {"content": "hello"}}]}
        return None

    stub_openclaw_turn(monkeypatch, adapter, fake_http_request)
    adapter.run_delivery_chat_completions(_DELIVERY)

    assert_that(completions(calls), contains_exactly({"succeeded": True}))
