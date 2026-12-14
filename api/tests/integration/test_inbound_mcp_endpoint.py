from datetime import UTC, datetime, timedelta
from uuid import uuid7

from hamcrest import assert_that, contains_inanyorder, equal_to, has_entries, has_item

from api.domains.api_keys.repository import ApiKeyRepository
from api.domains.api_keys.service import hash_token
from api.domains.users.organization_users.models import OrganizationRole
from api.tests.core.givenpy import given
from api.tests.core.modules import create_test_client, prepare_api_server, prepare_injector
from api.tests.steps.agent import there_is_agent_access, there_is_an_agent, there_is_an_agent_in_another_org
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.mcp import call_tool, mcp_request, there_is_a_personal_api_key
from api.tests.steps.organization import there_is_an_organization_with_user_and_access_token
from api.tests.steps.user import there_is_a_user, there_is_an_access_token_for_user

CURRENT_PROTOCOL_VERSION = "2026-07-28"


def _setup(*steps):
    return given(
        [
            prepare_injector(),
            prepare_api_server(),
            create_test_client(),
            database_repo_is_ready(),
            database_is_clean(),
            there_is_an_organization_with_user_and_access_token(),
            *steps,
        ]
    )


def _agent_names(result: dict) -> list[str]:
    return [agent["name"] for agent in result["structuredContent"]["items"]]


def test_owner_lists_agents_of_the_path_organization_only():
    with _setup(
        there_is_an_agent(name="Support"),
        there_is_an_agent_in_another_org(name="Elsewhere"),
        there_is_a_personal_api_key(),
    ) as context:
        result = call_tool(context, "list_agents")

        assert_that(result.get("isError", False), equal_to(False))
        assert_that(_agent_names(result), equal_to(["Support"]))


def _remember_agent_as_shared(context):
    context.shared_agent = context.agent


def _share_with_member(context):
    there_is_agent_access(agent_id=context.shared_agent.id)(context)


def test_member_sees_only_agents_shared_with_them():
    with _setup(
        there_is_an_agent(name="Shared"),
        _remember_agent_as_shared,
        there_is_an_agent(name="Private"),
        there_is_a_user(email="member@example.com", role=OrganizationRole.MEMBER),
        there_is_an_access_token_for_user(),
        _share_with_member,
        there_is_a_personal_api_key(),
    ) as context:
        assert_that(_agent_names(call_tool(context, "list_agents")), contains_inanyorder("Shared"))


def test_read_only_key_lists_and_calls_read_tools():
    with _setup(there_is_an_agent(name="Support"), there_is_a_personal_api_key("READ_ONLY")) as context:
        tools = mcp_request(context, "tools/list").json()["result"]["tools"]

        assert_that(
            tools,
            has_item(has_entries(name="list_agents", annotations=has_entries(readOnlyHint=True))),
        )
        assert_that(_agent_names(call_tool(context, "list_agents")), equal_to(["Support"]))


def test_missing_unknown_and_session_credentials_are_unauthorized():
    with _setup(there_is_a_personal_api_key()) as context:
        for token in ("", "abk_not-a-real-key", context.access_token):
            response = mcp_request(context, "tools/list", token=token)

            assert_that(response.status_code, equal_to(401))
            assert_that(
                response.headers.get("www-authenticate"),
                equal_to(
                    'Bearer resource_metadata="http://localhost:3000/.well-known/oauth-protected-resource'
                    f'/api/v1/organizations/{context.organization.id}/mcp"'
                ),
            )


def test_revoked_key_is_unauthorized():
    with _setup(there_is_a_personal_api_key()) as context:
        context.client.delete(
            f"/api/v1/auth/me/api-keys/{context.api_key_id}",
            headers={"Authorization": f"Bearer {context.access_token}"},
        )

        assert_that(mcp_request(context, "tools/list").status_code, equal_to(401))


def test_expired_key_is_unauthorized():
    with _setup(there_is_a_personal_api_key()) as context:
        repository = context.injector.get(ApiKeyRepository)
        key = repository.get_by_hash(hash_token(context.api_key))
        key.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        repository.delegate.save(key)

        assert_that(mcp_request(context, "tools/list").status_code, equal_to(401))


def test_key_is_forbidden_in_an_organization_the_user_does_not_belong_to():
    with _setup(there_is_a_personal_api_key()) as context:
        assert_that(mcp_request(context, "tools/list", organization_id=uuid7()).status_code, equal_to(403))


def test_foreign_browser_origin_is_forbidden():
    with _setup(there_is_a_personal_api_key()) as context:
        response = mcp_request(context, "tools/list", headers={"Origin": "https://evil.example"})

        assert_that(response.status_code, equal_to(403))


def test_get_is_not_allowed():
    with _setup(there_is_a_personal_api_key()) as context:
        response = context.client.get(f"/api/v1/organizations/{context.organization.id}/mcp")

        assert_that(response.status_code, equal_to(405))


def test_legacy_client_can_initialize():
    with _setup(there_is_a_personal_api_key()) as context:
        response = mcp_request(
            context,
            "initialize",
            {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}},
        )

        assert_that(response.json()["result"]["serverInfo"], has_entries(name="Agent Barn"))


def test_current_protocol_client_lists_tools_and_mismatched_headers_are_rejected():
    with _setup(there_is_a_personal_api_key()) as context:
        modern = {"MCP-Protocol-Version": CURRENT_PROTOCOL_VERSION, "Mcp-Method": "tools/list"}
        envelope = {
            "_meta": {
                "io.modelcontextprotocol/protocolVersion": CURRENT_PROTOCOL_VERSION,
                "io.modelcontextprotocol/clientCapabilities": {},
            }
        }
        listed = mcp_request(context, "tools/list", envelope, headers=modern)
        mismatched = mcp_request(context, "tools/list", envelope, headers={**modern, "Mcp-Method": "tools/call"})

        assert_that(listed.json()["result"]["tools"], has_item(has_entries(name="list_agents")))
        assert_that(mismatched.status_code, equal_to(400))
