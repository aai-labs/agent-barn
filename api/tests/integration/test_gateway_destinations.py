import json
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

import httpx
import pytest
from fastapi import status
from sqlalchemy.exc import OperationalError

from api.domains.agents.models import (
    PROVIDER_DISPLAY_NAMES,
    AgentSecret,
    AgentStatus,
    GithubContent,
    GmailAppPasswordContent,
    SecretProvider,
    encrypt_content,
)
from api.domains.agents.repository import AgentRepository
from api.domains.credential_gateway.models import GatewayToken, hash_token, issue_token_value
from api.domains.credential_gateway.repository import GatewayTokenRepository
from api.domains.custom_api import request as custom_api_request
from api.domains.custom_api.models import CustomApiConnection
from api.domains.egress.models import EgressOutcome, EgressRoute, NetworkAccessMode
from api.domains.egress.repository import EgressRepository
from api.domains.integrations.plugins.providers import GMAIL_SERVED_BASE_URL
from api.domains.integrations.repository import IntegrationRepository
from api.domains.mcp_servers import gateway as mcp_gateway
from api.domains.mcp_servers.models import McpServerScope, OrganizationMcpServer
from api.domains.mcp_servers.repository import McpServerRepository
from api.infrastructure.crypto import encrypt_token
from api.infrastructure.google.gmail_imap import GmailInbox, MailUnavailable
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.infrastructure.public_http import PinnedRequest
from api.tests.core.givenpy import given
from api.tests.core.modules import prepare_gateway_server, prepare_injector, set_env_variable
from api.tests.steps.agent import TEST_ENCRYPTION_KEY, MockK8sModule, MockLiteLLMModule, there_is_an_agent
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.organization import there_is_an_organization

_GIVEN = [
    set_env_variable({"AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY}),
    prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
    prepare_gateway_server(),
    database_repo_is_ready(),
    database_is_clean(),
    there_is_an_organization(),
    there_is_an_agent(status=AgentStatus.RUNNING),
]


def _start(context, agent, mode=None):
    runtime = context.injector.get(IntegrationRepository).begin(agent.id, {})
    if mode is not None:
        context.injector.get(EgressRepository).set_token(
            agent.id, agent.organization_id, hash_token(str(agent.id)), runtime.generation, mode
        )


def _github_token(context, agent):
    return _integration_token(
        context, agent, SecretProvider.GITHUB, GithubContent(token="ghp_real", owner="acme", repos=["r1"], org="acme")
    )


def _integration_token(context, agent, provider, content):
    context.injector.get(PostgresRepositoryDelegate).save(
        AgentSecret(
            agent_id=agent.id,
            provider=provider,
            secret_name=PROVIDER_DISPLAY_NAMES[provider],
            content=encrypt_content(content, TEST_ENCRYPTION_KEY),
        )
    )
    integrations = context.injector.get(IntegrationRepository)
    integrations.set_policy(agent.id, provider, True)
    value = issue_token_value()
    context.injector.get(GatewayTokenRepository).save(
        GatewayToken(
            organization_id=agent.organization_id,
            agent_id=agent.id,
            provider=provider,
            token_hash=hash_token(value),
            binding_id=context.injector.get(AgentRepository).get_secret(agent.id, provider).id,
        )
    )
    return value


def _call_github(context, token, *answers):
    client = MagicMock()
    client.__enter__.return_value = client
    client.request.side_effect = answers or [
        httpx.Response(200, content=b"{}", request=httpx.Request("GET", "https://x"))
    ]
    with patch("api.domains.credential_gateway.forwarding.httpx.Client", return_value=client):
        return context.gateway_client.get(
            "/gateway/v1/p/github/repos/acme/r1/pulls/7?state=private-query",
            headers={"Authorization": f"Bearer {token}"},
        )


def _custom_api_token(context, agent):
    """A Custom API connection issued to the Agent's current start."""
    token = "custom-api-token"
    integrations = context.injector.get(IntegrationRepository)
    connection = CustomApiConnection(
        agent_id=agent.id,
        name="Weather",
        slug="weather",
        base_url="https://weather.example.com/v1",
        isolated=True,
        credentials_encrypted=encrypt_token(json.dumps({"auth": {"type": "none"}}), TEST_ENCRYPTION_KEY),
        token_hash=hash_token(token),
    )
    runtime = integrations.begin(agent.id, {"custom_api:weather": {"binding_id": str(connection.id), "isolated": True}})
    connection.generation = runtime.generation
    context.injector.get(PostgresRepositoryDelegate).save(connection)
    context.injector.get(EgressRepository).set_token(
        agent.id, agent.organization_id, hash_token("proxy"), runtime.generation, NetworkAccessMode.WATCH
    )
    return token


def _call_custom_api(context, token, url):
    connection = MagicMock()
    connection.getresponse.return_value.status = 200
    connection.getresponse.return_value.read.return_value = b"{}"
    with (
        patch.object(custom_api_request, "public_addresses", return_value=["93.184.216.34"]),
        patch.object(custom_api_request, "PinnedHTTPSConnection", return_value=connection),
    ):
        return context.gateway_client.post(
            "/gateway/v1/custom-api/request",
            json={"method": "GET", "url": url},
            headers={"Authorization": f"Bearer {token}"},
        )


def _gmail_token(context):
    content = GmailAppPasswordContent(email="someone@gmail.com", app_password="abcd efgh ijkl mnop")
    token = _integration_token(context, context.agent, SecretProvider.GMAIL_APP_PASSWORD, content)
    _start(context, context.agent, NetworkAccessMode.WATCH)
    return token


def _call_gmail(context, token, method):
    response = context.gateway_client.post(
        "/gateway/v1/served/request",
        json={"method": method, "url": f"{GMAIL_SERVED_BASE_URL}/messages"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == status.HTTP_200_OK
    return response


def _destinations(context):
    return context.injector.get(EgressRepository).destinations(
        context.organization.id, since=datetime.now(UTC) - timedelta(hours=1), limit=10
    )


def test_a_watched_agents_gateway_request_is_recorded_by_host_and_provider():
    with given(_GIVEN) as context:
        token = _github_token(context, context.agent)
        _start(context, context.agent, NetworkAccessMode.WATCH)

        assert _call_github(context, token).status_code == status.HTTP_200_OK

        (row,) = _destinations(context)
        assert (row.agent_id, row.host, row.provider) == (context.agent.id, "api.github.com", "github")
        assert (row.route, row.outcome, row.connections) == (EgressRoute.GATEWAY, EgressOutcome.ALLOWED, 1)


def test_nothing_is_recorded_for_an_agent_that_started_with_the_mode_off():
    with given(_GIVEN) as context:
        token = _github_token(context, context.agent)
        _start(context, context.agent, NetworkAccessMode.WATCH)
        _start(context, context.agent)

        assert _call_github(context, token).status_code == status.HTTP_200_OK

        assert _destinations(context) == []


def test_every_host_a_redirect_leads_to_is_recorded():
    with given(_GIVEN) as context:
        token = _github_token(context, context.agent)
        _start(context, context.agent, NetworkAccessMode.WATCH)
        asked = httpx.Request("GET", "https://x")

        _call_github(
            context,
            token,
            httpx.Response(302, headers={"location": "https://codeload.github.com/acme/r1"}, request=asked),
            httpx.Response(200, content=b"tarball", request=asked),
        )

        assert {row.host for row in _destinations(context)} == {"api.github.com", "codeload.github.com"}


def test_a_bot_is_recorded_under_its_own_name_when_its_parents_pod_is_watched():
    with given(_GIVEN) as context:
        parent = context.agent
        there_is_an_agent(name="Research Bot", parent_agent_id=parent.id, bot_slot=1)(context)
        bot = context.agent
        token = _github_token(context, bot)
        _start(context, bot)
        _start(context, parent, NetworkAccessMode.WATCH)

        assert _call_github(context, token).status_code == status.HTTP_200_OK

        assert [row.agent_name for row in _destinations(context)] == ["Research Bot"]


def test_a_request_goes_ahead_when_it_cannot_be_recorded():
    with given(_GIVEN) as context:
        token = _github_token(context, context.agent)
        _start(context, context.agent, NetworkAccessMode.WATCH)

        with patch.object(EgressRepository, "started_mode", side_effect=OperationalError("", {}, Exception())):
            assert _call_github(context, token).status_code == status.HTTP_200_OK

        assert _destinations(context) == []


def test_a_custom_api_request_is_recorded():
    with given(_GIVEN) as context:
        token = _custom_api_token(context, context.agent)

        response = _call_custom_api(context, token, "https://weather.example.com/v1/today")

        assert response.status_code == status.HTTP_200_OK
        assert [(row.host, row.provider) for row in _destinations(context)] == [("weather.example.com", "custom_api")]


def test_a_custom_api_request_outside_its_scope_is_not_recorded():
    with given(_GIVEN) as context:
        token = _custom_api_token(context, context.agent)

        response = _call_custom_api(context, token, "https://elsewhere.example.com/v1/today")

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert _destinations(context) == []


def test_an_mcp_server_request_is_recorded():
    with given(_GIVEN) as context:
        agent = context.agent
        _start(context, agent, NetworkAccessMode.WATCH)
        generation = context.injector.get(IntegrationRepository).runtime(agent.id).generation
        context.injector.get(McpServerRepository).set_gateway_token(
            agent.id, agent.organization_id, hash_token("mcp-token"), generation
        )
        context.injector.get(PostgresRepositoryDelegate).save(
            OrganizationMcpServer(
                organization_id=agent.organization_id,
                identifier="linear",
                name="Linear",
                url="https://mcp.linear.example.com/mcp",
                scope=McpServerScope.ALL_AGENTS.value,
                credentials_encrypted=encrypt_token(
                    json.dumps({"auth": {"type": "none"}, "headers": []}), TEST_ENCRYPTION_KEY
                ),
            )
        )

        with patch.object(mcp_gateway, "pin_to_public_address", return_value=PinnedRequest(url="http://127.0.0.1:1/")):
            context.gateway_client.post(
                "/gateway/v1/mcp/linear",
                json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
                headers={"Authorization": "Bearer mcp-token"},
            )

        assert [(row.host, row.provider) for row in _destinations(context)] == [("mcp.linear.example.com", "mcp")]


@pytest.mark.parametrize("inbox", [{"return_value": []}, {"side_effect": MailUnavailable()}])
def test_reading_gmail_with_an_app_password_is_recorded_as_the_mail_server(inbox):
    with given(_GIVEN) as context:
        token = _gmail_token(context)

        with patch.object(GmailInbox, "list_messages", **inbox):
            _call_gmail(context, token, "GET")

        assert [(row.host, row.provider) for row in _destinations(context)] == [
            ("imap.gmail.com", "gmail_app_password")
        ]


def test_a_gmail_request_answered_without_contacting_gmail_is_not_recorded():
    with given(_GIVEN) as context:
        token = _gmail_token(context)

        assert _call_gmail(context, token, "POST").json()["status"] == status.HTTP_405_METHOD_NOT_ALLOWED

        assert _destinations(context) == []
