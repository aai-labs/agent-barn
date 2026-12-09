from datetime import UTC, datetime, timedelta
from uuid import uuid4

from hamcrest import assert_that, contains_string, equal_to, has_entries, has_item, is_not, not_none
from sqlmodel import Session, select

from api.domains.api_keys.service import hash_token
from api.domains.connected_apps.models import ConnectedApp, ConnectedAppToken
from api.domains.users.repository import UserRepository
from api.tests.core.givenpy import given
from api.tests.core.modules import create_test_client, prepare_api_server, prepare_injector
from api.tests.steps.agent import there_is_an_agent
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.mcp import call_tool, mcp_request
from api.tests.steps.oauth import (
    FORM,
    an_app_has_a_code,
    exchange_code,
    refresh_tokens,
    there_is_a_connected_app,
)
from api.tests.steps.organization import there_is_an_organization_with_user_and_access_token

WRITE_TOOLS = {"start_agent", "stop_agent", "send_message", "delete_agent"}


def _setup(*steps):
    return given(
        [
            prepare_injector(),
            prepare_api_server(),
            create_test_client(),
            database_repo_is_ready(),
            database_is_clean(),
            there_is_an_organization_with_user_and_access_token(),
            there_is_an_agent(name="Support"),
            *steps,
        ]
    )


def _agent_names(result: dict) -> list[str]:
    return [agent["name"] for agent in result["structuredContent"]["items"]]


def _tool_names(context, token: str) -> set[str]:
    return {tool["name"] for tool in mcp_request(context, "tools/list", token=token).json()["result"]["tools"]}


def test_an_approved_app_gets_tokens_that_work_at_the_mcp_endpoint():
    with _setup(an_app_has_a_code()) as context:
        response = exchange_code(context)
        tokens = response.json()
        with Session(context.postgres_delegate.engine) as session:
            connected_app = session.exec(select(ConnectedApp)).one()

        assert_that(response.status_code, equal_to(200))
        assert_that(response.headers["cache-control"], equal_to("no-store"))
        assert_that(tokens, has_entries(token_type="Bearer", expires_in=3600, scope="agents:read agents:write"))
        assert_that(tokens["access_token"][:4], equal_to("abo_"))
        assert_that(
            (connected_app.user_id, connected_app.organization_id),
            equal_to((context.user.id, context.organization.id)),
        )
        assert_that(
            _agent_names(call_tool(context, "list_agents", token=tokens["access_token"])), equal_to(["Support"])
        )
        assert_that(sorted(_tool_names(context, tokens["access_token"])), has_item("start_agent"))


def test_a_code_is_refused_for_the_wrong_verifier_app_or_redirect_and_works_only_once():
    with _setup(an_app_has_a_code()) as context:
        wrong_verifier = exchange_code(context, code_verifier="w" * 43)
        wrong_app = exchange_code(context, client_id=str(uuid4()))
        wrong_redirect = exchange_code(context, redirect_uri="https://app.example/other")
        wrong_resource = exchange_code(context, resource="https://elsewhere.example/mcp")
        first = exchange_code(context)
        again = exchange_code(context)

        for refused in (wrong_verifier, wrong_app, wrong_redirect, wrong_resource, again):
            assert_that((refused.status_code, refused.json()["error"]), equal_to((400, "invalid_grant")))
        assert_that(first.status_code, equal_to(200))


def test_refresh_rotates_and_reusing_an_old_refresh_token_revokes_the_app():
    with _setup(there_is_a_connected_app()) as context:
        first = context.oauth_tokens
        rotated = refresh_tokens(context, first["refresh_token"]).json()
        works_before_reuse = mcp_request(context, "tools/list", token=rotated["access_token"]).status_code
        reused = refresh_tokens(context, first["refresh_token"])
        after_reuse = mcp_request(context, "tools/list", token=rotated["access_token"])
        rotated_again = refresh_tokens(context, rotated["refresh_token"])

        assert_that(rotated["refresh_token"], is_not(equal_to(first["refresh_token"])))
        assert_that(works_before_reuse, equal_to(200))
        assert_that((reused.status_code, reused.json()["error"]), equal_to((400, "invalid_grant")))
        assert_that(after_reuse.status_code, equal_to(401))
        assert_that(rotated_again.json()["error"], equal_to("invalid_grant"))


def test_a_read_only_grant_sees_and_runs_only_read_tools():
    with _setup(there_is_a_connected_app("READ_ONLY")) as context:
        token = context.oauth_tokens["access_token"]
        tools = _tool_names(context, token)
        started = call_tool(context, "start_agent", {"agent_id": str(context.agent.id)}, token=token)

        assert_that(context.oauth_tokens["scope"], equal_to("agents:read"))
        assert_that(tools & WRITE_TOOLS, equal_to(set()))
        assert_that(started["isError"], equal_to(True))
        assert_that(started["content"][0]["text"], contains_string("connected with read-only access"))


def test_a_token_only_works_at_its_own_organizations_mcp_endpoint():
    with _setup(there_is_a_connected_app()) as context:
        token = context.oauth_tokens["access_token"]
        other_organization = mcp_request(context, "tools/list", token=token, organization_id=uuid4())
        rest = context.client.get("/api/v1/auth/context", headers={"Authorization": f"Bearer {token}"})

        assert_that(other_organization.status_code, equal_to(401))
        assert_that(rest.status_code, equal_to(401))


def test_a_password_change_ends_a_live_access_token():
    with _setup(there_is_a_connected_app()) as context:
        token = context.oauth_tokens["access_token"]
        before = mcp_request(context, "tools/list", token=token)
        users = context.injector.get(UserRepository)
        user = users.get(context.user.id)
        assert_that(user, not_none())
        user.security_stamp = "changed-by-a-password-reset"
        users.save(user)
        after = mcp_request(context, "tools/list", token=token)

        assert_that(before.status_code, equal_to(200))
        assert_that(after.status_code, equal_to(401))


def test_a_password_change_or_expiry_ends_the_grant_and_points_at_the_metadata():
    with _setup(there_is_a_connected_app()) as context:
        token = context.oauth_tokens["access_token"]
        with Session(context.postgres_delegate.engine) as session:
            stored = session.exec(
                select(ConnectedAppToken).where(ConnectedAppToken.token_hash == hash_token(token))
            ).one()
            stored.expires_at = datetime.now(UTC) - timedelta(seconds=1)
            session.add(stored)
            session.commit()
        expired = mcp_request(context, "tools/list", token=token)
        users = context.injector.get(UserRepository)
        user = users.get(context.user.id)
        assert_that(user, not_none())
        user.security_stamp = "changed-by-a-password-reset"
        users.save(user)
        refreshed = refresh_tokens(context, context.oauth_tokens["refresh_token"])

        assert_that(expired.status_code, equal_to(401))
        assert_that(
            expired.headers["www-authenticate"],
            equal_to(
                'Bearer resource_metadata="http://localhost:3000/.well-known/oauth-protected-resource'
                f'/api/v1/organizations/{context.organization.id}/mcp"'
            ),
        )
        assert_that(refreshed.json()["error"], equal_to("invalid_grant"))


def test_revoking_an_access_token_or_a_refresh_token():
    with _setup(there_is_a_connected_app()) as context:
        tokens = context.oauth_tokens

        def revoke(token: str):
            return context.client.post(
                "/api/v1/oauth/revoke", data={"token": token, "client_id": context.oauth_client_id}, headers=FORM
            )

        unknown = revoke("abo_" + "x" * 43)
        access_revoked = revoke(tokens["access_token"])
        access_after = mcp_request(context, "tools/list", token=tokens["access_token"])
        refresh_revoked = revoke(tokens["refresh_token"])
        refresh_after = refresh_tokens(context, tokens["refresh_token"])

        assert_that(
            (unknown.status_code, access_revoked.status_code, refresh_revoked.status_code), equal_to((200, 200, 200))
        )
        assert_that(access_after.status_code, equal_to(401))
        assert_that(refresh_after.json()["error"], equal_to("invalid_grant"))


def test_unknown_grant_types_and_missing_fields_are_oauth_errors():
    with _setup() as context:
        unknown = context.client.post("/api/v1/oauth/token", data={"grant_type": "password"}, headers=FORM)
        missing = context.client.post("/api/v1/oauth/token", data={"grant_type": "authorization_code"}, headers=FORM)

        assert_that(unknown.json()["error"], equal_to("unsupported_grant_type"))
        assert_that(missing.json()["error"], equal_to("invalid_request"))


def test_discovery_metadata_describes_the_endpoint_and_the_authorization_server():
    with _setup() as context:
        resource = context.client.get(
            f"/.well-known/oauth-protected-resource/api/v1/organizations/{context.organization.id}/mcp"
        ).json()
        server = context.client.get("/.well-known/oauth-authorization-server/api/v1/oauth").json()

        assert_that(
            resource,
            has_entries(
                resource=f"http://localhost:3000/api/v1/organizations/{context.organization.id}/mcp",
                authorization_servers=["http://localhost:3000/api/v1/oauth"],
                scopes_supported=["agents:read", "agents:write"],
            ),
        )
        assert_that(
            server,
            has_entries(
                issuer="http://localhost:3000/api/v1/oauth",
                authorization_endpoint="http://localhost:3000/api/v1/oauth/authorize",
                token_endpoint="http://localhost:3000/api/v1/oauth/token",
                registration_endpoint="http://localhost:3000/api/v1/oauth/register",
                code_challenge_methods_supported=["S256"],
                token_endpoint_auth_methods_supported=["none"],
                client_id_metadata_document_supported=True,
                authorization_response_iss_parameter_supported=True,
            ),
        )
