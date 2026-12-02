"""A linked Member decides at a run's Approval step by replying in Slack, where the run's news went.

The Agent only names the decision it understood; Agent Barn reads the Member's own reply from Slack and
decides only when that reply, written after the step started waiting, says so.
"""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from hamcrest import assert_that, contains_string, equal_to, none

from api.domains.agents.models import Agent
from api.domains.chat_grants.contract import CHAT_GRANT_HEADER, ChatGrantVerifier, ChatOrigin, ChattingMember
from api.domains.workflows.agent_service import decision_in
from api.tests.core.givenpy import given, then, when
from api.tests.integration.test_agent_workflow_routes import GIVEN as ROUTE_GIVEN
from api.tests.integration.test_agent_workflow_routes import INGEST_KEY, ChatGrants, start_from_chat, url
from api.tests.integration.test_workflow_approval_steps import DRAFT, PUBLISH, REVIEW, _complete, _run, _saved
from api.tests.integration.test_workflow_chat_news import SLACK_THREAD, SLACK_USER, a_linked_slack_member


class SlackGrants(ChatGrants):
    """Grants that also name the Slack message they rest on, as real Slack grants do."""

    def __init__(self, injector) -> None:
        super().__init__(injector)
        self.messages: dict[str, str] = {}

    def issue_for(self, user_id: UUID, agent_id: UUID, origin: ChatOrigin, message_ts: str | None) -> str:
        token = self.issue(user_id, agent_id, origin)
        if message_ts is not None:
            self.messages[token] = message_ts
        return token

    def verify(self, agent: Agent, grant: str) -> ChattingMember:
        return replace(super().verify(agent, grant), message_id=self.messages.get(grant))


def slack_grants(context) -> None:
    from injector import InstanceProvider

    context.chat_grants = SlackGrants(context.injector)
    context.injector.binder.bind(ChatGrantVerifier, to=InstanceProvider(context.chat_grants))


GIVEN = [*ROUTE_GIVEN, a_linked_slack_member, slack_grants]


def in_slack(context, thread: str | None = SLACK_THREAD, channel: str = "C1") -> ChatOrigin:
    return ChatOrigin(connection_id=context.slack_connection.id, location=channel, thread=thread)


def headers(context, message_ts: str | None = None, where: ChatOrigin | None = None) -> dict:
    token = context.chat_grants.issue_for(context.user.id, context.agent.id, where or in_slack(context), message_ts)
    return {"Authorization": f"Bearer {INGEST_KEY}", CHAT_GRANT_HEADER: token}


def waiting_in_slack(context, *steps: dict, thread: str | None = SLACK_THREAD, channel: str = "C1") -> str:
    """A run started from a Slack conversation (a channel thread by default), now waiting at its Approval step."""
    started_in = in_slack(context, thread=thread, channel=channel)
    response, _ = start_from_chat(context, _saved(context, *steps), headers=headers(context, where=started_in))
    assert_that(response.status_code, equal_to(202), response.text)
    run_id = response.json()["id"]
    _complete(context, run_id, "First draft")
    assert_that(_run(context, run_id)["step_approval"]["state"], equal_to("WAITING"))
    return run_id


def replies(context, text: str, user: str = SLACK_USER, late: bool = True, channel: str = "C1", **extra) -> str:
    """The person writes in the run's thread; by default after the step started waiting."""
    at = datetime.now(UTC) + (timedelta(seconds=5) if late else -timedelta(hours=1))
    return context.slack.says(user, text, channel=channel, at=at, **extra)


def decide(context, run_id: str, decision: str, message_ts: str | None, where: ChatOrigin | None = None):
    return context.ingest_client.post(
        url(context, f"/workflow-runs/{run_id}/decision"),
        headers=headers(context, message_ts, where),
        json={"decision": decision},
    )


def step_approval(context, run_id: str) -> dict:
    return _run(context, run_id)["step_approvals"][-1]


def test_a_reply_saying_approve_approves_the_step_as_the_member() -> None:
    with given(GIVEN) as context:
        run_id = waiting_in_slack(context, DRAFT, REVIEW, PUBLISH)
        ts = replies(context, "<@U0BOT> approve, numbers look right")
        response = decide(context, run_id, "approve", ts)
        assert_that(response.status_code, equal_to(200), response.text)
        decided = step_approval(context, run_id)
        assert_that(decided["state"], equal_to("APPROVED"))
        assert_that(decided["decided_by_user_id"], equal_to(str(context.user.id)))
        assert_that(decided["note"], equal_to("numbers look right"))


def test_changes_need_what_to_fix_and_send_the_step_back() -> None:
    with given(GIVEN) as context:
        run_id = waiting_in_slack(context, DRAFT, REVIEW)
        with when("the reply says changes but not what"):
            response = decide(context, run_id, "request_changes", replies(context, "changes"))
        with then("nothing is decided"):
            assert_that(response.status_code, equal_to(422), response.text)
            assert_that(step_approval(context, run_id)["state"], equal_to("WAITING"))
        with when("it says what to fix"):
            ts = replies(context, "changes: use last quarter's figures")
            response = decide(context, run_id, "request_changes", ts)
        with then("the step goes back with that note"):
            assert_that(response.status_code, equal_to(200), response.text)
            decided = step_approval(context, run_id)
            assert_that(decided["state"], equal_to("CHANGES_REQUESTED"))
            assert_that(decided["note"], equal_to("use last quarter's figures"))


@pytest.mark.parametrize(
    ("text", "user", "late", "extra", "why"),
    [
        ("reject: wrong quarter", SLACK_USER, True, {}, "does not say to approve"),
        ("looks good to me", SLACK_USER, True, {}, "does not say to approve"),
        ("approve", SLACK_USER, False, {}, "before the run started waiting"),
        ("approve", "U0SOMEONEELSE", True, {}, "own reply"),
        ("approve", SLACK_USER, True, {"bot_id": "B1"}, "own reply"),
        ("approve", SLACK_USER, True, {"subtype": "message_changed"}, "own reply"),
    ],
)
def test_the_agent_cannot_decide_without_the_members_own_reply_saying_so(text, user, late, extra, why) -> None:
    with given(GIVEN) as context:
        run_id = waiting_in_slack(context, DRAFT, REVIEW)
        response = decide(context, run_id, "approve", replies(context, text, user=user, late=late, **extra))
        assert_that(response.status_code, equal_to(403), response.text)
        assert_that(response.json()["detail"], contains_string(why))
        assert_that(step_approval(context, run_id)["state"], equal_to("WAITING"))


def test_no_reply_at_all_or_a_reply_elsewhere_decides_nothing() -> None:
    with given(GIVEN) as context:
        run_id = waiting_in_slack(context, DRAFT, REVIEW)
        ts = replies(context, "approve")
        with then("a grant resting on no Slack message cannot decide"):
            assert_that(decide(context, run_id, "approve", None).status_code, equal_to(403))
        with then("nor can a reply in another thread"):
            response = decide(context, run_id, "approve", ts, where=in_slack(context, thread="1779000099.000100"))
            assert_that(response.status_code, equal_to(403))
            assert_that(response.json()["detail"], contains_string("started from"))
        with then("and the step still waits"):
            assert_that(step_approval(context, run_id)["state"], equal_to("WAITING"))


def test_web_chat_members_decide_on_the_run_page() -> None:
    with given(GIVEN) as context:
        web = ChatOrigin(connection_id=context.connection.id, location="chat-42", thread="thread-7")
        response, _ = start_from_chat(context, _saved(context, DRAFT, REVIEW), headers=headers(context, where=web))
        run_id = response.json()["id"]
        _complete(context, run_id, "First draft")
        response = decide(context, run_id, "approve", "delivery-1", where=web)
        assert_that(response.status_code, equal_to(403), response.text)
        assert_that(response.json()["detail"], contains_string("/workflows?workflowRun="))


def test_a_run_not_waiting_at_an_approval_step_is_409() -> None:
    with given(GIVEN) as context:
        response, _ = start_from_chat(context, _saved(context, DRAFT, REVIEW), headers=headers(context))
        run_id = response.json()["id"]
        response = decide(context, run_id, "approve", replies(context, "approve"))
        assert_that(response.status_code, equal_to(409), response.text)


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("approve", ("approve", None)),
        ("Approved!", ("approve", None)),
        ("<@U123> approve looks good", ("approve", "looks good")),
        ("reject: wrong quarter", ("reject", "wrong quarter")),
        ("changes - fix the numbers &amp; tone", ("request_changes", "fix the numbers & tone")),
        ("request changes: shorter", ("request_changes", "shorter")),
        ("approve-ish", None),
        ("I approve", None),
        ("lgtm", None),
    ],
)
def test_only_the_first_words_of_a_reply_give_a_decision(text: str, said) -> None:
    assert_that(decision_in(text), equal_to(said) if said is not None else none())


def test_with_several_runs_waiting_in_the_thread_a_reply_decides_none() -> None:
    with given(GIVEN) as context:
        first = waiting_in_slack(context, DRAFT, REVIEW)
        second = waiting_in_slack(context, DRAFT, REVIEW)
        response = decide(context, first, "approve", replies(context, "approve"))
        with then("the reply could be about either run, so it goes to the run page"):
            assert_that(response.status_code, equal_to(409), response.text)
            assert_that(response.text, contains_string("Several runs wait"))
            assert_that(step_approval(context, first)["state"], equal_to("WAITING"))
            assert_that(step_approval(context, second)["state"], equal_to("WAITING"))


def test_with_several_runs_waiting_in_a_dm_a_reply_in_one_of_its_threads_decides_none() -> None:
    with given(GIVEN) as context:
        # Runs started in a direct message are decided anywhere in it, threads included.
        first = waiting_in_slack(context, DRAFT, REVIEW, thread=None, channel="D1")
        second = waiting_in_slack(context, DRAFT, REVIEW, thread=None, channel="D1")
        reply = replies(context, "approve", channel="D1")
        under_the_first = in_slack(context, thread="1779000003.000100", channel="D1")
        response = decide(context, second, "approve", reply, where=under_the_first)
        with then("the reply could still be about either run"):
            assert_that(response.status_code, equal_to(409), response.text)
            assert_that(response.text, contains_string("Several runs wait"))
            assert_that(step_approval(context, first)["state"], equal_to("WAITING"))
            assert_that(step_approval(context, second)["state"], equal_to("WAITING"))


def test_a_run_waiting_in_another_thread_of_the_channel_does_not_block_a_decision() -> None:
    with given(GIVEN) as context:
        run_id = waiting_in_slack(context, DRAFT, REVIEW)
        waiting_in_slack(context, DRAFT, REVIEW, thread="1779000002.000100")
        response = decide(context, run_id, "approve", replies(context, "approve"))
        assert_that(response.status_code, equal_to(200), response.text)
        assert_that(step_approval(context, run_id)["state"], equal_to("APPROVED"))
