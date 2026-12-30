import json

import pytest
import yaml
from fastapi import status

from api.domains.agents.models import AgentStatus, AgentType
from api.domains.communications.models import CommunicationConnection
from api.domains.egress.models import AgentEgressToken, NetworkAccessMode
from api.domains.egress.repository import EgressRepository
from api.domains.events import ActorIdentity, ActorIdentityType
from api.domains.integrations.repository import IntegrationRepository
from api.infrastructure.crypto import encrypt_token
from api.infrastructure.kubernetes.client import KubernetesClient
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.tests.core.givenpy import given
from api.tests.core.modules import create_test_client, prepare_api_server, prepare_injector, set_env_variable
from api.tests.steps.agent import (
    TEST_ENCRYPTION_KEY,
    MockK8sModule,
    MockLiteLLMModule,
    there_is_an_agent,
    use_org_for_auth,
)
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.organization import there_is_an_organization_with_user_and_access_token

PROXY = "http://egress-proxy:3128"
PROXY_NAMES = {"HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy", "NO_PROXY", "no_proxy", "NODE_USE_ENV_PROXY"}
RUNTIMES = [AgentType.OPENCLAW, AgentType.HERMES]


def _given(agent_type):
    return [
        set_env_variable(
            {
                "AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY,
                "K8S_NAMESPACE": "test-namespace",
                "LITELLM_BASE_URL": "http://litellm:4000",
                "LITELLM_SECRET_NAME": "litellm",
                "AGENT_DEFAULT_MODEL": "litellm/openrouter/gpt-5-mini",
                "AGENT_LITELLM_BASE_URL": "http://litellm:4000",
                "EGRESS_PROXY_URL": PROXY,
            }
        ),
        prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
        prepare_api_server(),
        create_test_client(),
        database_repo_is_ready(),
        database_is_clean(),
        there_is_an_organization_with_user_and_access_token(email="network-owner@example.com"),
        use_org_for_auth(),
        there_is_an_agent(agent_type=agent_type, status=AgentStatus.STOPPED),
    ]


def _set_mode(context, mode):
    context.injector.get(EgressRepository).set_mode_with_event(
        context.organization.id,
        mode,
        actor=ActorIdentity(type=ActorIdentityType.USER, id=context.user.id),
        actor_display="Owner",
        subject_display="Organization",
    )


def _connect_discord(context, agent):
    context.injector.get(PostgresRepositoryDelegate).save(
        CommunicationConnection(
            organization_id=context.organization.id,
            agent_id=agent.id,
            platform_key="discord",
            display_name="Discord",
            settings={"allow_all_users": True},
            credentials_encrypted=encrypt_token(json.dumps({"bot_token": "discord-token"}), TEST_ENCRYPTION_KEY),
        )
    )


def _add_bot(context):
    parent = context.agent
    there_is_an_agent(name="Research Bot", agent_type=parent.agent_type, parent_agent_id=parent.id, bot_slot=1)(context)
    bot, context.agent = context.agent, parent
    return bot


def _post(context, action):
    response = context.client.post(
        f"/api/v1/organizations/{context.organization.id}/agents/{context.agent.id}/{action}",
        headers={"Authorization": f"Bearer {context.access_token}"},
    )
    assert response.status_code == status.HTTP_200_OK, response.text


def _start(context):
    k8s = context.injector.get(KubernetesClient)
    k8s.create_config_map.reset_mock()
    k8s.create_secret.reset_mock()
    _post(context, "start")
    config_maps = {call.args[1].metadata.name: call.args[1].data for call in k8s.create_config_map.call_args_list}
    secrets = {call.args[1].metadata.name: call.args[1].string_data for call in k8s.create_secret.call_args_list}
    return config_maps, secrets


def _tokens(context):
    return context.injector.get(PostgresRepositoryDelegate).find_all(AgentEgressToken)


def _token_in(secret):
    return secret["HTTPS_PROXY"].removeprefix("http://agent:").removesuffix("@egress-proxy:3128")


@pytest.mark.parametrize("agent_type", RUNTIMES)
def test_an_agent_starts_without_proxy_settings_when_off(agent_type):
    with given(_given(agent_type)) as context:
        _connect_discord(context, context.agent)

        config_maps, secrets = _start(context)

        name = f"agent-{context.agent.id}"
        assert not PROXY_NAMES & set(secrets[name])
        config = "openclaw-config-overlay.json" if agent_type == AgentType.OPENCLAW else "hermes-config.yaml"
        assert "HTTPS_PROXY" not in config_maps[name][config]
        assert _tokens(context) == []


@pytest.mark.parametrize("agent_type", RUNTIMES)
def test_an_agent_starts_with_a_working_token_in_watch_mode(agent_type):
    with given(_given(agent_type)) as context:
        _set_mode(context, NetworkAccessMode.WATCH)

        config_maps, secrets = _start(context)

        name = f"agent-{context.agent.id}"
        token = _token_in(secrets[name])
        assert PROXY_NAMES <= set(secrets[name])
        assert token.startswith("aep_")
        assert token not in json.dumps(config_maps[name])
        (row,) = _tokens(context)
        assert row.agent_id == context.agent.id
        assert row.mode == NetworkAccessMode.WATCH
        assert row.generation == context.injector.get(IntegrationRepository).runtime(context.agent.id).generation
        assert token not in row.token_hash


def test_a_mode_change_applies_at_the_next_start():
    with given(_given(AgentType.OPENCLAW)) as context:
        name = f"agent-{context.agent.id}"
        egress = context.injector.get(EgressRepository)
        _set_mode(context, NetworkAccessMode.WATCH)
        _, first = _start(context)
        first_hash = _tokens(context)[0].token_hash
        _set_mode(context, NetworkAccessMode.OFF)
        assert egress.authorize_token(first_hash) is not None

        _post(context, "stop")
        _, second = _start(context)

        assert "HTTPS_PROXY" in first[name]
        assert not PROXY_NAMES & set(second[name])
        assert egress.authorize_token(first_hash) is None


def test_hermes_hands_the_proxy_settings_to_the_code_it_runs():
    with given(_given(AgentType.HERMES)) as context:
        _set_mode(context, NetworkAccessMode.WATCH)

        config_maps, _ = _start(context)

        config = yaml.safe_load(config_maps[f"agent-{context.agent.id}"]["hermes-config.yaml"])
        assert set(config["terminal"]["env_passthrough"]) == PROXY_NAMES


def test_openclaw_discord_gets_the_proxy_by_reference():
    with given(_given(AgentType.OPENCLAW)) as context:
        _connect_discord(context, context.agent)
        _set_mode(context, NetworkAccessMode.WATCH)

        config_maps, _ = _start(context)

        overlay = json.loads(config_maps[f"agent-{context.agent.id}"]["openclaw-config-overlay.json"])
        assert overlay["channels"]["discord"]["proxy"] == "${HTTPS_PROXY}"


@pytest.mark.parametrize("agent_type", RUNTIMES)
def test_bots_share_their_parents_token(agent_type):
    with given(_given(agent_type)) as context:
        bot = _add_bot(context)
        _connect_discord(context, bot)
        _set_mode(context, NetworkAccessMode.WATCH)

        config_maps, secrets = _start(context)

        parent = f"agent-{context.agent.id}"
        assert PROXY_NAMES <= set(secrets[parent])
        assert not PROXY_NAMES & set(secrets[f"agent-{bot.id}"])
        assert [row.agent_id for row in _tokens(context)] == [context.agent.id]
        if agent_type == AgentType.HERMES:
            assert set(json.loads(config_maps[parent]["bots.json"])["passthrough"]) >= PROXY_NAMES
        else:
            overlay = json.loads(config_maps[parent]["openclaw-config-overlay.json"])
            assert overlay["channels"]["discord"]["proxy"] == "${HTTPS_PROXY}"
            assert str(bot.id) in overlay["channels"]["discord"]["accounts"]
