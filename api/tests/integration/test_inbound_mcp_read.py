from hamcrest import assert_that, contains_string, equal_to, has_entries, has_item

from api.domains.agent_tasks.models import AgentTaskCreate
from api.domains.agent_tasks.service import AgentTaskService
from api.domains.communications.models import CommunicationPlatform
from api.domains.rbac.catalog import AGENT_VIEWER_ROLE_ID
from api.domains.users.organization_users.models import OrganizationRole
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
from api.tests.steps.communication import (
    SEEDED_CHANNEL_ID,
    SEEDED_TEXT,
    SEEDED_TOOL_NAME,
    there_are_tool_calls,
    there_is_a_connection,
    there_is_a_message,
)
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.mcp import call_tool, mcp_request, there_is_a_personal_api_key
from api.tests.steps.organization import there_is_an_organization_with_user_and_access_token
from api.tests.steps.user import there_is_a_user, there_is_an_access_token_for_user

READ_TOOLS = (
    "get_agent",
    "list_agent_tasks",
    "get_agent_task",
    "list_conversation_channels",
    "get_conversation",
    "list_tool_calls",
)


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
            there_is_an_agent(name="Support"),
            there_is_a_connection(CommunicationPlatform.SLACK),
            there_is_a_message(),
            there_are_tool_calls(),
            _a_task,
            *steps,
        ]
    )


def _a_task(context):
    context.task = context.injector.get(AgentTaskService).create_task(
        context.organization.id, context.agent.id, AgentTaskCreate(title="Reconcile invoices")
    )


def _a_member(access_role_id=None):
    def step(context):
        there_is_a_user(email="member@example.com", role=OrganizationRole.MEMBER)(context)
        there_is_an_access_token_for_user()(context)
        if access_role_id is not None:
            there_is_agent_access(access_role_id=access_role_id)(context)
        there_is_a_personal_api_key()(context)

    return step


def _arguments(context, tool: str) -> dict:
    agent = {"agent_id": str(context.agent.id)}
    return {
        "get_agent_task": {**agent, "task_id": str(context.task.id)},
        "get_conversation": {**agent, "connection_id": str(context.connection.id), "channel_id": SEEDED_CHANNEL_ID},
    }.get(tool, agent)


def _read(context, tool: str) -> dict:
    return call_tool(context, tool, _arguments(context, tool))


def test_a_read_only_key_reads_an_agent_its_tasks_conversations_and_tool_calls():
    with _setup(there_is_a_personal_api_key("READ_ONLY")) as context:
        listed = mcp_request(context, "tools/list").json()["result"]["tools"]
        results = {tool: _read(context, tool)["structuredContent"] for tool in READ_TOOLS}

        for tool in READ_TOOLS:
            assert_that(listed, has_item(has_entries(name=tool, annotations=has_entries(readOnlyHint=True))))
        assert_that(results["get_agent"], has_entries(name="Support", status="STOPPED"))
        assert_that(results["list_agent_tasks"]["items"], has_item(has_entries(title="Reconcile invoices")))
        assert_that(results["get_agent_task"], has_entries(id=str(context.task.id), title="Reconcile invoices"))
        assert_that(
            results["list_conversation_channels"]["channels"], has_item(has_entries(channel_id=SEEDED_CHANNEL_ID))
        )
        assert_that(
            [thread["root"]["content"] for thread in results["get_conversation"]["threads"]], equal_to([SEEDED_TEXT])
        )
        assert_that(results["list_tool_calls"]["items"], has_item(has_entries(tool_name=SEEDED_TOOL_NAME)))


def test_a_viewer_reads_every_read_tool():
    with _setup(_a_member(AGENT_VIEWER_ROLE_ID)) as context:
        for tool in READ_TOOLS:
            assert_that(_read(context, tool).get("isError", False), equal_to(False))


def test_an_agent_the_member_cannot_see_is_not_found_on_every_read_tool():
    with _setup(_a_member()) as context:
        for tool in READ_TOOLS:
            assert_that(_read(context, tool)["content"][0]["text"], contains_string("404"))


def test_an_agent_of_another_organization_is_not_found():
    with _setup(there_is_an_agent_in_another_org(), there_is_a_personal_api_key()) as context:
        result = call_tool(context, "get_agent", {"agent_id": str(context.other_org_agent.id)})

        assert_that(result["content"][0]["text"], contains_string("404"))
