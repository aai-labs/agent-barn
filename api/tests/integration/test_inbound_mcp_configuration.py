from unittest.mock import patch

from hamcrest import assert_that, contains_string, equal_to, has_item, none, not_

from api.domains.agents.models import AgentStatus
from api.domains.agents.override_repository import AgentOverrideRepository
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


def _on_agent(context, tool: str, **arguments) -> dict:
    return call_tool(context, tool, {"agent_id": str(context.agent.id), **arguments})


def _error(result: dict) -> str:
    assert_that(result.get("isError", False), equal_to(True))
    return result["content"][0]["text"]


def test_edit_starts_a_draft_and_later_edits_need_its_current_token():
    with _setup(there_is_an_agent(), there_is_a_personal_api_key()) as context:
        first = _on_agent(context, "edit_configuration", soul_md="# First")["structuredContent"]["draft"]
        without_token = _on_agent(context, "edit_configuration", soul_md="# Second")
        second = _on_agent(context, "edit_configuration", soul_md="# Second", draft_updated_at=first["updated_at"])
        stale = _on_agent(context, "edit_configuration", soul_md="# Third", draft_updated_at=first["updated_at"])
        read = _on_agent(context, "get_agent_configuration")["structuredContent"]

        assert_that(first["soul_md"], equal_to("# First"))
        assert_that(_error(without_token), contains_string("draft_updated_at"))
        assert_that(second["structuredContent"]["draft"]["soul_md"], equal_to("# Second"))
        assert_that(_error(stale), contains_string("409"))
        assert_that(read["draft"]["soul_md"], equal_to("# Second"))


def test_an_edit_carrying_the_token_of_a_draft_published_since_is_refused():
    with _setup(there_is_an_agent(), there_is_a_personal_api_key()) as context:
        draft = _on_agent(context, "edit_configuration", soul_md="# Read")["structuredContent"]["draft"]
        _on_agent(
            context, "edit_configuration", soul_md="# Published", draft_updated_at=draft["updated_at"], publish=True
        )
        stale = _on_agent(
            context, "edit_configuration", soul_md="# Stale", draft_updated_at=draft["updated_at"], publish=True
        )
        rest = context.client.get(
            f"/api/v1/organizations/{context.organization.id}/agents/{context.agent.id}/configuration",
            headers={"Authorization": f"Bearer {context.access_token}"},
        ).json()

        assert_that(_error(stale), contains_string("published or discarded"))
        assert_that(_on_agent(context, "get_agent_configuration")["structuredContent"]["draft"], none())
        assert_that(len(rest["override_versions"]), equal_to(1))


def test_a_published_version_is_selected_only_once_the_agent_is_stopped():
    with _setup(there_is_an_agent(status=AgentStatus.RUNNING), there_is_a_personal_api_key()) as context:
        published = _on_agent(context, "edit_configuration", soul_md="# Published", publish=True)["structuredContent"]
        version = published["published"]["version"]
        rest = context.client.get(
            f"/api/v1/organizations/{context.organization.id}/agents/{context.agent.id}/configuration",
            headers={"Authorization": f"Bearer {context.access_token}"},
        ).json()
        while_running = _on_agent(
            context,
            "select_configuration",
            selection_type="override",
            override_version=version,
            expected_agent_updated_at=_on_agent(context, "get_agent")["structuredContent"]["updated_at"],
        )
        _on_agent(context, "stop_agent")
        selected = _on_agent(
            context,
            "select_configuration",
            selection_type="override",
            override_version=version,
            expected_agent_updated_at=_on_agent(context, "get_agent")["structuredContent"]["updated_at"],
        )

        assert_that(published["draft"], equal_to(None))
        assert_that([item["version"] for item in rest["override_versions"]], has_item(version))
        assert_that(_error(while_running), contains_string("409"))
        assert_that(selected["structuredContent"]["override_version"], equal_to(version))


def test_a_viewer_reads_the_configuration_but_cannot_edit_it():
    def as_viewer(context):
        there_is_a_user(email="viewer@example.com", role=OrganizationRole.MEMBER)(context)
        there_is_an_access_token_for_user()(context)
        there_is_agent_access(access_role_id=AGENT_VIEWER_ROLE_ID)(context)
        there_is_a_personal_api_key()(context)

    with _setup(there_is_an_agent(), as_viewer) as context:
        read = _on_agent(context, "get_agent_configuration")
        edit = _on_agent(context, "edit_configuration", soul_md="# Nope")

        assert_that(read.get("isError", False), equal_to(False))
        assert_that(_error(edit), contains_string("403"))


def test_a_read_only_key_reads_but_does_not_see_the_configuration_write_tools():
    with _setup(there_is_an_agent(), there_is_a_personal_api_key("READ_ONLY")) as context:
        tools = [tool["name"] for tool in mcp_request(context, "tools/list").json()["result"]["tools"]]
        edit = _on_agent(context, "edit_configuration", soul_md="# Nope")

        assert_that(tools, has_item("get_agent_configuration"))
        assert_that(tools, not_(has_item("edit_configuration")))
        assert_that(tools, not_(has_item("select_configuration")))
        assert_that(_error(edit), contains_string("read-only"))


def test_clear_description_removes_it_and_cannot_come_with_a_new_one():
    with _setup(there_is_an_agent(), there_is_a_personal_api_key()) as context:
        described = _on_agent(context, "edit_configuration", description="Answers billing questions")
        draft = described["structuredContent"]["draft"]
        both = _on_agent(
            context,
            "edit_configuration",
            description="Other",
            clear_description=True,
            draft_updated_at=draft["updated_at"],
        )
        cleared = _on_agent(context, "edit_configuration", clear_description=True, draft_updated_at=draft["updated_at"])

        assert_that(draft["description"], equal_to("Answers billing questions"))
        assert_that(_error(both), contains_string("not both"))
        assert_that(cleared["structuredContent"]["draft"]["description"], none())


def test_an_edit_that_finds_a_draft_started_meanwhile_is_refused_and_leaves_it_alone():
    with _setup(there_is_an_agent(), there_is_a_personal_api_key()) as context:
        _on_agent(context, "edit_configuration", soul_md="# Theirs")
        read = AgentOverrideRepository.get_draft
        calls = []

        def missing_on_first_read(self, agent_id, organization_id):
            calls.append(agent_id)
            return None if len(calls) == 1 else read(self, agent_id, organization_id)

        with patch.object(AgentOverrideRepository, "get_draft", missing_on_first_read):
            refused = _on_agent(context, "edit_configuration", soul_md="# Mine")
        kept = _on_agent(context, "get_agent_configuration")["structuredContent"]["draft"]

        assert_that(_error(refused), contains_string("draft_updated_at"))
        assert_that(kept["soul_md"], equal_to("# Theirs"))
