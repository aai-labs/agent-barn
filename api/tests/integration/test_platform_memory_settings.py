from decimal import Decimal
from unittest.mock import Mock, patch
from uuid import uuid7

import pytest
from hamcrest import assert_that, equal_to, has_entries, has_length, none
from sqlalchemy import delete, update
from sqlmodel import Session, col, select
from starlette.testclient import TestClient

from api.core.config import Config
from api.domains.agent_memory.platform_models import PlatformMemorySettings
from api.domains.events.models import OutboxMessage
from api.domains.llm_providers.lookup import LlmProviderAccessLookup
from api.domains.llm_providers.models import (
    LlmProviderConnection,
    LlmProviderModel,
    OrganizationAccess,
    PriceSource,
    ProviderType,
)
from api.infrastructure.crypto import encrypt_token
from api.infrastructure.litellm.client import LiteLLMClient, LiteLLMError, LiteLLMModelPrice
from api.infrastructure.openrouter.client import OpenRouterClient
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.memory_runtime_app import create_memory_runtime_app
from api.tests.core.givenpy import given
from api.tests.steps.agent import TEST_ENCRYPTION_KEY
from api.tests.steps.agent_memory import agent_memory_api_setup
from api.tests.steps.user import there_is_a_user, there_is_an_access_token_for_user

BASE = "/api/v1/platform/settings/agent-memory"
CATALOG = [
    {
        "id": "openai/gpt-4.1-mini",
        "name": "GPT-4.1 mini",
        "output_modalities": ["text"],
        "supported_parameters": ["tools", "response_format"],
    },
    {
        "id": "openai/alternate",
        "name": "Alternate",
        "output_modalities": ["text"],
        "supported_parameters": ["tools", "structured_outputs"],
    },
    {
        "id": "text/no-tools",
        "name": "No tools",
        "output_modalities": ["text"],
        "supported_parameters": ["response_format"],
    },
    {
        "id": "text/no-structure",
        "name": "No structured responses",
        "output_modalities": ["text"],
        "supported_parameters": ["tools"],
    },
    {"id": "image/only", "name": "Image model", "output_modalities": ["image"], "supported_parameters": []},
]
TEST_OPENROUTER_KEY = "sk-or-v1-test-key"
ACTIVE_KEY_HASH = "a" * 64
MEMORY_MODEL = "claude-haiku-4-5"
NO_TOOLS_MODEL = "claude-no-tools"
NO_SCHEMA_MODEL = "claude-no-schema"
MEMORY_CHOICE = f"anthropic/{MEMORY_MODEL}"
OPENROUTER_OPTIONS = [
    {"value": "openrouter/openai/gpt-4.1-mini", "label": "GPT-4.1 mini", "connection": "OpenRouter"},
    {"value": "openrouter/openai/alternate", "label": "Alternate", "connection": "OpenRouter"},
]
MEMORY_OPTION = {"value": MEMORY_CHOICE, "label": MEMORY_MODEL, "connection": "Anthropic"}


def setup(context):
    config = context.injector.get(Config)
    config.memory_litellm_key_hashes = "a" * 64
    config.memory_litellm_active_key_hash = ""
    config.openrouter_api_key = TEST_OPENROUTER_KEY
    config.memory_runtime_service_key = "settings-service-test-key"
    config.hindsight_api_key = "backend-service-test-key"
    delegate = context.injector.get(PostgresRepositoryDelegate)
    with delegate.engine.begin() as connection:
        connection.exec_driver_sql("TRUNCATE platform_memory_settings")


def admin(context):
    organization = context.organization
    del context.organization
    try:
        user_id = uuid7()
        there_is_a_user(id=user_id, email=f"platform-{user_id}@example.com", is_platform_admin=True)(context)
        there_is_an_access_token_for_user(user_id)(context)
    finally:
        context.organization = organization


def auth(context):
    return {"Authorization": f"Bearer {context.access_token}"}


def _price(key: str, *, tools: bool, schema: bool) -> LiteLLMModelPrice:
    return LiteLLMModelPrice(
        key=key,
        mode="chat",
        input_cost_per_token=Decimal("0.000001"),
        output_cost_per_token=Decimal("0.000005"),
        cache_read_input_token_cost=None,
        cache_creation_input_token_cost=None,
        supports_function_calling=tools,
        supports_response_schema=schema,
    )


def anthropic_connected(
    access: OrganizationAccess = OrganizationAccess.ALL, *, platform_features: bool = True, keyed: bool = True
):
    def step(context):
        with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
            connection = LlmProviderConnection(
                slug=ProviderType.ANTHROPIC.value,
                name="Anthropic",
                provider_type=ProviderType.ANTHROPIC,
                organization_access=access,
                platform_features=platform_features,
                api_key_encrypted=encrypt_token("sk-test-key-a1b2", TEST_ENCRYPTION_KEY) if keyed else None,
                api_key_last4="a1b2" if keyed else None,
            )
            session.add(connection)
            session.flush()
            for model_id in (MEMORY_MODEL, NO_TOOLS_MODEL, NO_SCHEMA_MODEL):
                session.add(
                    LlmProviderModel(
                        connection_id=connection.id,
                        model_id=model_id,
                        input_cost_per_token=Decimal("0.000001"),
                        output_cost_per_token=Decimal("0.000005"),
                        cache_read_input_token_cost=Decimal(0),
                        cache_creation_input_token_cost=Decimal(0),
                        price_source=PriceSource.MANUAL,
                    )
                )
            session.commit()
        context.injector.get(OpenRouterClient).list_models = Mock(return_value=CATALOG)
        context.injector.get(LiteLLMClient).get_model_prices.return_value = {
            MEMORY_MODEL: _price(MEMORY_MODEL, tools=True, schema=True),
            NO_TOOLS_MODEL: _price(NO_TOOLS_MODEL, tools=False, schema=True),
            NO_SCHEMA_MODEL: _price(NO_SCHEMA_MODEL, tools=True, schema=False),
        }

    return step


def _stored_model(context) -> str | None:
    with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
        row = session.get(PlatformMemorySettings, 1)
        return row.model if row else None


@pytest.mark.parametrize(
    "method,path,payload",
    [("GET", "", None), ("GET", "/models", None), ("PUT", "", {"model": "openrouter/openai/alternate"})],
)
def test_organization_owner_cannot_manage_platform_memory(method, path, payload):
    with given(agent_memory_api_setup(setup)) as context:
        response = context.client.request(method, BASE + path, headers=auth(context), json=payload)
        assert_that(response.status_code, equal_to(403))


def test_platform_admin_without_membership_can_select_and_persist_global_memory_model(monkeypatch):
    with given(agent_memory_api_setup(setup, admin)) as context:
        monkeypatch.setattr(context.injector.get(OpenRouterClient), "list_models", Mock(return_value=CATALOG))
        read = context.client.get(BASE, headers=auth(context))
        assert_that(read.json(), has_entries(model="openrouter/openai/gpt-4.1-mini"))
        models = context.client.get(BASE + "/models", headers=auth(context)).json()
        assert_that(models, has_length(2))
        response = context.client.put(BASE, headers=auth(context), json={"model": "openrouter/openai/alternate"})
        assert_that(response.status_code, equal_to(200), response.text)
        assert_that(response.json(), has_entries(model="openrouter/openai/alternate"))
        assert_that(
            context.client.get(BASE, headers=auth(context)).json(), has_entries(model="openrouter/openai/alternate")
        )
        with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
            row = session.get(PlatformMemorySettings, 1)
            assert row is not None
            assert_that(row.model, equal_to("openrouter/openai/alternate"))
            events = session.exec(
                select(OutboxMessage).where(OutboxMessage.event_name == "platform.memory_model.changed")
            ).all()
            assert_that(events, has_length(1))
        context.client.put(BASE, headers=auth(context), json={"model": "openrouter/openai/alternate"})
        with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
            assert_that(
                session.exec(
                    select(OutboxMessage).where(OutboxMessage.event_name == "platform.memory_model.changed")
                ).all(),
                has_length(1),
            )


@pytest.mark.parametrize(
    "model",
    [
        "openrouter/text/no-tools",
        "openrouter/text/no-structure",
        "openrouter/image/only",
        "openrouter/unknown/model",
        "litellm/openrouter/openai/alternate",
    ],
)
def test_unsupported_model_cannot_change_the_platform_choice(model, monkeypatch):
    with given(agent_memory_api_setup(setup, admin)) as context:
        monkeypatch.setattr(context.injector.get(OpenRouterClient), "list_models", Mock(return_value=CATALOG))
        response = context.client.put(BASE, headers=auth(context), json={"model": model})
        assert_that(response.status_code, equal_to(422))
        assert_that(
            context.client.get(BASE, headers=auth(context)).json(), has_entries(model="openrouter/openai/gpt-4.1-mini")
        )


def test_failed_model_key_update_does_not_persist_a_new_setting(monkeypatch):
    with given(agent_memory_api_setup(setup, admin)) as context:
        monkeypatch.setattr(context.injector.get(OpenRouterClient), "list_models", Mock(return_value=CATALOG))
        context.injector.get(LiteLLMClient).allow_memory_models.side_effect = LiteLLMError("key unavailable")
        response = context.client.put(BASE, headers=auth(context), json={"model": "openrouter/openai/alternate"})
        assert_that(response.status_code, equal_to(503))
        assert_that(
            context.client.get(BASE, headers=auth(context)).json(), has_entries(model="openrouter/openai/gpt-4.1-mini")
        )


@pytest.mark.parametrize(
    "token", [None, "agent-test-key", "é", "backend-service-test-key", "settings-service-test-key"]
)
def test_runtime_model_endpoint_only_accepts_its_dedicated_settings_credential(token):
    with given(agent_memory_api_setup(setup)) as context:
        response = TestClient(create_memory_runtime_app(context.injector)).get(
            "/memory/runtime/v1/model",
            headers={b"Authorization": f"Bearer {token}".encode()} if token else {},
        )
        assert_that(response.status_code, equal_to(200 if token == "settings-service-test-key" else 401))


@pytest.mark.parametrize("hashes,active", [("", ""), ("a" * 64 + "," + "b" * 64, ""), ("a" * 64, "b" * 64)])
def test_unknown_or_ambiguous_active_key_cannot_change_settings(hashes, active, monkeypatch):
    with given(agent_memory_api_setup(setup, admin)) as context:
        monkeypatch.setattr(context.injector.get(OpenRouterClient), "list_models", Mock(return_value=CATALOG))
        config = context.injector.get(Config)
        config.memory_litellm_key_hashes = hashes
        config.memory_litellm_active_key_hash = active
        key_update = context.injector.get(LiteLLMClient).allow_memory_models
        response = context.client.put(BASE, headers=auth(context), json={"model": "openrouter/openai/alternate"})
        assert_that(response.status_code, equal_to(503))
        assert_that(
            context.client.get(BASE, headers=auth(context)).json(), has_entries(model="openrouter/openai/gpt-4.1-mini")
        )
        key_update.assert_not_called()


def test_configured_default_is_returned_before_a_choice_is_saved():
    with given(agent_memory_api_setup(setup, admin)) as context:
        context.injector.get(Config).memory_default_model = "openrouter/custom/default"
        assert_that(
            context.client.get(BASE, headers=auth(context)).json(), has_entries(model="openrouter/custom/default")
        )
        response = TestClient(create_memory_runtime_app(context.injector)).get(
            "/memory/runtime/v1/model", headers={"Authorization": "Bearer settings-service-test-key"}
        )
        assert_that(response.json(), has_entries(model="openrouter/custom/default"))


def test_the_models_include_stored_models_that_support_tools_and_structured_responses():
    with given(agent_memory_api_setup(setup, admin, anthropic_connected())) as context:
        response = context.client.get(BASE + "/models", headers=auth(context))

        assert_that(response.status_code, equal_to(200), response.text)
        assert_that(response.json(), equal_to([*OPENROUTER_OPTIONS, MEMORY_OPTION]))


def test_a_stored_model_is_saved_and_allowed_on_the_memory_key():
    with given(agent_memory_api_setup(setup, admin, anthropic_connected())) as context:
        response = context.client.put(BASE, headers=auth(context), json={"model": MEMORY_CHOICE})

        assert_that(response.status_code, equal_to(200), response.text)
        assert_that(_stored_model(context), equal_to(MEMORY_CHOICE))
        context.injector.get(LiteLLMClient).allow_memory_models.assert_called_once_with(
            ACTIVE_KEY_HASH, ["openrouter/openai/gpt-4.1-mini", "openrouter/openai/gpt-4.1-mini", MEMORY_CHOICE]
        )


def test_an_unreadable_model_map_refuses_stored_models_and_keeps_openrouter_listed():
    with given(agent_memory_api_setup(setup, admin, anthropic_connected())) as context:
        context.injector.get(LiteLLMClient).get_model_prices.side_effect = LiteLLMError("map down")

        listed = context.client.get(BASE + "/models", headers=auth(context))
        saved = context.client.put(BASE, headers=auth(context), json={"model": MEMORY_CHOICE})

        assert_that(listed.json(), equal_to(OPENROUTER_OPTIONS))
        assert_that(saved.status_code, equal_to(503))
        assert_that(saved.json()["detail"], equal_to("The model catalog is unavailable."))
        assert_that(_stored_model(context), none())


@pytest.mark.parametrize(
    "connection",
    [anthropic_connected(platform_features=False), anthropic_connected(keyed=False)],
    ids=["platform_features_off", "no_key"],
)
def test_a_connection_with_platform_features_off_or_without_a_key_is_left_out_and_refused(connection):
    with given(agent_memory_api_setup(setup, admin, connection)) as context:
        listed = context.client.get(BASE + "/models", headers=auth(context))
        response = context.client.put(BASE, headers=auth(context), json={"model": MEMORY_CHOICE})

        assert_that(listed.json(), equal_to(OPENROUTER_OPTIONS))
        assert_that(response.status_code, equal_to(422))
        assert_that(_stored_model(context), none())
        context.injector.get(LiteLLMClient).allow_memory_models.assert_not_called()


def test_a_connection_open_only_to_listed_organizations_with_platform_features_on_is_listed_and_saved():
    with given(agent_memory_api_setup(setup, admin, anthropic_connected(OrganizationAccess.ONLY))) as context:
        listed = context.client.get(BASE + "/models", headers=auth(context))
        response = context.client.put(BASE, headers=auth(context), json={"model": MEMORY_CHOICE})

        assert_that(listed.json(), equal_to([*OPENROUTER_OPTIONS, MEMORY_OPTION]))
        assert_that(response.status_code, equal_to(200), response.text)
        assert_that(_stored_model(context), equal_to(MEMORY_CHOICE))


def test_platform_features_turned_off_after_the_first_check_are_refused_under_the_lock():
    with given(agent_memory_api_setup(setup, admin, anthropic_connected())) as context:
        original = LlmProviderAccessLookup.live_models

        def then_turned_off(self):
            found = original(self)
            with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
                session.exec(
                    update(LlmProviderConnection)
                    .where(col(LlmProviderConnection.slug) == ProviderType.ANTHROPIC.value)
                    .values(platform_features=False)
                )
                session.commit()
            return found

        with patch.object(LlmProviderAccessLookup, "live_models", then_turned_off):
            response = context.client.put(BASE, headers=auth(context), json={"model": MEMORY_CHOICE})

        assert_that(response.status_code, equal_to(409))
        assert_that(
            response.json()["detail"],
            equal_to(f"{MEMORY_CHOICE} is no longer offered by Anthropic. Nothing was saved."),
        )
        assert_that(_stored_model(context), none())
        context.injector.get(LiteLLMClient).allow_memory_models.assert_not_called()


def test_a_model_removed_after_the_first_check_is_refused_under_the_lock():
    with given(agent_memory_api_setup(setup, admin, anthropic_connected())) as context:
        original = LlmProviderAccessLookup.live_models

        def then_removed(self):
            found = original(self)
            with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
                session.exec(delete(LlmProviderModel).where(col(LlmProviderModel.model_id) == MEMORY_MODEL))
                session.commit()
            return found

        with patch.object(LlmProviderAccessLookup, "live_models", then_removed):
            response = context.client.put(BASE, headers=auth(context), json={"model": MEMORY_CHOICE})

        assert_that(response.status_code, equal_to(409))
        assert_that(
            response.json()["detail"],
            equal_to(f"{MEMORY_CHOICE} is no longer offered by Anthropic. Nothing was saved."),
        )
        assert_that(_stored_model(context), none())
        context.injector.get(LiteLLMClient).allow_memory_models.assert_not_called()
