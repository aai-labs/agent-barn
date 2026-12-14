from unittest.mock import patch

from hamcrest import assert_that, contains_string, equal_to, has_entries, has_item, none, not_

from api.domains.agents.models import AgentStatus, AgentType
from api.domains.agents.repository import AgentRepository
from api.domains.agents.service import AgentService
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
)
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.mcp import call_tool, mcp_request, there_is_a_personal_api_key
from api.tests.steps.organization import there_is_an_organization_with_user_and_access_token
from api.tests.steps.template import there_is_a_template
from api.tests.steps.user import there_is_a_user, there_is_an_access_token_for_user

WRITE_TOOLS = ("start_agent", "stop_agent", "update_agent", "create_agent", "delete_agent")


def _setup(*steps):
    return given(
        [
            set_env_variable(
                {
                    "AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY,
                    "LITELLM_BASE_URL": "http://litellm:4000",
                    "LITELLM_SECRET_NAME": "litellm",
                    "AGENT_DEFAULT_MODEL": "litellm/openrouter/gpt-5-mini",
                    "AGENT_LITELLM_BASE_URL": "http://litellm:4000",
                    "API_EXTERNAL_URL": "https://api.test.com",
                }
            ),
            prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
            prepare_api_server(),
            create_test_client(),
            database_repo_is_ready(),
            database_is_clean(),
            there_is_an_organization_with_user_and_access_token(),
            there_is_a_template(),
            *steps,
        ]
    )


def _a_member(access_role_id=None):
    def step(context):
        there_is_a_user(email="member@example.com", role=OrganizationRole.MEMBER)(context)
        there_is_an_access_token_for_user()(context)
        if access_role_id is None:
            there_is_agent_access()(context)
        else:
            there_is_agent_access(access_role_id=access_role_id)(context)
        there_is_a_personal_api_key()(context)

    return step


def _on_agent(context, tool: str, **arguments) -> dict:
    return call_tool(context, tool, {"agent_id": str(context.agent.id), **arguments})


def _error(result: dict) -> str:
    assert_that(result.get("isError", False), equal_to(True))
    return result["content"][0]["text"]


def _status(context) -> AgentStatus:
    return context.injector.get(AgentRepository).get_by_id(context.agent.id).status


def test_an_editor_starts_and_stops_an_agent():
    with _setup(there_is_an_agent(), _a_member()) as context:
        started = _on_agent(context, "start_agent")["structuredContent"]
        status_after_start = _status(context)
        stopped = _on_agent(context, "stop_agent")["structuredContent"]

        assert_that(started["status"], equal_to("RUNNING"))
        assert_that(status_after_start, equal_to(AgentStatus.RUNNING))
        assert_that(stopped["status"], equal_to("STOPPED"))
        assert_that(_status(context), equal_to(AgentStatus.STOPPED))


def test_a_viewer_cannot_start_an_agent():
    with _setup(there_is_an_agent(), _a_member(AGENT_VIEWER_ROLE_ID)) as context:
        assert_that(_error(_on_agent(context, "start_agent")), contains_string("403"))
        assert_that(_status(context), equal_to(AgentStatus.STOPPED))


def test_a_read_only_key_sees_list_templates_but_no_manage_write_tools():
    with _setup(there_is_an_agent(), there_is_a_personal_api_key("READ_ONLY")) as context:
        tools = [tool["name"] for tool in mcp_request(context, "tools/list").json()["result"]["tools"]]
        refused = _on_agent(context, "start_agent")

        assert_that(tools, has_item("list_templates"))
        for tool in WRITE_TOOLS:
            assert_that(tools, not_(has_item(tool)))
        assert_that(_error(refused), contains_string("read-only"))


def test_update_renames_a_stopped_agent_and_a_running_one_needs_restart():
    with _setup(there_is_an_agent(name="Old"), there_is_a_personal_api_key()) as context:
        renamed = _on_agent(context, "update_agent", name="New")["structuredContent"]
        _on_agent(context, "start_agent")
        refused = _on_agent(context, "update_agent", name="Newer")

        assert_that(renamed["name"], equal_to("New"))
        assert_that(_error(refused), contains_string("409"))


def test_an_owner_creates_a_stopped_agent_from_a_listed_template():
    with _setup(there_is_a_personal_api_key()) as context:
        templates = call_tool(context, "list_templates")["structuredContent"]["items"]
        created = call_tool(context, "create_agent", {"name": "Fresh", "template_key": "test-template"})

        assert_that(templates, has_item(has_entries(template_key="test-template")))
        assert_that(created["structuredContent"], has_entries(name="Fresh", status="STOPPED"))
        assert_that(created["structuredContent"]["allowed_actions"], has_item("agent.delete"))


def test_delete_needs_the_exact_name_and_the_owner_role():
    with _setup(there_is_an_agent(name="Support"), there_is_a_personal_api_key()) as context:
        owner_key = context.api_key
        wrong_name = _on_agent(context, "delete_agent", confirm_name="support")
        _a_member()(context)
        editor = _on_agent(context, "delete_agent", confirm_name="Support")
        context.api_key = owner_key
        deleted = _on_agent(context, "delete_agent", confirm_name="Support")
        after = _on_agent(context, "get_agent")

        assert_that(_error(wrong_name), contains_string("confirm_name"))
        assert_that(_error(editor), contains_string("403"))
        assert_that(deleted["content"][0]["text"], equal_to("Deleted Support."))
        assert_that(_error(after), contains_string("404"))


def test_update_resets_the_model_and_turn_limit_to_their_defaults():
    with _setup(
        there_is_an_agent(agent_type=AgentType.HERMES, model="litellm/openrouter/gpt-5"),
        there_is_a_personal_api_key(),
    ) as context:
        limited = _on_agent(context, "update_agent", max_turns=150)["structuredContent"]
        both = _on_agent(context, "update_agent", model="litellm/openrouter/gpt-5-mini", reset_model=True)
        reset = _on_agent(context, "update_agent", reset_model=True, reset_max_turns=True)["structuredContent"]
        stored = context.injector.get(AgentRepository).get_by_id(context.agent.id)

        assert_that(limited["max_turns"], equal_to(150))
        assert_that(_error(both), contains_string("not both"))
        assert_that(reset["max_turns"], none())
        assert_that(stored.model, equal_to(""))
        assert_that(stored.max_turns, none())


def test_delete_refuses_an_agent_renamed_after_the_name_was_checked():
    with _setup(there_is_an_agent(name="Support"), there_is_a_personal_api_key()) as context:
        repository = context.injector.get(AgentRepository)
        agent = repository.get_by_id(context.agent.id)
        agent.name = "Billing"
        repository.save(agent)
        read = AgentService.get_agent

        def read_before_the_rename(self, agent_id, current):
            return read(self, agent_id, current).model_copy(update={"name": "Support"})

        with patch.object(AgentService, "get_agent", read_before_the_rename):
            refused = _on_agent(context, "delete_agent", confirm_name="Support")

        assert_that(_error(refused), contains_string("confirm_name"))
        assert_that(repository.get_by_id(context.agent.id).deleted_at, none())
