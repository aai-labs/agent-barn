"""Workflow Proposals: an Agent proposes a workflow or a run in chat, and only the Member confirms it.

Agent Barn posts each proposal into the conversation it came from and does nothing until the Member it
was proposed for confirms it themselves: signed in on the web, or with a `confirm` reply in Slack that
Agent Barn reads from Slack. A newer proposal in the conversation replaces it, and it lapses after 30
minutes.
"""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from hamcrest import assert_that, contains_string, ends_with, equal_to, has_entries, is_not, starts_with
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session, col, select, text

from api.domains.chat_grants.contract import ChatOrigin
from api.domains.workflows.models import Workflow
from api.domains.workflows.proposal_models import WorkflowProposal
from api.domains.workflows.proposal_repository import WorkflowProposalRepository
from api.domains.workflows.proposal_service import confirms
from api.domains.workflows.run_service import WorkflowRunService
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.tests.core.givenpy import given, then, when
from api.tests.helpers.workflows import draft
from api.tests.integration.test_agent_workflow_routes import (
    GIVEN as ROUTE_GIVEN,
)
from api.tests.integration.test_agent_workflow_routes import (
    chat_headers,
    confirm_on_web,
    origins,
    proposals,
    second_agent,
    start_from_chat,
    url,
)
from api.tests.integration.test_workflow_approval_steps import DRAFT, REVIEW, _saved
from api.tests.integration.test_workflow_chat_news import SLACK_THREAD, SLACK_USER
from api.tests.integration.test_workflow_slack_decisions import GIVEN as SLACK_GIVEN
from api.tests.integration.test_workflow_slack_decisions import headers as slack_headers
from api.tests.integration.test_workflow_slack_decisions import in_slack
from api.tests.integration.test_workflows import create, member_headers


def page(context, proposal: dict, action: str = "") -> str:
    return f"/api/v1/organizations/{context.organization.id}/workflow-proposals/{proposal['id']}{action}"


def owner(context) -> dict:
    return {"Authorization": f"Bearer {context.access_token}"}


def proposed(context, headers: dict | None = None, **changes) -> dict:
    response, _ = start_from_chat(context, create(context), headers=headers, **changes)
    assert_that(response.status_code, equal_to(202), response.text)
    return response.json()


def state(context, proposal: dict) -> str:
    return context.client.get(page(context, proposal), headers=owner(context)).json()["state"]


# --- on the web ---


def test_only_the_member_it_was_proposed_for_sees_confirms_or_cancels_it() -> None:
    with given(ROUTE_GIVEN) as context:
        proposal = proposed(context)
        member = member_headers(context)

        with then("another Member of the Organization finds nothing"):
            for method, action in (("get", ""), ("post", "/confirm"), ("post", "/cancel")):
                response = getattr(context.client, method)(page(context, proposal, action), headers=member)
                assert_that(response.status_code, equal_to(404), f"{method} {action}")

        with then("nor does the Agent through another Member's grant"):
            read = context.ingest_client.get(
                url(context, f"/workflow-proposals/{proposal['id']}"), headers=chat_headers(context, context.member.id)
            )
            assert_that(read.status_code, equal_to(404))

        with then("the Member it was proposed for reads it, still pending"):
            response = context.client.get(page(context, proposal), headers=owner(context))
            assert_that(response.json(), has_entries(state="PENDING", kind="start_run", agent_name=context.agent.name))
            assert_that(origins(context), equal_to([]))


def test_confirming_needs_the_member_signed_in_not_an_api_key() -> None:
    with given(ROUTE_GIVEN) as context:
        proposal = proposed(context)
        key = context.client.post(
            "/api/v1/auth/me/api-keys", headers=owner(context), json={"name": "Agent", "access_mode": "FULL"}
        ).json()["token"]

        refused = confirm_on_web(context, proposal, {"Authorization": "Bearer " + key})

        assert_that(refused.status_code, equal_to(403), refused.text)
        assert_that(refused.json()["detail"], contains_string("signed in"))
        assert_that((state(context, proposal), origins(context)), equal_to(("PENDING", [])))


def test_a_newer_proposal_in_the_conversation_replaces_the_pending_one() -> None:
    with given(ROUTE_GIVEN) as context:
        first = proposed(context)
        second = proposed(context, title="Second")
        elsewhere = proposed(context, headers=chat_headers(context, thread="thread-8"))

        with then("only the newest in each conversation is pending"):
            assert_that(
                [state(context, item) for item in (first, second, elsewhere)],
                equal_to(["REPLACED", "PENDING", "PENDING"]),
            )

        with then("the replaced one can no longer be confirmed"):
            refused = confirm_on_web(context, first)
            assert_that(refused.status_code, equal_to(409))
            assert_that(refused.json()["detail"], contains_string("newer proposal"))
            assert_that(origins(context), equal_to([]))


def test_an_unconfirmed_proposal_lapses_after_30_minutes() -> None:
    with given(ROUTE_GIVEN) as context:
        proposal = proposed(context)
        created = datetime.fromisoformat(proposal["created_at"])
        assert_that(datetime.fromisoformat(proposal["expires_at"]) - created, equal_to(timedelta(minutes=30)))
        with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
            # Thirty minutes pass: PostgreSQL otherwise keeps a proposal's expiry from changing.
            session.connection().execute(text("SET LOCAL session_replication_role = replica"))
            session.connection().execute(
                text("UPDATE workflow_proposal SET expires_at = :at WHERE id = :id"),
                {"at": datetime.now(UTC) - timedelta(seconds=1), "id": proposal["id"]},
            )
            session.commit()

        refused = confirm_on_web(context, proposal)

        assert_that(refused.status_code, equal_to(409))
        assert_that(refused.json()["detail"], contains_string("lapsed"))
        assert_that((state(context, proposal), origins(context)), equal_to(("LAPSED", [])))


def test_a_cancelled_proposal_does_nothing() -> None:
    with given(ROUTE_GIVEN) as context:
        proposal = proposed(context)

        cancelled = context.client.post(page(context, proposal, "/cancel"), headers=owner(context))

        assert_that(cancelled.json(), has_entries(state="CANCELLED"))
        assert_that(confirm_on_web(context, proposal).status_code, equal_to(409))
        assert_that(
            context.client.post(page(context, proposal, "/cancel"), headers=owner(context)).status_code, equal_to(409)
        )
        assert_that(origins(context), equal_to([]))


def test_a_proposal_whose_work_failed_after_a_newer_one_came_is_replaced(monkeypatch) -> None:
    with given(SLACK_GIVEN) as context:
        first = proposed_in_slack(context)
        repository = context.injector.get(WorkflowProposalRepository)

        def newer_proposal_then_fail(*_args, **_kwargs):
            # While the first is being carried out, the Agent proposes again in the same thread.
            claimed = repository.get(UUID(first["id"]))
            assert claimed is not None
            newer = WorkflowProposal(
                **claimed.model_dump(
                    exclude={"id", "state", "decided_at", "confirmed_in", "slack_ts", "client_request_id"}
                ),
                client_request_id=uuid4(),
            )
            newer.request_hash = "newer"
            repository.propose(newer)
            raise HTTPException(409, "The Agent is not running")

        monkeypatch.setattr(context.injector.get(WorkflowRunService), "start", newer_proposal_then_fail)

        refused = confirm_on_web(context, first)

        with then("the Member sees why it failed"):
            assert_that(refused.status_code, equal_to(409), refused.text)
            assert_that(refused.json()["detail"], equal_to("The Agent is not running"))
        with then("the newer proposal stays the pending one, and the first one's Slack post says so"):
            assert_that(sorted(item.state for item in proposals(context)), equal_to(["PENDING", "REPLACED"]))
            assert_that(state(context, first), equal_to("REPLACED"))
            [(_, ts, updated)] = context.slack.updated
            assert_that(ts, equal_to("1790000001.000100"))
            assert_that(updated, contains_string("A newer proposal replaced this one; nothing was done."))
            assert_that(origins(context), equal_to([]))


def test_a_created_workflow_is_not_created_again_when_its_result_was_not_recorded(monkeypatch) -> None:
    with given(ROUTE_GIVEN) as context:
        response = context.ingest_client.post(
            url(context, "/workflows"), headers=chat_headers(context), json={"draft": draft()}
        )
        assert_that(response.status_code, equal_to(202), response.text)
        proposal = response.json()
        repository = context.injector.get(WorkflowProposalRepository)
        before = workflows_in(context)

        def lost(*_args, **_kwargs):
            raise RuntimeError("database went away")

        with when("the workflow is created but recording it on the proposal fails"):
            monkeypatch.setattr(repository, "record_result", lost)
            with pytest.raises(RuntimeError):
                confirm_on_web(context, proposal)
            monkeypatch.undo()

        with then("the proposal stays confirmed, and confirming again creates nothing more"):
            assert_that(state(context, proposal), equal_to("CONFIRMED"))
            again = confirm_on_web(context, proposal)
            assert_that(again.status_code, equal_to(200), again.text)
            assert_that(workflows_in(context), equal_to(before + 1))


def workflows_in(context) -> int:
    with Session(context.postgres_delegate.engine) as session:
        return len(session.exec(select(Workflow).where(col(Workflow.organization_id) == context.organization.id)).all())


def test_the_agent_cannot_confirm_a_web_chat_proposal() -> None:
    with given(ROUTE_GIVEN) as context:
        proposal = proposed(context)

        response = context.ingest_client.post(
            url(context, f"/workflow-proposals/{proposal['id']}/confirmation"), headers=chat_headers(context)
        )

        assert_that(response.status_code, equal_to(403), response.text)
        assert_that(response.json()["detail"], contains_string("on its card in Web Chat"))
        assert_that(response.json()["detail"], contains_string(proposal["page_url"]))
        assert_that(state(context, proposal), equal_to("PENDING"))


def test_postgresql_keeps_a_proposal_in_its_agent_s_scope_and_what_was_proposed_unchanged() -> None:
    with given(ROUTE_GIVEN) as context:
        proposal = proposed(context)
        other = second_agent(context)
        engine = context.injector.get(PostgresRepositoryDelegate).engine
        with then("it cannot move to another Agent's conversation or change what it proposes"):
            for statement in (
                "UPDATE workflow_proposal SET agent_id = :other WHERE id = :id",
                "UPDATE workflow_proposal SET payload = '{}'::jsonb WHERE id = :id",
                "UPDATE workflow_proposal SET location = 'chat-43' WHERE id = :id",
            ):
                with pytest.raises(DBAPIError, match="immutable"), engine.begin() as connection:
                    connection.execute(text(statement), {"id": proposal["id"], "other": str(other.id)})
        with then("a proposal for another Agent's Connection is refused"):
            with pytest.raises(DBAPIError, match="connection scope"), engine.begin() as connection:
                connection.execute(
                    text(
                        "INSERT INTO workflow_proposal (id, created_at, updated_at, agent_id, membership_id, "
                        "connection_id, location, kind, client_request_id, request_hash, payload, state, expires_at) "
                        "SELECT gen_random_uuid(), now(), now(), :other, membership_id, connection_id, 'x', kind, "
                        "gen_random_uuid(), 'h', payload, 'CANCELLED', now() FROM workflow_proposal WHERE id = :id"
                    ),
                    {"id": proposal["id"], "other": str(other.id)},
                )
        assert_that(len(proposals(context)), equal_to(1))


# --- in Slack ---


def proposed_in_slack(context, where: ChatOrigin | None = None, title: str = "Week 12") -> dict:
    response, _ = start_from_chat(
        context, _saved(context, DRAFT, REVIEW), headers=slack_headers(context, where=where), title=title
    )
    assert_that(response.status_code, equal_to(202), response.text)
    return response.json()


def slack_confirm(context, proposal: dict, message_ts: str | None, where: ChatOrigin | None = None):
    return context.ingest_client.post(
        url(context, f"/workflow-proposals/{proposal['id']}/confirmation"),
        headers=slack_headers(context, message_ts, where),
    )


def says(context, text_: str, user: str = SLACK_USER, channel: str = "C1", at: datetime | None = None, **extra):
    return context.slack.says(user, text_, channel=channel, at=at or datetime.now(UTC) + timedelta(seconds=5), **extra)


def test_agent_barn_posts_a_slack_proposal_in_its_thread_and_a_confirm_reply_starts_the_run() -> None:
    with given(SLACK_GIVEN) as context:
        proposal = proposed_in_slack(context)

        with then("Agent Barn posts it into the thread, naming the person, with what would run"):
            [(channel, thread, posted)] = context.slack.posted
            assert_that((channel, thread), equal_to(("C1", SLACK_THREAD)))
            assert_that(posted, starts_with(f"<@{SLACK_USER}> "))
            assert_that(posted, contains_string("proposes to start a run of *"))
            assert_that(posted, contains_string("“Week 12”"))
            assert_that(posted, contains_string("Reply `confirm` here to go ahead"))
            [_, actions] = context.slack.blocks[0]
            assert_that(actions["elements"][0]["url"], equal_to(proposal["page_url"]))

        with when("the person replies confirm and the Agent passes it on"):
            response = slack_confirm(context, proposal, says(context, "<@U0BOT> confirm"))

        with then("the run starts as theirs, from that thread"):
            assert_that(response.status_code, equal_to(200), response.text)
            assert_that(response.json(), has_entries(state="CONFIRMED", confirmed_in="slack"))
            assert_that(response.json()["result_url"], ends_with(f"workflowRun={response.json()['run_id']}"))
            [origin] = origins(context)
            assert_that(
                (origin.connection_id, origin.location, origin.thread, origin.membership_id),
                equal_to((context.slack_connection.id, "C1", SLACK_THREAD, context.organization_user.id)),
            )

        with then("the Slack post now says it was confirmed, and passing it on again changes nothing"):
            [(_, ts, updated)] = context.slack.updated
            assert_that(ts, equal_to("1790000001.000100"))
            assert_that(updated, contains_string("Confirmed. The run started:"))
            again = slack_confirm(context, proposal, says(context, "confirm"))
            assert_that(again.json()["run_id"], equal_to(response.json()["run_id"]))
            assert_that(len(origins(context)), equal_to(1))


def test_a_workflow_proposed_in_slack_lists_its_steps_and_inputs() -> None:
    with given(SLACK_GIVEN) as context:
        plan = draft()
        plan["steps"].append({"id": str(uuid4()), "name": "Check it", "type": "approval", "goal": "Numbers add up"})
        response = context.ingest_client.post(
            url(context, "/workflows"), headers=slack_headers(context), json={"draft": plan}
        )
        assert_that(response.status_code, equal_to(202), response.text)
        [(_, _, posted)] = context.slack.posted
        assert_that(posted, contains_string("proposes to create the workflow *Weekly report*:"))
        assert_that(posted, contains_string("1. Prepare report: Summarize the pipeline"))
        assert_that(posted, contains_string("2. Check it (Approval step): Numbers add up"))
        assert_that(posted, contains_string("Inputs: "))

        confirmed = slack_confirm(context, response.json(), says(context, "confirm"))

        assert_that(confirmed.json(), has_entries(state="CONFIRMED", confirmed_in="slack"))
        assert_that(confirmed.json()["result_url"], ends_with(f"?workflow={confirmed.json()['workflow_id']}"))


@pytest.mark.parametrize(
    ("reply", "why"),
    [
        ({"text_": "yes please"}, "does not say `confirm`"),
        ({"text_": "I confirm"}, "does not say `confirm`"),
        ({"text_": "confirm", "user": "U0SOMEONEELSE"}, "own reply"),
        ({"text_": "confirm", "bot_id": "B1"}, "own reply"),
        ({"text_": "confirm", "subtype": "message_changed"}, "own reply"),
        ({"text_": "confirm", "at": datetime.fromtimestamp(1789000000, UTC)}, "before the proposal"),
    ],
)
def test_only_the_member_s_own_confirm_reply_after_the_post_confirms(reply: dict, why: str) -> None:
    with given(SLACK_GIVEN) as context:
        proposal = proposed_in_slack(context)
        response = slack_confirm(context, proposal, says(context, **reply))
        assert_that(response.status_code, equal_to(403), response.text)
        assert_that(response.json()["detail"], contains_string(why))
        assert_that((state(context, proposal), origins(context)), equal_to(("PENDING", [])))


def test_a_reply_elsewhere_or_no_reply_confirms_nothing() -> None:
    with given(SLACK_GIVEN) as context:
        proposal = proposed_in_slack(context)
        reply = says(context, "confirm")
        with then("a grant resting on no message cannot confirm"):
            assert_that(slack_confirm(context, proposal, None).status_code, equal_to(403))
        with then("nor can a reply in another thread of the channel"):
            response = slack_confirm(context, proposal, reply, where=in_slack(context, thread="1779000099.000100"))
            assert_that(response.status_code, equal_to(403))
            assert_that(response.json()["detail"], contains_string("where Agent Barn posted"))
        assert_that((state(context, proposal), origins(context)), equal_to(("PENDING", [])))


def test_a_slack_proposal_can_be_confirmed_on_its_page_and_slack_shows_it() -> None:
    with given(SLACK_GIVEN) as context:
        proposal = proposed_in_slack(context)
        confirmed = confirm_on_web(context, proposal)
        assert_that(confirmed.json(), has_entries(state="CONFIRMED", confirmed_in="web"))
        [(channel, ts, updated)] = context.slack.updated
        assert_that((channel, ts), equal_to(("C1", "1790000001.000100")))
        assert_that(updated, contains_string("The run started:"))


def test_a_replaced_proposal_s_slack_post_stops_asking_for_a_confirm() -> None:
    with given(SLACK_GIVEN) as context:
        first = proposed_in_slack(context)
        second = proposed_in_slack(context, title="Week 13")

        [(channel, ts, updated)] = context.slack.updated
        assert_that((channel, ts), equal_to(("C1", "1790000001.000100")))
        assert_that(updated, contains_string("“Week 12”"))
        assert_that(updated, contains_string("A newer proposal replaced this one; nothing was done."))
        assert_that(updated, is_not(contains_string("Reply `confirm`")))
        assert_that((state(context, first), state(context, second)), equal_to(("REPLACED", "PENDING")))


def test_a_proposal_slack_does_not_take_is_withdrawn() -> None:
    with given(SLACK_GIVEN) as context:
        context.slack.post_error = "channel_not_found"
        response, _ = start_from_chat(context, _saved(context, DRAFT, REVIEW), headers=slack_headers(context))
        assert_that(response.status_code, equal_to(503), response.text)
        assert_that([item.state for item in proposals(context)], equal_to(["CANCELLED"]))


@pytest.mark.parametrize(
    ("reply", "confirmed"),
    [
        ("confirm", True),
        ("Confirmed!", True),
        ("<@U123> confirm, go", True),
        ("confirm-ish", False),
        ("I confirm", False),
        ("yes", False),
        ("confirms", False),
    ],
)
def test_only_a_reply_starting_with_confirm_confirms(reply: str, confirmed: bool) -> None:
    assert_that(confirms(reply), equal_to(confirmed))
