from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import Mock
from uuid import uuid7

import pytest
from fastapi import status
from hamcrest import assert_that, equal_to, has_entries, is_not, none
from sqlmodel import Session

from api.domains.agent_settings.models import PlatformAgentSettings
from api.domains.llm_providers.models import (
    LlmProviderConnection,
    LlmProviderModel,
    OrganizationAccess,
    PriceSource,
    ProviderType,
)
from api.infrastructure.openrouter.client import OpenRouterClient, OpenRouterError
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.tests.core.givenpy import given
from api.tests.core.modules import create_test_client, prepare_api_server, prepare_injector, set_env_variable
from api.tests.steps.agent import TEST_ENCRYPTION_KEY, MockK8sModule, MockLiteLLMModule
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.organization import there_is_an_organization_with_user_and_access_token
from api.tests.steps.user import there_is_a_user, there_is_an_access_token_for_user

BASE = "/api/v1/platform/settings/default-model"
ENVIRONMENT_DEFAULT = "litellm/openrouter/gpt-5-mini"
STORED_DEFAULT = "litellm/openrouter/qwen/qwen3.6-plus"
CATALOGUE = [
    {"id": "z-ai/glm-5.2", "name": "GLM 5.2"},
    {"id": "openai/gpt-4o", "name": "GPT-4o"},
]
ANTHROPIC_MODEL = "claude-sonnet-4-5"
CLOSED_MODEL = "gpt-4.1"
OTHER_OPTIONS = [
    {"value": f"litellm/anthropic/{ANTHROPIC_MODEL}", "label": ANTHROPIC_MODEL, "connection": "Anthropic"},
    {"value": f"litellm/openai/{CLOSED_MODEL}", "label": CLOSED_MODEL, "connection": "OpenAI"},
]
OPENROUTER_OPTIONS = [
    {"value": "litellm/openrouter/openai/gpt-4o", "label": "GPT-4o", "connection": "OpenRouter"},
    {"value": "litellm/openrouter/z-ai/glm-5.2", "label": "GLM 5.2", "connection": "OpenRouter"},
]


def _setup(*steps):
    return [
        set_env_variable(
            {
                "AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY,
                "SKIP_SLACK_TOKEN_VALIDATION": "true",
                "AGENT_DEFAULT_MODEL": ENVIRONMENT_DEFAULT,
            }
        ),
        prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
        prepare_api_server(),
        create_test_client(),
        database_repo_is_ready(),
        database_is_clean(),
        there_is_an_organization_with_user_and_access_token(),
        *steps,
    ]


def admin(context):
    organization = context.organization
    del context.organization
    try:
        user_id = uuid7()
        there_is_a_user(id=user_id, email=f"platform-{user_id}@example.com", is_platform_admin=True)(context)
        there_is_an_access_token_for_user(user_id)(context)
    finally:
        context.organization = organization


def the_catalogue_is(models):
    def step(context):
        catalogue = Mock(return_value=models) if isinstance(models, list) else Mock(side_effect=models)
        context.injector.get(OpenRouterClient).list_models = catalogue

    return step


def _session(context) -> Session:
    return Session(context.injector.get(PostgresRepositoryDelegate).engine)


def _connection(context, provider_type: ProviderType, name: str, access: OrganizationAccess, model_id: str) -> None:
    with _session(context) as session:
        connection = LlmProviderConnection(
            slug=provider_type.value, name=name, provider_type=provider_type, organization_access=access
        )
        session.add(connection)
        session.flush()
        session.add(
            LlmProviderModel(
                connection_id=connection.id,
                model_id=model_id,
                input_cost_per_token=Decimal("0.000003"),
                output_cost_per_token=Decimal("0.000015"),
                cache_read_input_token_cost=Decimal(0),
                cache_creation_input_token_cost=Decimal(0),
                price_source=PriceSource.MANUAL,
            )
        )
        session.commit()


def anthropic_connected(context):
    _connection(context, ProviderType.ANTHROPIC, "Anthropic", OrganizationAccess.ALL, ANTHROPIC_MODEL)
    _connection(context, ProviderType.OPENAI, "OpenAI", OrganizationAccess.NONE, CLOSED_MODEL)


def _auth(context) -> dict:
    return {"Authorization": f"Bearer {context.access_token}"}


@pytest.mark.parametrize("path", ["", "/models"])
def test_an_organization_owner_cannot_read_the_platform_default_model(path):
    with given(_setup(the_catalogue_is(CATALOGUE))) as context:
        response = context.client.get(BASE + path, headers=_auth(context))

        assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_the_environment_default_applies_until_one_is_saved():
    with given(_setup(admin)) as context:
        before = context.client.get(BASE, headers=_auth(context))
        with _session(context) as session:
            session.add(PlatformAgentSettings(model=STORED_DEFAULT, updated_at=datetime.now(UTC)))
            session.commit()
        after = context.client.get(BASE, headers=_auth(context))

        assert_that(before.status_code, equal_to(status.HTTP_200_OK))
        assert_that(before.json(), has_entries(model=ENVIRONMENT_DEFAULT, updated_at=None))
        assert_that(after.json()["model"], equal_to(STORED_DEFAULT))
        assert_that(after.json()["updated_at"], is_not(none()))


def test_the_pool_lists_every_live_connections_models_openrouter_first():
    with given(_setup(admin, anthropic_connected, the_catalogue_is(CATALOGUE))) as context:
        response = context.client.get(f"{BASE}/models", headers=_auth(context))

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        assert_that(response.json(), equal_to([*OPENROUTER_OPTIONS, *OTHER_OPTIONS]))


def test_an_unreadable_catalogue_leaves_only_the_other_connections_models():
    with given(_setup(admin, anthropic_connected, the_catalogue_is(OpenRouterError("down")))) as context:
        response = context.client.get(f"{BASE}/models", headers=_auth(context))

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        assert_that(response.json(), equal_to(OTHER_OPTIONS))
