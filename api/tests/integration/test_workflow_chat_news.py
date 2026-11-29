"""News of a run started from an Agent's chat is posted back into that Web Chat thread or Slack conversation."""

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import UUID

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from hamcrest import assert_that, contains_string, equal_to, has_length, is_not, starts_with
from sqlmodel import Session, SQLModel, col, delete, select, update

from api.domains.communications.models import CommunicationConnection
from api.domains.communications.plugins.web import WebPlatformPlugin
from api.domains.communications.repository import CommunicationConnectionRepository
from api.domains.conversations.models import AgentChatMessage, MessageDirection
from api.domains.events.catalog import WORKFLOW_CHAT_NEWS_HANDLER
from api.domains.events.models import EventDelivery, EventDeliveryStatus
from api.domains.events.processor import EventDeliveryProcessor
from api.domains.events.repository import OutboxMessageRepository
from api.domains.slack_links.models import SlackLink, SlackLinkMethod
from api.domains.slack_links.service import SlackLinkService
from api.domains.users.organization_users.models import OrganizationUser
from api.domains.workflows.chat_news import WorkflowChatNewsHandler, news_of
from api.domains.workflows.run_models import WorkflowRunChatOrigin
from api.infrastructure.crypto import encrypt_token
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.infrastructure.slack.errors import SlackFetchError
from api.tests.core.givenpy import given, then, when
from api.tests.integration.test_workflow_approval_steps import DRAFT, PUBLISH, REVIEW, _complete, _decide, _run, _saved
from api.tests.integration.test_workflow_runs import _RUN_GIVEN, start
from api.tests.integration.test_workflows import auth, base
from api.tests.steps.agent import TEST_ENCRYPTION_KEY

THREAD = "thread-news"


def a_web_chat_thread(context) -> None:
    """The Member has written to the Agent in Web Chat, so its Web Chat Connection exists."""
    response = context.client.post(
        f"{base(context)}/agents/{context.agent.id}/web-chat/messages",
        headers=auth(context),
        json={"text": "start the weekly report", "thread_id": THREAD},
    )
    assert_that(response.status_code, equal_to(202), response.text)
    connection = context.injector.get(CommunicationConnectionRepository).get_active_by_platform_key(
        context.agent.id, WebPlatformPlugin.key
    )
    assert connection is not None
    context.web_connection = connection


GIVEN = [*_RUN_GIVEN, a_web_chat_thread]


def started_from_chat(context, *steps: dict) -> str:
    response, _, _ = start(context, _saved(context, *steps))
    assert_that(response.status_code, equal_to(202), response.text)
    run_id = response.json()["id"]
    with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
        session.add(
            WorkflowRunChatOrigin(
                run_id=UUID(run_id),
                connection_id=context.web_connection.id,
                location=str(context.user.id),
                thread=THREAD,
                membership_id=context.organization_user.id,
            )
        )
        session.commit()
    return run_id


def deliver_news(context) -> None:
    """Hand the runs' events to the chat news handler, as the event worker does."""
    outbox = context.injector.get(OutboxMessageRepository)
    processor = context.injector.get(EventDeliveryProcessor)
    with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
        pending = session.exec(
            select(EventDelivery.id).where(
                col(EventDelivery.handler_name) == WORKFLOW_CHAT_NEWS_HANDLER,
                col(EventDelivery.status) == EventDeliveryStatus.PENDING,
            )
        ).all()
    for delivery_id in pending:
        outbox.mark_delivery_enqueued(delivery_id)
        processor.process(delivery_id)


def news(context) -> list[str]:
    with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
        return list(
            session.exec(
                select(AgentChatMessage.content)
                .where(
                    col(AgentChatMessage.connection_id) == context.web_connection.id,
                    col(AgentChatMessage.direction) == MessageDirection.OUTBOUND,
                    col(AgentChatMessage.thread_id) == THREAD,
                    col(AgentChatMessage.openclaw_msg_id).startswith("outbound:workflow-run:"),
                )
                .order_by(col(AgentChatMessage.created_at))
            )
        )


def test_the_chat_hears_when_a_run_waits_for_a_decision_and_when_it_finishes() -> None:
    with given(GIVEN) as context:
        run_id = started_from_chat(context, DRAFT, REVIEW, PUBLISH)
        deliver_news(context)
        with then("starting says nothing: the Agent already did"):
            assert_that(news(context), has_length(0))

        with when("the first step finishes and the run waits at the Approval step"):
            _complete(context, run_id, "First draft")
            deliver_news(context)
        with then("the thread is told what to decide and where"):
            [waiting] = news(context)
            assert_that(waiting, contains_string("waiting for your decision at step 2, “Review the draft”"))
            assert_that(waiting, contains_string("Check the tone and the numbers"))
            assert_that(waiting, contains_string(f"/workflows?workflowRun={run_id}"))

        with when("a person approves and the last step finishes"):
            approval = _run(context, run_id)["step_approval"]
            assert_that(_decide(context, run_id, approval["id"], "approve").status_code, equal_to(200))
            _complete(context, run_id, "Published the approved report.")
            deliver_news(context)
        with then("the thread gets the result"):
            finished = news(context)[-1]
            assert_that(finished, contains_string("finished"))
            assert_that(finished, contains_string("Published the approved report."))
            assert_that(news(context), has_length(2))


@pytest.mark.parametrize(
    ("title", "named"),
    [(None, "**Weekly report**"), ("Weekly report", "**Weekly report**"), ("May", "**May** (Weekly report)")],
)
def test_a_run_is_named_by_its_title_and_its_workflow_but_never_twice(title, named) -> None:
    run = SimpleNamespace(title=title, state="CANCELLED")
    version = SimpleNamespace(snapshot={"name": "Weekly report", "steps": []})
    said = news_of(run, version, {}, None, None, "https://app/run")  # ty: ignore[invalid-argument-type]
    assert said is not None
    assert_that(said.text, starts_with(f"{named} was cancelled."))


def test_each_piece_of_news_is_posted_once_however_often_the_event_arrives() -> None:
    with given(GIVEN) as context:
        run_id = started_from_chat(context, DRAFT, REVIEW)
        _complete(context, run_id, "First draft")
        handler = context.injector.get(WorkflowChatNewsHandler)
        event = SimpleNamespace(payload={"run_id": run_id, "revision": 1, "state": "AWAITING_APPROVAL"})
        for _ in range(3):
            handler.handle(event, None)  # type: ignore[arg-type]
        deliver_news(context)
        assert_that(news(context), has_length(1))


def test_a_rejected_run_says_so() -> None:
    with given(GIVEN) as context:
        run_id = started_from_chat(context, DRAFT, REVIEW, PUBLISH)
        _complete(context, run_id, "First draft")
        approval = _run(context, run_id)["step_approval"]
        context.client.post(
            base(context) + f"/workflow-runs/{run_id}/step-approvals/{approval['id']}/decision",
            headers=auth(context),
            json={"decision": "reject", "note": "Wrong quarter"},
        )
        deliver_news(context)
        assert_that(news(context)[-1], contains_string("was rejected and stopped"))


def test_runs_not_started_from_chat_and_members_who_lost_access_get_nothing() -> None:
    with given(GIVEN) as context:
        with when("a run is started on the web"):
            response, _, _ = start(context, _saved(context, DRAFT, REVIEW))
            _complete(context, response.json()["id"], "First draft")
            deliver_news(context)
        with then("nothing is posted to any chat"):
            assert_that(news(context), has_length(0))

        with when("a chat run starts waiting, but its Member leaves before the news goes out"):
            run_id = started_from_chat(context, DRAFT, REVIEW)
            _complete(context, run_id, "First draft")
            with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
                session.exec(delete(OrganizationUser).where(col(OrganizationUser.id) == context.organization_user.id))
                session.commit()
            deliver_news(context)
        with then("their old conversation hears nothing more"):
            assert_that(news(context), has_length(0))
            with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
                failed = session.exec(
                    select(EventDelivery).where(
                        col(EventDelivery.handler_name) == WORKFLOW_CHAT_NEWS_HANDLER,
                        col(EventDelivery.status) != EventDeliveryStatus.SUCCEEDED,
                    )
                ).all()
            assert_that(failed, has_length(0))


def test_a_command_waiting_for_approval_is_announced_once() -> None:
    from api.tests.integration.test_workflow_approvals import _raise as raise_command
    from api.tests.integration.test_workflow_runs import attempt

    with given(GIVEN) as context:
        run_id = started_from_chat(context, DRAFT)
        _, row, token = attempt(context, run_id)
        raise_command(context, row, token)
        deliver_news(context)
        [asked] = news(context)
        assert_that(asked, contains_string("needs your approval to run a command at step 1, “Draft”"))


def test_an_approval_step_named_after_its_goal_is_not_repeated() -> None:
    from api.tests.integration.test_workflow_approval_steps import _step

    with given(GIVEN) as context:
        named_by_goal = _step("Check the tone", "Check the tone", "approval")
        run_id = started_from_chat(context, DRAFT, named_by_goal)
        _complete(context, run_id, "First draft")
        deliver_news(context)
        [waiting] = news(context)
        assert_that(waiting, contains_string("at step 2, “Check the tone”.\n\nDecide on the run page"))


# --- news in Slack ---------------------------------------------------------------------------------------------

SLACK_USER = "U0ALICE"
SLACK_THREAD = "1779000001.000100"


def a_linked_slack_member(context) -> None:
    """The Agent has a Slack app in a workspace where the Member is linked."""
    from api.tests.integration.test_slack_links import TEAM, FakeSlack, _Clients

    connection = CommunicationConnection(
        organization_id=context.agent.organization_id,
        agent_id=context.agent.id,
        platform_key="slack",
        display_name="Slack",
        credentials_encrypted=encrypt_token(json.dumps({"bot_token": "xoxb-1"}), TEST_ENCRYPTION_KEY),
        settings={"dm_policy": "open", "group_policy": "allowlist", "channel_ids": ["C1"]},
        external_workspace_id=TEAM,
    )
    delegate = context.injector.get(PostgresRepositoryDelegate)
    delegate.save(connection)
    delegate.save(
        SlackLink(
            organization_id=context.agent.organization_id,
            membership_id=context.organization_user.id,
            slack_team_id=TEAM,
            slack_user_id=SLACK_USER,
            method=SlackLinkMethod.COMMAND,
        )
    )
    context.slack_connection = connection
    context.slack = FakeSlack()
    context.injector.get(SlackLinkService).clients = _Clients(context.slack)


SLACK_GIVEN = [*GIVEN, a_linked_slack_member]


def started_from_slack(context, *steps: dict, channel: str = "C1", thread: str | None = SLACK_THREAD) -> str:
    response, _, _ = start(context, _saved(context, *steps))
    assert_that(response.status_code, equal_to(202), response.text)
    run_id = response.json()["id"]
    with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
        session.add(
            WorkflowRunChatOrigin(
                run_id=UUID(run_id),
                connection_id=context.slack_connection.id,
                location=channel,
                thread=thread,
                membership_id=context.organization_user.id,
            )
        )
        session.commit()
    return run_id


def test_a_run_started_in_a_slack_channel_hears_back_in_its_thread() -> None:
    with given(SLACK_GIVEN) as context:
        run_id = started_from_slack(context, DRAFT, REVIEW, PUBLISH)
        _complete(context, run_id, "First draft")
        deliver_news(context)
        with then("the person who asked is named in the thread, in Slack's own formatting"):
            [(channel, thread, waiting)] = context.slack.posted
            assert_that((channel, thread), equal_to(("C1", SLACK_THREAD)))
            assert_that(waiting, starts_with(f"<@{SLACK_USER}> *"))
            assert_that(waiting, contains_string("waiting for your decision at step 2, “Review the draft”"))
            assert_that(waiting, contains_string(f"/workflows?workflowRun={run_id}"))
            assert_that(waiting, is_not(contains_string("**")))
        with then("it offers the run page and the replies that decide there"):
            assert_that(
                waiting, contains_string("Or reply here with `approve` · `changes` <what to fix> · `reject` <why>.")
            )
            [section, actions] = context.slack.blocks[0]
            assert_that(section["text"]["text"], equal_to(waiting))
            [button] = actions["elements"]
            assert_that(button["url"], contains_string(f"/workflows?workflowRun={run_id}"))

        with when("it is approved and finishes"):
            approval = _run(context, run_id)["step_approval"]
            assert_that(_decide(context, run_id, approval["id"], "approve").status_code, equal_to(200))
            _complete(context, run_id, "Published <the> report & more.")
            deliver_news(context)
        with then("the result follows, with Slack's control characters escaped and nothing to reply"):
            assert_that(context.slack.posted, has_length(2))
            assert_that(context.slack.blocks[-1], equal_to(None))
            assert_that(context.slack.posted[-1][2], contains_string("Published &lt;the&gt; report &amp; more."))
        with then("no Web Chat message is written for it"):
            assert_that(news(context), has_length(0))


def test_a_direct_message_gets_news_without_a_mention_or_thread() -> None:
    with given(SLACK_GIVEN) as context:
        run_id = started_from_slack(context, DRAFT, REVIEW, channel="D1", thread=None)
        _complete(context, run_id, "First draft")
        deliver_news(context)
        [(channel, thread, text)] = context.slack.posted
        assert_that((channel, thread), equal_to(("D1", None)))
        assert_that(text, starts_with("*"))


def test_slack_news_is_posted_once_and_again_after_slack_refused_it() -> None:
    with given(SLACK_GIVEN) as context:
        run_id = started_from_slack(context, DRAFT, REVIEW)
        _complete(context, run_id, "First draft")
        handler = context.injector.get(WorkflowChatNewsHandler)
        event = SimpleNamespace(payload={"run_id": run_id, "revision": 1, "state": "AWAITING_APPROVAL"})
        with when("Slack refuses the first post"):
            context.slack.post_error = "ratelimited"
            with pytest.raises(SlackFetchError):
                handler.handle(event, None)  # type: ignore[arg-type]
        with then("nothing was posted and the news is still owed"):
            assert_that(context.slack.posted, has_length(0))
        with when("the event is delivered again, several times"):
            context.slack.post_error = None
            for _ in range(3):
                handler.handle(event, None)  # type: ignore[arg-type]
        with then("it is posted once"):
            assert_that(context.slack.posted, has_length(1))


def test_slack_hears_nothing_once_the_member_unlinked_or_the_channel_is_no_longer_allowed() -> None:
    with given(SLACK_GIVEN) as context:
        delegate = context.injector.get(PostgresRepositoryDelegate)
        with when("the Member unlinks before the run waits"):
            run_id = started_from_slack(context, DRAFT, REVIEW)
            with Session(delegate.engine) as session:
                session.exec(update(SlackLink).values(unlinked_at=datetime.now(UTC)))
                session.commit()
            _complete(context, run_id, "First draft")
            deliver_news(context)
        with then("nothing is posted"):
            assert_that(context.slack.posted, has_length(0))

        with when("they link again, but the channel was taken off the app's allowlist"):
            delegate.save(
                SlackLink(
                    organization_id=context.agent.organization_id,
                    membership_id=context.organization_user.id,
                    slack_team_id=context.slack_connection.external_workspace_id,
                    slack_user_id=SLACK_USER,
                    method=SlackLinkMethod.COMMAND,
                )
            )
            with Session(delegate.engine) as session:
                session.exec(
                    update(CommunicationConnection)
                    .where(col(CommunicationConnection.id) == context.slack_connection.id)
                    .values(settings={"dm_policy": "open", "group_policy": "allowlist", "channel_ids": []})
                )
                session.commit()
            other = started_from_slack(context, DRAFT, REVIEW)
            _complete(context, other, "First draft")
            deliver_news(context)
        with then("still nothing"):
            assert_that(context.slack.posted, has_length(0))


def test_the_chat_news_table_matches_its_model() -> None:
    with given(GIVEN) as context:
        with context.injector.get(PostgresRepositoryDelegate).engine.connect() as connection:
            differences = compare_metadata(MigrationContext.configure(connection), SQLModel.metadata)
        assert_that([diff for diff in differences if "workflow_run_chat_news" in repr(diff)], equal_to([]))
