"""Integration tests for the built-in Web Chat channel."""

import hashlib
from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import UUID, uuid7

from fastapi import status
from hamcrest import assert_that, contains_inanyorder, equal_to, has_key, has_length, is_, none, not_
from injector import Module, provider, singleton
from sqlmodel import Session, select
from starlette.testclient import TestClient

from api.domains.agents.models import AgentStatus
from api.domains.artifacts.models import Artifact
from api.domains.communications.delivery_repository import CommunicationDeliveryRepository
from api.domains.communications.models import (
    ApprovalRequest,
    CommunicationConnection,
    CommunicationDelivery,
    CommunicationDeliveryStatus,
    RuntimeReplyCreate,
)
from api.domains.conversations.models import AgentChatMessage, ConversationType, MessageDirection
from api.domains.rbac.catalog import AGENT_VIEWER_ROLE_ID
from api.domains.users.organization_users.models import OrganizationRole
from api.domains.web_chat.models import MAIN_THREAD_ID, WebChatThread
from api.domains.web_chat.repository import WebChatRepository
from api.domains.web_chat.titles import WebChatTitleService
from api.domains.web_chat.transport import WebChatTitleQueue
from api.infrastructure.litellm.completions import (
    CompletionError,
    CompletionFailure,
    CompletionResult,
    LiteLLMCompletionClient,
)
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.tests.core.givenpy import given, then, when
from api.tests.core.modules import (
    create_test_client,
    prepare_api_server,
    prepare_injector,
    set_env_variable,
)
from api.tests.steps.agent import (
    FAKE_LITELLM_KEY,
    TEST_ENCRYPTION_KEY,
    MockK8sModule,
    MockLiteLLMModule,
    there_is_agent_access,
    there_is_an_agent,
    use_org_for_auth,
)
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.organization import (
    there_is_an_organization_with_user_and_access_token,
)
from api.tests.steps.user import there_is_a_user, there_is_an_access_token_for_user

_BASE = "/api/v1/organizations/{organization_id}/agents"


class _RecordingTitleQueue(WebChatTitleQueue):
    def __init__(self) -> None:
        self.enqueued: list[tuple[UUID, int, int]] = []

    def enqueue(self, thread_row_id: UUID, *, delay_seconds: int, waited_seconds: int) -> None:
        self.enqueued.append((thread_row_id, delay_seconds, waited_seconds))

    def run(self, service: WebChatTitleService) -> None:
        jobs, self.enqueued = self.enqueued, []
        for thread_row_id, _, waited_seconds in jobs:
            service.generate(thread_row_id, waited_seconds)


class _ScriptedCompletions(LiteLLMCompletionClient):
    def __init__(self) -> None:
        self.reply = "Title"
        self.failure: CompletionFailure | None = None
        self.calls: list[tuple[str, str, list[dict[str, str]]]] = []

    def complete(self, api_key, model, messages, *, max_tokens, json_response=False, timeout_seconds=180):
        self.calls.append((api_key, model, messages))
        if self.failure is not None:
            raise CompletionError(self.failure)
        return CompletionResult(content=self.reply, prompt_tokens=40, completion_tokens=5, cost_usd=None)


class _TitleModule(Module):
    def __init__(self) -> None:
        self.queue = _RecordingTitleQueue()
        self.completions = _ScriptedCompletions()

    @provider
    @singleton
    def provide_queue(self) -> WebChatTitleQueue:
        return self.queue

    @provider
    @singleton
    def provide_completions(self) -> LiteLLMCompletionClient:
        return self.completions


_GIVEN = [
    set_env_variable(
        {
            "AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY,
            "LITELLM_BASE_URL": "http://litellm:4000",
            "LITELLM_SECRET_NAME": "litellm",
            "AGENT_DEFAULT_MODEL": "litellm/openrouter/gpt-5-mini",
            "AGENT_LITELLM_BASE_URL": "http://litellm:4000",
        }
    ),
    prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule(), _TitleModule()]),
    prepare_api_server(),
    create_test_client(),
    database_repo_is_ready(),
    database_is_clean(),
    there_is_an_organization_with_user_and_access_token(),
    use_org_for_auth(),
    there_is_an_agent(),
]


def _auth(context) -> dict:
    return {"Authorization": f"Bearer {context.access_token}"}


def _send(context, text: str, thread_id: str | None = None) -> dict[str, object]:
    client: TestClient = context.client
    body = {"text": text} if thread_id is None else {"text": text, "thread_id": thread_id}
    response = client.post(
        f"{_BASE}/{context.agent.id}/web-chat/messages",
        headers=_auth(context),
        json=body,
    )
    assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))
    return response.json()


def test_send_then_list_messages_round_trips_on_the_default_thread():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        with when("I send a message without specifying a thread"):
            sent_message = _send(context, "hello there")
        with when("I list messages"):
            response = client.get(
                f"{_BASE}/{context.agent.id}/web-chat/messages",
                headers=_auth(context),
            )
        with then("the message I sent comes back"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            messages = response.json()
            assert_that(messages, has_length(1))
            assert_that(messages[0]["id"], equal_to(sent_message["id"]))
            assert_that(messages[0]["content"], equal_to("hello there"))
            assert_that(messages[0]["direction"], equal_to("INBOUND"))
            assert_that(messages[0]["delivery_status"], equal_to("UNAVAILABLE"))

        with then("the lazily created Web Chat Connection has no driver credential"):
            delegate = context.injector.get(PostgresRepositoryDelegate)
            with Session(delegate.engine) as session:
                connection = session.exec(
                    select(CommunicationConnection).where(
                        CommunicationConnection.agent_id == context.agent.id,
                        CommunicationConnection.platform_key == "web",
                    )
                ).one()
                assert_that(connection.model_dump(), not_(has_key("driver_key_encrypted")))


def test_failed_web_chat_message_exposes_the_safe_error_summary():
    error_summary = (
        "The provider reports exhausted credits or billing; add credits to the provider account, then retry (HTTP 402)"
    )
    with given(_GIVEN) as context:
        with when("I record a terminal provider failure for the sent message"):
            sent_message = _send(context, "hello there")
            delegate = context.injector.get(PostgresRepositoryDelegate)
            with Session(delegate.engine) as session:
                delivery = session.exec(
                    select(CommunicationDelivery).where(
                        CommunicationDelivery.message_id == UUID(str(sent_message["id"]))
                    )
                ).one()
                delivery.status = CommunicationDeliveryStatus.DEAD_LETTERED
                delivery.last_error_message = error_summary
                session.add(delivery)
                session.commit()

        with when("I list the Web Chat messages"):
            response = context.client.get(
                f"{_BASE}/{context.agent.id}/web-chat/messages",
                headers=_auth(context),
            )

        with then("the recent failure exposes the safe provider summary"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json()[0]["delivery_status"], equal_to("DEAD_LETTERED"))
            assert_that(response.json()[0]["error_message"], equal_to(error_summary))


def test_reading_web_chat_does_not_auto_provision_a_connection():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        messages_response = client.get(
            f"{_BASE}/{context.agent.id}/web-chat/messages",
            headers=_auth(context),
        )
        threads_response = client.get(
            f"{_BASE}/{context.agent.id}/web-chat/threads",
            headers=_auth(context),
        )

        delegate = context.injector.get(PostgresRepositoryDelegate)
        with Session(delegate.engine) as session:
            web_connection = session.exec(
                select(CommunicationConnection).where(
                    CommunicationConnection.agent_id == context.agent.id,
                    CommunicationConnection.platform_key == "web",
                )
            ).one_or_none()

        assert_that(messages_response.status_code, equal_to(status.HTTP_200_OK))
        assert_that(messages_response.json(), equal_to([]))
        assert_that(threads_response.status_code, equal_to(status.HTTP_200_OK))
        assert_that(threads_response.json(), equal_to([]))
        assert_that(web_connection, none())


def test_thread_mutation_paths_reject_overlong_thread_ids():
    with given(_GIVEN) as context:
        thread_id = "x" * 129
        headers = _auth(context)
        base = f"{_BASE}/{context.agent.id}/web-chat/threads/{thread_id}"

        rename_response = context.client.patch(
            base,
            headers=headers,
            json={"display_name": "Too long"},
        )
        delete_response = context.client.delete(base, headers=headers)
        stop_response = context.client.post(f"{base}/stop", headers=headers)

        assert_that(rename_response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT))
        assert_that(delete_response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT))
        assert_that(stop_response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT))


def test_stop_generation_cancels_the_active_thread_delivery_idempotently():
    with given([*_GIVEN[:-1], there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        client: TestClient = context.client
        _send(context, "please stop this", thread_id="thread-a")

        first_stop = client.post(
            f"{_BASE}/{context.agent.id}/web-chat/threads/thread-a/stop",
            headers=_auth(context),
        )
        second_stop = client.post(
            f"{_BASE}/{context.agent.id}/web-chat/threads/thread-a/stop",
            headers=_auth(context),
        )
        messages_response = client.get(
            f"{_BASE}/{context.agent.id}/web-chat/messages",
            headers=_auth(context),
            params={"thread_id": "thread-a"},
        )

        assert_that(first_stop.status_code, equal_to(status.HTTP_204_NO_CONTENT))
        assert_that(second_stop.status_code, equal_to(status.HTTP_204_NO_CONTENT))
        assert_that(messages_response.json()[0]["delivery_status"], equal_to("CANCELLED"))


def test_processing_stop_exposes_cancel_request_before_runtime_completion():
    with given([*_GIVEN[:-1], there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        client: TestClient = context.client
        sent_message = _send(context, "please stop this while it runs", thread_id="thread-a")
        delegate = context.injector.get(PostgresRepositoryDelegate)
        with Session(delegate.engine) as session:
            delivery = session.exec(
                select(CommunicationDelivery).where(CommunicationDelivery.message_id == UUID(str(sent_message["id"])))
            ).one()
        claimed = context.injector.get(CommunicationDeliveryRepository).claim_next_inbound(agent_id=context.agent.id)

        stop_response = client.post(
            f"{_BASE}/{context.agent.id}/web-chat/threads/thread-a/stop",
            headers=_auth(context),
        )
        messages_response = client.get(
            f"{_BASE}/{context.agent.id}/web-chat/messages",
            headers=_auth(context),
            params={"thread_id": "thread-a"},
        )

        assert_that(claimed.delivery_id if claimed is not None else None, equal_to(delivery.id))
        assert_that(stop_response.status_code, equal_to(status.HTTP_204_NO_CONTENT))
        assert_that(messages_response.json()[0]["delivery_status"], equal_to("PROCESSING"))
        assert_that(messages_response.json()[0]["cancel_requested_at"], is_(not_(none())))


def _switch_to_viewer():
    def step(context):
        member_id = uuid7()
        there_is_a_user(
            id=member_id,
            email=f"viewer-{member_id}@example.com",
            role=OrganizationRole.MEMBER,
            organization_id=context.organization.id,
        )(context)
        there_is_an_access_token_for_user(member_id)(context)
        there_is_agent_access(access_role_id=AGENT_VIEWER_ROLE_ID)(context)

    return step


def _agent_replies(context, text: str, approval: ApprovalRequest | None = None) -> None:
    deliveries = context.injector.get(CommunicationDeliveryRepository)
    claimed = deliveries.claim_next_inbound(agent_id=context.agent.id)
    assert_that(claimed, is_(not_(none())))
    deliveries.enqueue_runtime_reply(
        agent_id=context.agent.id,
        source_delivery_id=claimed.delivery_id,
        reply=RuntimeReplyCreate(idempotency_key=f"{claimed.delivery_id}:reply", text=text, approval=approval),
    )


def _list(context) -> list[dict]:
    response = context.client.get(f"{_BASE}/{context.agent.id}/web-chat/messages", headers=_auth(context))
    assert_that(response.status_code, equal_to(status.HTTP_200_OK))
    return response.json()


_APPROVAL = ApprovalRequest(approval_id="run_1:1726051234.5", command="rm -rf build", choices=["once", "deny"])


def test_live_text_and_status_show_on_the_question_until_the_reply_replaces_them():
    with given([*_GIVEN[:-1], there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        _send(context, "what's the weather")
        deliveries = context.injector.get(CommunicationDeliveryRepository)
        claimed = deliveries.claim_next_inbound(agent_id=context.agent.id)
        assert claimed is not None

        written = deliveries.set_live(
            claimed.delivery_id, agent_id=context.agent.id, text="It is sun", status="Checking the forecast"
        )
        while_writing = _list(context)
        deliveries.enqueue_runtime_reply(
            agent_id=context.agent.id,
            source_delivery_id=claimed.delivery_id,
            reply=RuntimeReplyCreate(idempotency_key=f"{claimed.delivery_id}:reply", text="It is sunny."),
        )
        after_reply = _list(context)

        assert_that(written, is_(True))
        assert_that(
            [(m["live_text"], m["live_status"]) for m in while_writing],
            equal_to([("It is sun", "Checking the forecast")]),
        )
        assert_that(
            [(m["content"], m["live_text"], m["live_status"]) for m in after_reply],
            equal_to(
                [
                    ("what's the weather", None, None),
                    ("It is sunny.", None, None),
                ]
            ),
        )


def test_completing_a_turn_clears_its_live_text_and_status():
    with given([*_GIVEN[:-1], there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        _send(context, "what's the weather")
        deliveries = context.injector.get(CommunicationDeliveryRepository)
        claimed = deliveries.claim_next_inbound(agent_id=context.agent.id)
        assert claimed is not None
        deliveries.set_live(claimed.delivery_id, agent_id=context.agent.id, text=None, status="Reading notes.md")

        deliveries.complete_runtime_delivery(claimed.delivery_id, agent_id=context.agent.id, succeeded=False)

        assert_that([(m["live_text"], m["live_status"]) for m in _list(context)], equal_to([(None, None)]))


def test_live_updates_are_refused_unless_the_agent_holds_an_uncancelled_claim():
    with given([*_GIVEN[:-1], there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        sent = _send(context, "what's the weather", thread_id="thread-a")
        deliveries = context.injector.get(CommunicationDeliveryRepository)
        delegate = context.injector.get(PostgresRepositoryDelegate)
        with Session(delegate.engine) as session:
            delivery_id = session.exec(
                select(CommunicationDelivery.id).where(CommunicationDelivery.message_id == UUID(str(sent["id"])))
            ).one()

        before_claim = deliveries.set_live(delivery_id, agent_id=context.agent.id, text="early", status=None)
        deliveries.claim_next_inbound(agent_id=context.agent.id)
        another_agent = deliveries.set_live(delivery_id, agent_id=uuid7(), text=None, status="not mine")
        context.client.post(f"{_BASE}/{context.agent.id}/web-chat/threads/thread-a/stop", headers=_auth(context))
        after_stop = deliveries.set_live(delivery_id, agent_id=context.agent.id, text="too late", status=None)

        assert_that([before_claim, another_agent, after_stop], equal_to([False, False, False]))
        assert_that(
            [
                (m["live_text"], m["live_status"])
                for m in context.client.get(
                    f"{_BASE}/{context.agent.id}/web-chat/messages",
                    headers=_auth(context),
                    params={"thread_id": "thread-a"},
                ).json()
            ],
            equal_to([(None, None)]),
        )


def test_an_approval_prompt_carries_its_approval_to_the_browser():
    with given([*_GIVEN[:-1], there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        _send(context, "clean the build")

        with when("the agent asks to approve a command"):
            _agent_replies(context, "```\nrm -rf build\n```\nReply with one of: once, deny", approval=_APPROVAL)

        with then("the prompt exposes the approval and the question does not"):
            messages = _list(context)
            assert_that(messages[0]["approval"], none())
            assert_that(
                messages[1]["approval"],
                equal_to(
                    {
                        "approval_id": "run_1:1726051234.5",
                        "command": "rm -rf build",
                        "choices": ["once", "deny"],
                        "choice_labels": {
                            "once": "Allow once",
                            "session": "Allow for session",
                            "always": "Always allow",
                            "deny": "Deny",
                        },
                    }
                ),
            )


def test_a_live_stream_refresh_keeps_the_approval():
    with given([*_GIVEN[:-1], there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        _send(context, "clean the build")
        _agent_replies(context, "Reply with one of: once, deny", approval=_APPROVAL)
        delegate = context.injector.get(PostgresRepositoryDelegate)
        with Session(delegate.engine) as session:
            prompt = session.exec(
                select(CommunicationDelivery).where(CommunicationDelivery.direction == "OUTBOUND")
            ).one()

        with when("the stream refreshes the prompt's delivery"):
            refreshed = context.injector.get(WebChatRepository).get_message_for_delivery(
                delivery_id=prompt.id,
                connection_id=prompt.connection_id,
                channel_id=str(context.user.id),
                thread_id=MAIN_THREAD_ID,
            )

        with then("the approval survives the refresh"):
            assert_that(refreshed, is_(not_(none())))
            assert_that(refreshed[1].approval, equal_to(_APPROVAL))


def test_an_ordinary_reply_carries_no_approval():
    with given([*_GIVEN[:-1], there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        _send(context, "hello")

        with when("the agent replies normally"):
            _agent_replies(context, "hi there")

        with then("no approval is exposed"):
            assert_that([message["approval"] for message in _list(context)], equal_to([None, None]))


def test_an_approval_answer_is_recorded_against_the_approval_it_answers():
    with given([*_GIVEN[:-1], there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        with when("I answer an approval from the browser"):
            response = context.client.post(
                f"{_BASE}/{context.agent.id}/web-chat/messages",
                headers=_auth(context),
                json={"text": "once", "approval_id": "run_1:1726051234.5"},
            )

        with then("the inbound delivery carries the approval id the runtime matches on"):
            assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))
            delegate = context.injector.get(PostgresRepositoryDelegate)
            with Session(delegate.engine) as session:
                delivery = session.exec(
                    select(CommunicationDelivery).where(
                        CommunicationDelivery.message_id == UUID(str(response.json()["id"]))
                    )
                ).one()
            assert_that(delivery.envelope["provider_metadata"], equal_to({"approval_id": "run_1:1726051234.5"}))


def test_an_unreadable_stored_approval_does_not_break_the_thread():
    with given([*_GIVEN[:-1], there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        _send(context, "clean the build")
        _agent_replies(context, "Reply with one of: once, deny", approval=_APPROVAL)
        delegate = context.injector.get(PostgresRepositoryDelegate)
        with Session(delegate.engine) as session:
            prompt = session.exec(
                select(CommunicationDelivery).where(CommunicationDelivery.direction == "OUTBOUND")
            ).one()
            prompt.envelope = {
                **prompt.envelope,
                "approval": {"run_id": "run_1", "command": "rm -rf build", "choices": ["once", "deny"]},
            }
            session.add(prompt)
            session.commit()

        with when("I list the thread"):
            messages = _list(context)

        with then("the prompt still loads, without buttons"):
            assert_that(messages, has_length(2))
            assert_that(messages[1]["content"], equal_to("Reply with one of: once, deny"))
            assert_that(messages[1]["approval"], none())


def test_a_viewer_cannot_answer_an_approval():
    with given([*_GIVEN[:-1], there_is_an_agent(status=AgentStatus.RUNNING), _switch_to_viewer()]) as context:
        with when("a viewer tries to answer an approval"):
            response = context.client.post(
                f"{_BASE}/{context.agent.id}/web-chat/messages",
                headers=_auth(context),
                json={"text": "once", "approval_id": "run_1:1726051234.5"},
            )

        with then("it is forbidden"):
            assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_messages_sent_to_different_threads_stay_isolated():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        with when("I send a message on thread a and thread b"):
            _send(context, "message on a", thread_id="thread-a")
            _send(context, "message on b", thread_id="thread-b")
        with when("I list messages scoped to thread a"):
            response = client.get(
                f"{_BASE}/{context.agent.id}/web-chat/messages",
                headers=_auth(context),
                params={"thread_id": "thread-a"},
            )
        with then("only thread a's message is visible"):
            messages = response.json()
            assert_that(messages, has_length(1))
            assert_that(messages[0]["content"], equal_to("message on a"))


def test_list_messages_returns_the_newest_500_messages_in_chronological_order():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        seed = _send(context, "seed", thread_id="thread-a")
        seed_id = UUID(str(seed["id"]))
        history_ids = [uuid7() for _ in range(501)]
        content_by_id = {seed_id: "seed"}
        delegate = context.injector.get(PostgresRepositoryDelegate)
        with Session(delegate.engine) as session:
            connection = session.exec(
                select(CommunicationConnection).where(
                    CommunicationConnection.agent_id == context.agent.id,
                    CommunicationConnection.platform_key == "web",
                )
            ).one()

        messages = []
        for index, message_id in enumerate(history_ids):
            content = f"history-{index}"
            content_by_id[message_id] = content
            messages.append(
                AgentChatMessage(
                    id=message_id,
                    agent_id=context.agent.id,
                    connection_id=connection.id,
                    openclaw_msg_id=f"history-{index}",
                    session_key="web-chat:thread-a",
                    channel_id=str(context.user.id),
                    thread_id="thread-a",
                    direction=MessageDirection.INBOUND,
                    conversation_type=ConversationType.DM,
                    content=content,
                    occurred_at=datetime.now(UTC),
                )
            )

        with Session(delegate.engine) as session:
            session.add_all(messages)
            session.commit()

        response = client.get(
            f"{_BASE}/{context.agent.id}/web-chat/messages",
            headers=_auth(context),
            params={"thread_id": "thread-a"},
        )

        expected_ids = sorted([seed_id, *history_ids])[-500:]
        returned_ids = [UUID(message["id"]) for message in response.json()]
        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        assert_that(returned_ids, equal_to(expected_ids))
        assert_that(
            [message["content"] for message in response.json()],
            equal_to([content_by_id[message_id] for message_id in expected_ids]),
        )


def test_list_threads_returns_every_thread_the_user_has_started():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        with when("I send messages on two separate threads"):
            _send(context, "first thread", thread_id="thread-a")
            _send(context, "second thread", thread_id="thread-b")
        with when("I list threads"):
            response = client.get(
                f"{_BASE}/{context.agent.id}/web-chat/threads",
                headers=_auth(context),
            )
        with then("both threads are returned with their last message preview"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            threads = response.json()
            assert_that(threads, has_length(2))
            assert_that(
                [t["thread_id"] for t in threads],
                contains_inanyorder("thread-a", "thread-b"),
            )
            previews = {t["thread_id"]: t["last_content"] for t in threads}
            assert_that(previews["thread-a"], equal_to("first thread"))
            assert_that(previews["thread-b"], equal_to("second thread"))


def test_list_threads_applies_the_limit_before_returning_rows():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        _send(context, "oldest", thread_id="thread-000")
        delegate = context.injector.get(PostgresRepositoryDelegate)
        with Session(delegate.engine) as session:
            connection = session.exec(
                select(CommunicationConnection).where(
                    CommunicationConnection.agent_id == context.agent.id,
                    CommunicationConnection.platform_key == "web",
                )
            ).one()

        now = datetime.now(UTC)
        messages = [
            AgentChatMessage(
                id=uuid7(),
                agent_id=context.agent.id,
                connection_id=connection.id,
                openclaw_msg_id=f"thread-{index:03d}",
                session_key=f"web-chat:thread-{index:03d}",
                channel_id=str(context.user.id),
                thread_id=f"thread-{index:03d}",
                direction=MessageDirection.INBOUND,
                conversation_type=ConversationType.DM,
                content=f"message-{index}",
                occurred_at=now.replace(microsecond=0) + timedelta(seconds=index),
            )
            for index in range(1, 102)
        ]
        with Session(delegate.engine) as session:
            session.add_all(messages)
            session.commit()

        response = client.get(
            f"{_BASE}/{context.agent.id}/web-chat/threads",
            headers=_auth(context),
        )

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        assert_that(
            [thread["thread_id"] for thread in response.json()],
            equal_to([f"thread-{index:03d}" for index in range(101, 1, -1)]),
        )


def test_thread_title_falls_back_to_the_first_message_when_unrenamed():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        with when("I send a couple of messages on a thread I never rename"):
            _send(context, "what can you help me with today?", thread_id="thread-a")
            _send(context, "a follow-up", thread_id="thread-a")
        with when("I list threads"):
            response = client.get(
                f"{_BASE}/{context.agent.id}/web-chat/threads",
                headers=_auth(context),
            )
        with then("the title is derived from the first message, not the last"):
            threads = response.json()
            assert_that(threads[0]["title"], equal_to("what can you help me with today?"))


def test_renaming_a_thread_overrides_the_derived_title():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        with when("I send a message on a thread"):
            _send(context, "original opener", thread_id="thread-a")
        with when("I rename it"):
            rename_response = client.patch(
                f"{_BASE}/{context.agent.id}/web-chat/threads/thread-a",
                headers=_auth(context),
                json={"display_name": "My renamed thread"},
            )
        with then("the rename call returns the new title"):
            assert_that(rename_response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(rename_response.json()["title"], equal_to("My renamed thread"))
        with when("I list threads again"):
            list_response = client.get(
                f"{_BASE}/{context.agent.id}/web-chat/threads",
                headers=_auth(context),
            )
        with then("the custom name sticks, overriding the derived title"):
            threads = list_response.json()
            assert_that(threads[0]["title"], equal_to("My renamed thread"))


def _titled_chat_given() -> tuple[list, _TitleModule]:
    titles = _TitleModule()
    steps = [
        _GIVEN[0],
        prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule(), titles]),
        *_GIVEN[2:-1],
        there_is_an_agent(status=AgentStatus.RUNNING),
    ]
    return steps, titles


def _thread_titles(context) -> dict[str, str]:
    response = context.client.get(f"{_BASE}/{context.agent.id}/web-chat/threads", headers=_auth(context))
    assert_that(response.status_code, equal_to(status.HTTP_200_OK))
    return {thread["thread_id"]: thread["title"] for thread in response.json()}


def _generate_titles(context, titles: _TitleModule) -> None:
    titles.queue.run(context.injector.get(WebChatTitleService))


def _end_turns_without_reply(context) -> None:
    with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
        for delivery in session.exec(
            select(CommunicationDelivery).where(CommunicationDelivery.agent_id == context.agent.id)
        ).all():
            delivery.status = CommunicationDeliveryStatus.DEAD_LETTERED
            session.add(delivery)
        session.commit()


def test_a_new_chat_is_titled_by_a_job_its_first_send_queues_once_the_agent_has_replied():
    steps, titles = _titled_chat_given()
    with given(steps) as context:
        titles.completions.reply = '"Weather in Vilnius."\nExtra line'
        with when("I start a chat and its job runs before the Agent replies"):
            _send(context, "what's the weather in Vilnius?", thread_id="thread-a")
            first_job = list(titles.queue.enqueued)
            _generate_titles(context, titles)
            waiting_job = list(titles.queue.enqueued)
            before_reply = _thread_titles(context)
        with when("the Agent replies, I send again, the list is read and the waiting job runs"):
            _agent_replies(context, "Sunny and 21 degrees.")
            _send(context, "and tomorrow?", thread_id="thread-a")
            _thread_titles(context)
            _generate_titles(context, titles)
            after = _thread_titles(context)
        with then("one job waited for the reply and titled the chat on the Agent's model and key"):
            assert_that([job[1:] for job in first_job], equal_to([(10, 10)]))
            assert_that([job[1:] for job in waiting_job], equal_to([(10, 20)]))
            assert_that(before_reply, equal_to({"thread-a": "what's the weather in Vilnius?"}))
            assert_that(titles.queue.enqueued, equal_to([]))
            assert_that(titles.completions.calls, has_length(1))
            api_key, model, messages = titles.completions.calls[0]
            assert_that(model, equal_to("openrouter/gpt-5-mini"))
            assert_that(api_key, equal_to(FAKE_LITELLM_KEY))
            assert_that(
                messages[1]["content"],
                equal_to("User:\nwhat's the weather in Vilnius?\n\nAssistant:\nSunny and 21 degrees."),
            )
            assert_that(after, equal_to({"thread-a": "Weather in Vilnius"}))


def test_reading_the_chat_list_never_queues_a_title():
    steps, titles = _titled_chat_given()
    with given(steps) as context:
        _send(context, "hello", thread_id="a")
        _agent_replies(context, "hi")
        titles.queue.enqueued.clear()
        with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
            row = session.exec(select(WebChatThread).where(WebChatThread.thread_id == "a")).one()
            row.title_requested_at = None
            session.add(row)
            session.commit()
        with when("a chat that still wants a title is listed"):
            listed = _thread_titles(context)
            archived = context.client.get(
                f"{_BASE}/{context.agent.id}/web-chat/threads", headers=_auth(context), params={"archived": "true"}
            )
        with then("nothing is queued"):
            assert_that(listed, equal_to({"a": "hello"}))
            assert_that(archived.status_code, equal_to(status.HTTP_200_OK))
            assert_that(titles.queue.enqueued, equal_to([]))


def test_a_turn_that_ends_without_a_reply_lets_the_next_send_ask_again():
    steps, titles = _titled_chat_given()
    with given(steps) as context:
        titles.completions.reply = "Second try"
        _send(context, "hello there", thread_id="thread-a")
        with when("the first turn fails without a reply and the job runs"):
            _end_turns_without_reply(context)
            _generate_titles(context, titles)
            after_failure = list(titles.queue.enqueued)
        with when("I send again, the Agent replies and the new job runs"):
            _send(context, "are you there?", thread_id="thread-a")
            _agent_replies(context, "Yes.")
            _generate_titles(context, titles)
        with then("the chat is titled"):
            assert_that(after_failure, equal_to([]))
            assert_that(_thread_titles(context), equal_to({"thread-a": "Second try"}))


def test_a_chat_archived_while_its_title_is_queued_is_titled_once_restored():
    steps, titles = _titled_chat_given()
    with given(steps) as context:
        titles.completions.reply = "Restored title"
        _send(context, "hello there", thread_id="thread-a")
        _agent_replies(context, "Hi!")
        with when("I archive the chat before its job runs"):
            context.client.delete(f"{_BASE}/{context.agent.id}/web-chat/threads/thread-a", headers=_auth(context))
            _generate_titles(context, titles)
        with when("I restore it and the job it queues runs"):
            context.client.post(f"{_BASE}/{context.agent.id}/web-chat/threads/thread-a/restore", headers=_auth(context))
            restored_jobs = len(titles.queue.enqueued)
            _generate_titles(context, titles)
        with then("the model was called once, after the restore, and the chat has its title"):
            assert_that(restored_jobs, equal_to(1))
            assert_that(titles.completions.calls, has_length(1))
            assert_that(_thread_titles(context), equal_to({"thread-a": "Restored title"}))


def test_a_chat_restored_while_its_title_job_reads_it_as_archived_is_still_titled():
    steps, titles = _titled_chat_given()
    with given(steps) as context:
        titles.completions.reply = "Restored title"
        _send(context, "hello there", thread_id="thread-a")
        _agent_replies(context, "Hi!")
        context.client.delete(f"{_BASE}/{context.agent.id}/web-chat/threads/thread-a", headers=_auth(context))
        service = context.injector.get(WebChatTitleService)
        read_title_source = service.repository.title_source

        def restored_after_the_read(thread_row_id):
            source = read_title_source(thread_row_id)
            context.client.post(f"{_BASE}/{context.agent.id}/web-chat/threads/thread-a/restore", headers=_auth(context))
            return source

        with when("the chat is restored after the job read it as archived"):
            with patch.object(service.repository, "title_source", side_effect=restored_after_the_read):
                titles.queue.run(service)
            requeued = len(titles.queue.enqueued)
            _generate_titles(context, titles)
        with then("the job is queued again and the chat gets its title"):
            assert_that(requeued, equal_to(1))
            assert_that(_thread_titles(context), equal_to({"thread-a": "Restored title"}))


def test_a_failed_title_request_does_not_fail_the_send():
    steps, _titles = _titled_chat_given()
    with given(steps) as context:
        with patch.object(WebChatTitleService, "request", side_effect=RuntimeError("database unavailable")):
            sent = _send(context, "hello there", thread_id="thread-a")
        with then("the message is accepted once"):
            assert_that(sent["content"], equal_to("hello there"))
            assert_that(_count_deliveries(context), equal_to(1))


def test_a_failed_title_request_does_not_fail_a_restore():
    steps, _titles = _titled_chat_given()
    with given(steps) as context:
        _send(context, "hello there", thread_id="thread-a")
        context.client.delete(f"{_BASE}/{context.agent.id}/web-chat/threads/thread-a", headers=_auth(context))
        with patch.object(WebChatTitleService, "request", side_effect=RuntimeError("database unavailable")):
            response = context.client.post(
                f"{_BASE}/{context.agent.id}/web-chat/threads/thread-a/restore", headers=_auth(context)
            )
        with then("the restore succeeds and the chat is listed again"):
            assert_that(response.status_code, equal_to(status.HTTP_204_NO_CONTENT))
            assert_that(_thread_titles(context), equal_to({"thread-a": "hello there"}))


def test_a_chat_named_stream_reads_through_its_details():
    with given(_GIVEN) as context:
        _send(context, "hello there", thread_id="stream")
        response = context.client.get(
            f"{_BASE}/{context.agent.id}/web-chat/threads/stream/details", headers=_auth(context)
        )
        with then("it reads as that chat, not the chat list stream"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json()["thread_id"], equal_to("stream"))
            assert_that(response.json()["title"], equal_to("hello there"))


def _count_deliveries(context) -> int:
    with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
        return len(
            session.exec(select(CommunicationDelivery).where(CommunicationDelivery.agent_id == context.agent.id)).all()
        )


def test_chats_started_before_titles_existed_are_not_titled():
    steps, titles = _titled_chat_given()
    with given(steps) as context:
        delegate = context.injector.get(PostgresRepositoryDelegate)
        _send(context, "first", thread_id="thread-a")
        titles.queue.enqueued.clear()
        with Session(delegate.engine) as session:
            row = session.exec(select(WebChatThread).where(WebChatThread.thread_id == "thread-a")).one()
            row.title_wanted = False
            row.title_requested_at = None
            session.add(row)
            session.commit()
        with when("the Agent replies, I send again and the chat list is read"):
            _agent_replies(context, "Hello.")
            _send(context, "second", thread_id="thread-a")
            titles_listed = _thread_titles(context)
        with then("no title is requested and the first message stays the title"):
            assert_that(titles.queue.enqueued, equal_to([]))
            assert_that(titles_listed, equal_to({"thread-a": "first"}))


def test_a_custom_name_wins_over_a_generated_title():
    steps, titles = _titled_chat_given()
    with given(steps) as context:
        titles.completions.reply = "Generated name"
        _send(context, "hello there", thread_id="thread-a")
        _agent_replies(context, "Hi!")
        with when("I rename the chat before the worker runs"):
            context.client.patch(
                f"{_BASE}/{context.agent.id}/web-chat/threads/thread-a",
                headers=_auth(context),
                json={"display_name": "Mine"},
            )
            _generate_titles(context, titles)
        with then("the model is not called and the custom name stays"):
            assert_that(titles.completions.calls, equal_to([]))
            assert_that(_thread_titles(context), equal_to({"thread-a": "Mine"}))


def test_a_failed_title_keeps_the_first_message_and_is_not_requested_again():
    steps, titles = _titled_chat_given()
    with given(steps) as context:
        titles.completions.failure = CompletionFailure.BUDGET_EXCEEDED
        _send(context, "hello there", thread_id="thread-a")
        _agent_replies(context, "Hi!")
        with when("the worker's model call fails and I send again"):
            _generate_titles(context, titles)
            _send(context, "again", thread_id="thread-a")
            listed = _thread_titles(context)
        with then("the first message stays the title and no second request is queued"):
            assert_that(listed, equal_to({"thread-a": "hello there"}))
            assert_that(titles.queue.enqueued, equal_to([]))
            assert_that(titles.completions.calls, has_length(1))


def test_renaming_a_thread_with_no_messages_yet_still_persists():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        with when("I rename a thread before sending anything to it"):
            response = client.patch(
                f"{_BASE}/{context.agent.id}/web-chat/threads/thread-a",
                headers=_auth(context),
                json={"display_name": "Pre-named thread"},
            )
        with then("the rename still succeeds"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json()["title"], equal_to("Pre-named thread"))
        with when("I later send a message on that thread and list threads"):
            _send(context, "hello", thread_id="thread-a")
            list_response = client.get(
                f"{_BASE}/{context.agent.id}/web-chat/threads",
                headers=_auth(context),
            )
        with then("the custom name is still there"):
            threads = list_response.json()
            assert_that(threads[0]["title"], equal_to("Pre-named thread"))


def test_deleting_a_thread_hides_it_from_the_list():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        with when("I send messages on two threads"):
            _send(context, "keep me", thread_id="thread-a")
            _send(context, "delete me", thread_id="thread-b")
        with when("I delete thread-b"):
            delete_response = client.delete(
                f"{_BASE}/{context.agent.id}/web-chat/threads/thread-b",
                headers=_auth(context),
            )
        with then("the delete call succeeds"):
            assert_that(delete_response.status_code, equal_to(status.HTTP_204_NO_CONTENT))
        with when("I list threads"):
            list_response = client.get(
                f"{_BASE}/{context.agent.id}/web-chat/threads",
                headers=_auth(context),
            )
        with then("only the thread I kept is visible"):
            threads = list_response.json()
            assert_that([t["thread_id"] for t in threads], equal_to(["thread-a"]))


def test_sending_a_message_revives_a_deleted_thread():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        with when("I send a message, delete the thread, then message it again"):
            _send(context, "first", thread_id="thread-a")
            client.delete(
                f"{_BASE}/{context.agent.id}/web-chat/threads/thread-a",
                headers=_auth(context),
            )
            _send(context, "I'm back", thread_id="thread-a")
        with when("I list threads"):
            response = client.get(
                f"{_BASE}/{context.agent.id}/web-chat/threads",
                headers=_auth(context),
            )
        with then("the thread is visible again"):
            threads = response.json()
            assert_that([t["thread_id"] for t in threads], equal_to(["thread-a"]))


def test_sending_across_multiple_threads_reuses_one_web_connection():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        with when("I send messages on two separate threads"):
            _send(context, "first thread", thread_id="thread-a")
            _send(context, "second thread", thread_id="thread-b")
        with when("I list the agent's Communication Connections"):
            response = client.get(
                f"{_BASE}/{context.agent.id}/connections",
                headers=_auth(context),
            )
        with then("exactly one Web Chat connection was auto-provisioned"):
            connections = [c for c in response.json() if c["platform_key"] == "web"]
            assert_that(connections, has_length(1))


def _web_connection(context) -> CommunicationConnection | None:
    delegate = context.injector.get(PostgresRepositoryDelegate)
    with Session(delegate.engine) as session:
        return session.exec(
            select(CommunicationConnection).where(
                CommunicationConnection.agent_id == context.agent.id,
                CommunicationConnection.platform_key == "web",
            )
        ).one_or_none()


def test_stop_and_archive_before_anyone_chats_create_no_web_connection():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        with when("I stop and archive the main chat of an Agent nobody has chatted with"):
            stop_response = client.post(
                f"{_BASE}/{context.agent.id}/web-chat/threads/{MAIN_THREAD_ID}/stop",
                headers=_auth(context),
            )
            archive_response = client.delete(
                f"{_BASE}/{context.agent.id}/web-chat/threads/{MAIN_THREAD_ID}",
                headers=_auth(context),
            )
        with then("both succeed without setting up Web Chat"):
            assert_that(stop_response.status_code, equal_to(status.HTTP_204_NO_CONTENT))
            assert_that(archive_response.status_code, equal_to(status.HTTP_204_NO_CONTENT))
            assert_that(_web_connection(context), none())


def _thread(context, thread_id: str) -> dict:
    response = context.client.get(
        f"{_BASE}/{context.agent.id}/web-chat/threads/{thread_id}/details", headers=_auth(context)
    )
    assert_that(response.status_code, equal_to(status.HTTP_200_OK))
    return response.json()


def test_reading_one_chat_says_whether_it_is_archived():
    with given(_GIVEN) as context:
        with when("I chat on two chats and archive one"):
            _send(context, "keep this one", thread_id="thread-a")
            _send(context, "archive this one", thread_id="thread-b")
            context.client.delete(f"{_BASE}/{context.agent.id}/web-chat/threads/thread-b", headers=_auth(context))
        with when("I read each of them, an unknown chat and Main chat"):
            kept = _thread(context, "thread-a")
            archived = _thread(context, "thread-b")
            unknown = _thread(context, "thread-unknown")
            main = _thread(context, MAIN_THREAD_ID)
        with then("each says whether it is archived, with its title"):
            assert_that(kept["archived"], is_(False))
            assert_that(kept["title"], equal_to("keep this one"))
            assert_that(kept["last_content"], equal_to("keep this one"))
            assert_that(archived["archived"], is_(True))
            assert_that(archived["title"], equal_to("archive this one"))
            assert_that(unknown["archived"], is_(False))
            assert_that(unknown["last_message_id"], none())
            assert_that(main, has_key("title"))
            assert_that(main["title"], equal_to("Main chat"))
            assert_that(main["archived"], is_(False))


def test_reading_one_chat_reads_only_the_callers_own_and_sets_up_nothing():
    with given([*_GIVEN, _switch_to_viewer()]) as context:
        with when("a Member who may only read the Agent reads a chat before anyone has chatted"):
            before_chatting = _thread(context, "thread-a")
            connection = _web_connection(context)
        with then("it reads as an empty, unarchived chat and sets up no Web Chat"):
            assert_that(before_chatting["archived"], is_(False))
            assert_that(before_chatting["last_message_id"], none())
            assert_that(connection, none())

    with given(_GIVEN) as context:
        _send(context, "my own words", thread_id="thread-a")
        context.client.delete(f"{_BASE}/{context.agent.id}/web-chat/threads/thread-a", headers=_auth(context))
        with when("another Member reads the chat id the first one archived"):
            _switch_to_viewer()(context)
            other = _thread(context, "thread-a")
        with then("they read their own, empty and unarchived chat"):
            assert_that(other["archived"], is_(False))
            assert_that(other["last_message_id"], none())
            assert_that(other["title"], equal_to("Chat thread-a"))


def test_earlier_messages_page_backwards_from_a_cursor():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        with when("I send five messages on one thread"):
            for index in range(5):
                _send(context, f"message-{index}", thread_id="thread-a")
        with when("I read the newest two, then the two before them"):
            newest = client.get(
                f"{_BASE}/{context.agent.id}/web-chat/messages",
                headers=_auth(context),
                params={"thread_id": "thread-a", "limit": 2},
            ).json()
            earlier = client.get(
                f"{_BASE}/{context.agent.id}/web-chat/messages",
                headers=_auth(context),
                params={"thread_id": "thread-a", "limit": 2, "before_id": newest[0]["id"]},
            ).json()
        with then("each page holds its messages in chronological order"):
            assert_that([m["content"] for m in newest], equal_to(["message-3", "message-4"]))
            assert_that([m["content"] for m in earlier], equal_to(["message-1", "message-2"]))


def test_reading_messages_before_and_after_a_cursor_at_once_is_rejected():
    with given(_GIVEN) as context:
        sent = _send(context, "hello", thread_id="thread-a")
        response = context.client.get(
            f"{_BASE}/{context.agent.id}/web-chat/messages",
            headers=_auth(context),
            params={"thread_id": "thread-a", "before_id": sent["id"], "after_id": sent["id"]},
        )
        assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT))


def test_thread_list_pages_with_a_cursor():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        with when("I start three chats"):
            _send(context, "first", thread_id="thread-a")
            _send(context, "second", thread_id="thread-b")
            _send(context, "third", thread_id="thread-c")
        with when("I read two chats, then the chats after the last one shown"):
            first_page = client.get(
                f"{_BASE}/{context.agent.id}/web-chat/threads",
                headers=_auth(context),
                params={"limit": 2},
            ).json()
            second_page = client.get(
                f"{_BASE}/{context.agent.id}/web-chat/threads",
                headers=_auth(context),
                params={"limit": 2, "before_message_id": first_page[-1]["last_message_id"]},
            ).json()
        with then("the pages continue in most-recent-first order"):
            assert_that([t["thread_id"] for t in first_page], equal_to(["thread-c", "thread-b"]))
            assert_that([t["thread_id"] for t in second_page], equal_to(["thread-a"]))


def test_a_resumed_stream_replays_from_its_cursor_message():
    with given(_GIVEN) as context:
        sent = [_send(context, f"message-{index}", thread_id="thread-a") for index in range(3)]
        connection = _web_connection(context)
        assert connection is not None
        with when("the stream replays from the second message"):
            replayed = context.injector.get(WebChatRepository).list_thread_messages(
                connection_id=connection.id,
                channel_id=str(context.user.id),
                thread_id="thread-a",
                from_id=UUID(str(sent[1]["id"])),
            )
        with then("the cursor message and everything after it come back in order"):
            assert_that([m.content for m in replayed], equal_to(["message-1", "message-2"]))


def _archive(context, thread_id: str) -> None:
    response = context.client.delete(
        f"{_BASE}/{context.agent.id}/web-chat/threads/{thread_id}",
        headers=_auth(context),
    )
    assert_that(response.status_code, equal_to(status.HTTP_204_NO_CONTENT))


def _archived(context, **params) -> list[dict]:
    response = context.client.get(
        f"{_BASE}/{context.agent.id}/web-chat/threads",
        headers=_auth(context),
        params={"archived": True, **params},
    )
    assert_that(response.status_code, equal_to(status.HTTP_200_OK))
    return response.json()


def test_archived_chats_are_listed_newest_archive_first_and_restored_on_request():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        _send(context, "keep me", thread_id="thread-a")
        _send(context, "archive me", thread_id="thread-b")
        client.patch(
            f"{_BASE}/{context.agent.id}/web-chat/threads/thread-empty",
            headers=_auth(context),
            json={"display_name": "Named, never used"},
        )
        with when("I archive a chat with messages, then a renamed chat without any"):
            _archive(context, "thread-b")
            _archive(context, "thread-empty")
        with then("both are listed as archived, most recently archived first"):
            archived = _archived(context)
            assert_that([t["thread_id"] for t in archived], equal_to(["thread-empty", "thread-b"]))
            assert_that([t["title"] for t in archived], equal_to(["Named, never used", "archive me"]))
            assert_that(archived[0]["last_message_id"], none())

        with when("I restore the chat with messages"):
            response = client.post(
                f"{_BASE}/{context.agent.id}/web-chat/threads/thread-b/restore",
                headers=_auth(context),
            )
        with then("it is back in the chat list and gone from the archive"):
            assert_that(response.status_code, equal_to(status.HTTP_204_NO_CONTENT))
            active = client.get(f"{_BASE}/{context.agent.id}/web-chat/threads", headers=_auth(context)).json()
            assert_that([t["thread_id"] for t in active], contains_inanyorder("thread-a", "thread-b"))
            assert_that([t["thread_id"] for t in _archived(context)], equal_to(["thread-empty"]))


def test_archived_chats_page_with_a_thread_cursor():
    with given(_GIVEN) as context:
        for thread_id in ("thread-a", "thread-b", "thread-c"):
            _send(context, thread_id, thread_id=thread_id)
            _archive(context, thread_id)
        with when("I read two archived chats, then the ones after the last shown"):
            first_page = _archived(context, limit=2)
            second_page = _archived(context, limit=2, before_thread_id=first_page[-1]["thread_id"])
        with then("the pages continue in most-recently-archived order"):
            assert_that([t["thread_id"] for t in first_page], equal_to(["thread-c", "thread-b"]))
            assert_that([t["thread_id"] for t in second_page], equal_to(["thread-a"]))


def test_chat_list_cursors_must_match_the_list_they_page():
    with given(_GIVEN) as context:
        sent = _send(context, "hello", thread_id="thread-a")
        responses = [
            context.client.get(f"{_BASE}/{context.agent.id}/web-chat/threads", headers=_auth(context), params=params)
            for params in (
                {"archived": True, "before_message_id": sent["id"]},
                {"before_thread_id": "thread-a"},
            )
        ]
        assert_that(
            [response.status_code for response in responses],
            equal_to([status.HTTP_422_UNPROCESSABLE_CONTENT, status.HTTP_422_UNPROCESSABLE_CONTENT]),
        )


def test_a_viewer_cannot_restore_a_chat():
    with given([*_GIVEN, _switch_to_viewer()]) as context:
        response = context.client.post(
            f"{_BASE}/{context.agent.id}/web-chat/threads/thread-a/restore",
            headers=_auth(context),
        )
        assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def _file(context, *, state: str = "READY", agent_id: UUID | None = None) -> Artifact:
    content = b"quarterly numbers"
    row = Artifact(
        organization_id=context.agent.organization_id,
        agent_id=agent_id or context.agent.id,
        filename="numbers.csv",
        content_type="text/csv",
        size=len(content),
        checksum=hashlib.sha256(content).hexdigest(),
        state=state,
        bucket=f"bucket-{context.agent.id}",
        object_key=f"objects/{uuid7()}",
        published_at=datetime.now(UTC) if state == "READY" else None,
        expires_at=datetime.now(UTC) + timedelta(days=30),
        source="user",
    )
    with Session(context.injector.get(PostgresRepositoryDelegate).engine, expire_on_commit=False) as session:
        session.add(row)
        session.commit()
    return row


def _send_with_files(context, attachment_ids: list[str], **extra):
    return context.client.post(
        f"{_BASE}/{context.agent.id}/web-chat/messages",
        headers=_auth(context),
        json={"text": "What do these show?", "attachment_ids": attachment_ids, **extra},
    )


def test_a_message_can_be_only_files_but_not_empty():
    with given(_GIVEN) as context:
        file = _file(context)
        only_files = _send_with_files(context, [str(file.id)], text="")
        empty = _send_with_files(context, [], text="")
        assert_that(
            (only_files.status_code, only_files.json()["content"], empty.status_code),
            equal_to((status.HTTP_202_ACCEPTED, "", status.HTTP_422_UNPROCESSABLE_CONTENT)),
        )


def test_attached_files_go_to_the_agent_with_the_message_and_show_until_they_expire():
    with given([*_GIVEN[:-1], there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        file = _file(context)
        with when("I send a message with a file"):
            response = _send_with_files(context, [str(file.id)])
            listed = _list(context)
            claimed = context.injector.get(CommunicationDeliveryRepository).claim_next_inbound(
                agent_id=context.agent.id
            )
        expected = {
            "id": str(file.id),
            "filename": "numbers.csv",
            "content_type": "text/csv",
            "size": file.size,
            "available": True,
        }
        with then("the message carries the file, and so does the Delivery the Agent claims"):
            assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))
            assert_that(response.json()["attachments"], equal_to([expected]))
            assert_that(listed[0]["attachments"], equal_to([expected]))
            assert_that(listed[0]["content"], equal_to("What do these show?"))
            assert_that(claimed, is_(not_(none())))
            assert claimed is not None
            assert_that(
                [attachment.model_dump() for attachment in claimed.envelope.attachments],
                equal_to(
                    [{"id": str(file.id), "media_type": "text/csv", "filename": "numbers.csv", "size_bytes": file.size}]
                ),
            )

        with when("the file expires and is purged"):
            with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
                stored = session.get_one(Artifact, file.id)
                stored.state = "DELETED"
                session.add(stored)
                session.commit()
        with then("the message still names it, as no longer available"):
            assert_that(_list(context)[0]["attachments"], equal_to([{**expected, "available": False}]))


def test_only_the_agents_own_finished_files_can_be_attached():
    with given(_GIVEN) as context:
        uploading = _file(context, state="UPLOADING")
        elsewhere = _file(context, agent_id=uuid7())
        ready = _file(context)
        responses = [
            _send_with_files(context, [str(uploading.id)]),
            _send_with_files(context, [str(elsewhere.id)]),
            _send_with_files(context, [str(ready.id), str(ready.id)]),
            _send_with_files(context, [str(uuid7()) for _ in range(11)]),
            _send_with_files(context, [str(ready.id)], approval_id="run_1:1726051234.5"),
        ]
        assert_that(
            [response.status_code for response in responses],
            equal_to(
                [
                    status.HTTP_409_CONFLICT,
                    status.HTTP_404_NOT_FOUND,
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                ]
            ),
        )
        assert_that(_list(context), equal_to([]))
