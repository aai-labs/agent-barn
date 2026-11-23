"""News of a run started from an Agent's chat is posted back into that Web Chat thread."""

from types import SimpleNamespace
from uuid import UUID

from hamcrest import assert_that, contains_string, equal_to, has_length
from sqlmodel import Session, col, delete, select

from api.domains.communications.plugins.web import WebPlatformPlugin
from api.domains.communications.repository import CommunicationConnectionRepository
from api.domains.conversations.models import AgentChatMessage, MessageDirection
from api.domains.events.catalog import WORKFLOW_CHAT_NEWS_HANDLER
from api.domains.events.models import EventDelivery, EventDeliveryStatus
from api.domains.events.processor import EventDeliveryProcessor
from api.domains.events.repository import OutboxMessageRepository
from api.domains.users.organization_users.models import OrganizationUser
from api.domains.workflows.chat_news import WorkflowChatNewsHandler
from api.domains.workflows.run_models import WorkflowRunChatOrigin
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.tests.core.givenpy import given, then, when
from api.tests.integration.test_workflow_approval_steps import DRAFT, PUBLISH, REVIEW, _complete, _decide, _run, _saved
from api.tests.integration.test_workflow_runs import _RUN_GIVEN, start
from api.tests.integration.test_workflows import auth, base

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
