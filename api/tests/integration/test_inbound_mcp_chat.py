import asyncio

from hamcrest import assert_that, contains_string, equal_to, has_entries, has_item, not_

from api.domains.agents.models import AgentStatus
from api.domains.auth.models import CurrentUserContext
from api.domains.communications.delivery_repository import CommunicationDeliveryRepository
from api.domains.rbac.catalog import AGENT_VIEWER_ROLE_ID
from api.domains.users.organization_users.models import OrganizationRole
from api.domains.web_chat.models import WebChatTurnRead
from api.domains.web_chat.service import SentWebChatMessage, WebChatService
from api.tests.core.givenpy import given
from api.tests.core.modules import create_test_client, prepare_api_server, prepare_injector, set_env_variable
from api.tests.steps.agent import (
    TEST_ENCRYPTION_KEY,
    MockK8sModule,
    MockLiteLLMModule,
    there_is_agent_access,
    there_is_an_agent,
    there_is_an_agent_in_another_org,
)
from api.tests.steps.communication import the_agent_replies
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.mcp import call_tool, mcp_request, there_is_a_personal_api_key
from api.tests.steps.organization import there_is_an_organization_with_user_and_access_token
from api.tests.steps.user import there_is_a_user, there_is_an_access_token_for_user


def _setup(*steps):
    return given(
        [
            set_env_variable({"AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY}),
            prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
            prepare_api_server(),
            create_test_client(),
            database_repo_is_ready(),
            database_is_clean(),
            there_is_an_organization_with_user_and_access_token(),
            *steps,
        ]
    )


def _send(context, text: str = "hello", **arguments) -> dict:
    return call_tool(
        context, "send_message", {"agent_id": str(context.agent.id), "text": text, "wait_seconds": 0, **arguments}
    )


def _member(context) -> CurrentUserContext:
    return CurrentUserContext(
        user=context.user,
        organization_ids=[context.organization.id],
        user_organization_map={context.organization.id: context.organization_user},
        current_user_organization=context.organization_user,
    )


def _send_in_chat(context, text: str, chat_id: str) -> SentWebChatMessage:
    return context.injector.get(WebChatService).send_turn_message(context.agent.id, text, chat_id, _member(context))


def _follow(context, sent: SentWebChatMessage, chat_id: str) -> WebChatTurnRead:
    chats = context.injector.get(WebChatService)
    return asyncio.run(chats.await_reply(context.agent.id, _member(context), chat_id, sent, 0))


def _switch_to_viewer(context):
    there_is_a_user(email="viewer@example.com", role=OrganizationRole.MEMBER)(context)
    there_is_an_access_token_for_user()(context)
    there_is_agent_access(access_role_id=AGENT_VIEWER_ROLE_ID)(context)
    there_is_a_personal_api_key()(context)


def test_a_new_chat_is_a_web_chat_thread_and_its_reply_can_be_read_later():
    with _setup(there_is_an_agent(status=AgentStatus.RUNNING), there_is_a_personal_api_key()) as context:
        turn = _send(context)["structuredContent"]
        the_agent_replies(context, "hi there")
        messages = call_tool(context, "get_messages", {"agent_id": str(context.agent.id), "chat_id": turn["chat_id"]})[
            "structuredContent"
        ]["messages"]
        web_chat = context.client.get(
            f"/api/v1/organizations/{context.organization.id}/agents/{context.agent.id}/web-chat/messages",
            params={"thread_id": turn["chat_id"]},
            headers={"Authorization": f"Bearer {context.access_token}"},
        ).json()
        chats = call_tool(context, "list_chats", {"agent_id": str(context.agent.id)})["structuredContent"]["chats"]

        assert_that(turn, has_entries(status="pending", message=has_entries(content="hello")))
        assert_that([message["content"] for message in messages], equal_to(["hello", "hi there"]))
        assert_that([message["content"] for message in web_chat], equal_to(["hello", "hi there"]))
        assert_that(chats, has_item(has_entries(thread_id=turn["chat_id"])))


def test_a_follow_up_continues_the_same_chat():
    with _setup(there_is_an_agent(status=AgentStatus.RUNNING), there_is_a_personal_api_key()) as context:
        first = _send(context, "one")["structuredContent"]
        the_agent_replies(context, "first answer")
        second = _send(context, "two", chat_id=first["chat_id"])["structuredContent"]

        assert_that(second["chat_id"], equal_to(first["chat_id"]))


def test_a_turn_the_agent_finished_before_the_wait_began_returns_its_reply():
    with _setup(there_is_an_agent(status=AgentStatus.RUNNING)) as context:
        sent = _send_in_chat(context, "hello", "chat-1")
        the_agent_replies(context, "hi there")
        context.injector.get(CommunicationDeliveryRepository).complete_runtime_delivery(
            sent.delivery_id, agent_id=context.agent.id, succeeded=True
        )

        turn = _follow(context, sent, "chat-1")

        assert_that(turn.status, equal_to("completed"))
        assert_that([reply.content for reply in turn.replies], equal_to(["hi there"]))


def test_a_late_reply_to_an_earlier_message_is_not_part_of_the_next_turn():
    with _setup(there_is_an_agent(status=AgentStatus.RUNNING)) as context:
        _send_in_chat(context, "first", "chat-1")
        second = _send_in_chat(context, "second", "chat-1")
        the_agent_replies(context, "answer to the first")

        turn = _follow(context, second, "chat-1")

        assert_that(turn.status, equal_to("pending"))
        assert_that(turn.replies, equal_to([]))


def test_a_stopped_agent_is_refused():
    with _setup(there_is_an_agent(status=AgentStatus.STOPPED), there_is_a_personal_api_key()) as context:
        result = _send(context)

        assert_that(result["isError"], equal_to(True))
        assert_that(result["content"][0]["text"], contains_string("409"))


def test_a_viewer_cannot_send_but_can_read():
    with _setup(there_is_an_agent(status=AgentStatus.RUNNING), _switch_to_viewer) as context:
        sent = _send(context)
        read = call_tool(context, "get_messages", {"agent_id": str(context.agent.id)})

        assert_that(sent["content"][0]["text"], contains_string("403"))
        assert_that(read.get("isError", False), equal_to(False))


def test_read_only_key_does_not_see_or_call_write_tools():
    with _setup(there_is_an_agent(status=AgentStatus.RUNNING), there_is_a_personal_api_key("READ_ONLY")) as context:
        tools = [tool["name"] for tool in mcp_request(context, "tools/list").json()["result"]["tools"]]
        sent = _send(context)
        read = call_tool(context, "get_messages", {"agent_id": str(context.agent.id)})

        assert_that(tools, not_(has_item("send_message")))
        assert_that(tools, not_(has_item("stop_generation")))
        assert_that(tools, has_item("get_messages"))
        assert_that(sent["content"][0]["text"], contains_string("read-only"))
        assert_that(read.get("isError", False), equal_to(False))


def test_an_agent_of_another_organization_is_not_found():
    with _setup(there_is_an_agent_in_another_org(), there_is_a_personal_api_key()) as context:
        result = call_tool(context, "get_messages", {"agent_id": str(context.other_org_agent.id)})

        assert_that(result["content"][0]["text"], contains_string("404"))
