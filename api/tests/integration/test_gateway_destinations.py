from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

import httpx
from fastapi import status
from sqlalchemy.exc import OperationalError

from api.domains.agents.models import (
    PROVIDER_DISPLAY_NAMES,
    AgentSecret,
    GithubContent,
    SecretProvider,
    encrypt_content,
)
from api.domains.agents.repository import AgentRepository
from api.domains.credential_gateway.models import GatewayToken, hash_token, issue_token_value
from api.domains.credential_gateway.repository import GatewayTokenRepository
from api.domains.egress.models import EgressOutcome, EgressRoute, NetworkAccessMode
from api.domains.egress.repository import EgressRepository
from api.domains.integrations.repository import IntegrationRepository
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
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
    there_is_an_agent(),
]


def _start(context, agent, mode=None):
    runtime = context.injector.get(IntegrationRepository).begin(agent.id, {})
    if mode is not None:
        context.injector.get(EgressRepository).set_token(
            agent.id, agent.organization_id, hash_token(str(agent.id)), runtime.generation, mode
        )


def _github_token(context, agent):
    context.injector.get(PostgresRepositoryDelegate).save(
        AgentSecret(
            agent_id=agent.id,
            provider=SecretProvider.GITHUB,
            secret_name=PROVIDER_DISPLAY_NAMES[SecretProvider.GITHUB],
            content=encrypt_content(
                GithubContent(token="ghp_real", owner="acme", repos=["r1"], org="acme"), TEST_ENCRYPTION_KEY
            ),
        )
    )
    integrations = context.injector.get(IntegrationRepository)
    integrations.set_policy(agent.id, SecretProvider.GITHUB, True)
    value = issue_token_value()
    context.injector.get(GatewayTokenRepository).save(
        GatewayToken(
            organization_id=agent.organization_id,
            agent_id=agent.id,
            provider=SecretProvider.GITHUB,
            token_hash=hash_token(value),
            binding_id=context.injector.get(AgentRepository).get_secret(agent.id, SecretProvider.GITHUB).id,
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
