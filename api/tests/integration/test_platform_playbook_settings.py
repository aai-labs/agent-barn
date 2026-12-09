from decimal import Decimal
from unittest.mock import Mock, patch
from uuid import uuid7

import pytest
from fastapi import status
from hamcrest import assert_that, contains_exactly, equal_to, has_entries, has_length, none
from sqlalchemy import delete, update
from sqlmodel import Session, col, select

from api.core.config import Config
from api.domains.events.models import OutboxMessage
from api.domains.llm_providers.lookup import LlmProviderAccessLookup
from api.domains.llm_providers.models import (
    LlmProviderConnection,
    LlmProviderModel,
    OrganizationAccess,
    PriceSource,
    ProviderType,
)
from api.domains.playbooks.platform_models import PlatformPlaybookSettings
from api.infrastructure.crypto import encrypt_token
from api.infrastructure.litellm.client import LiteLLMClient, LiteLLMError, LiteLLMModelPrice
from api.infrastructure.openrouter.client import OpenRouterClient, OpenRouterError
from api.tests.core.givenpy import given, then, when
from api.tests.steps.agent import TEST_ENCRYPTION_KEY
from api.tests.steps.playbooks import playbooks_api_setup
from api.tests.steps.user import there_is_a_user, there_is_an_access_token_for_user

BASE = "/api/v1/platform/settings/playbooks"
CATALOG = [
    {
        "id": "openai/gpt-4.1-mini",
        "name": "GPT-4.1 mini",
        "output_modalities": ["text"],
        "supported_parameters": ["response_format"],
    },
    {
        "id": "anthropic/claude-sonnet",
        "name": "Claude Sonnet",
        "output_modalities": ["text"],
        "supported_parameters": ["tools", "response_format"],
    },
    {"id": "text/no-json", "name": "No JSON", "output_modalities": ["text"], "supported_parameters": ["tools"]},
    {"id": "image/only", "name": "Image model", "output_modalities": ["image"], "supported_parameters": []},
]
TEST_OPENROUTER_KEY = "sk-or-v1-test-key"
ANTHROPIC_MODEL = "claude-haiku-4-5"
ANTHROPIC_CHOICE = f"anthropic/{ANTHROPIC_MODEL}"
OPENROUTER_OPTIONS = [
    {"value": "openrouter/openai/gpt-4.1-mini", "label": "GPT-4.1 mini", "connection": "OpenRouter"},
    {"value": "openrouter/anthropic/claude-sonnet", "label": "Claude Sonnet", "connection": "OpenRouter"},
]
ANTHROPIC_OPTION = {"value": ANTHROPIC_CHOICE, "label": ANTHROPIC_MODEL, "connection": "Anthropic"}


def a_platform_admin_without_membership():
    def step(context):
        organization = context.organization
        del context.organization
        try:
            user_id = uuid7()
            there_is_a_user(id=user_id, email=f"platform-{user_id}@example.com", is_platform_admin=True)(context)
            there_is_an_access_token_for_user(user_id)(context)
        finally:
            context.organization = organization

    return step


def the_model_catalog_is(models):
    def step(context):
        context.injector.get(Config).openrouter_api_key = TEST_OPENROUTER_KEY
        context.catalog = Mock(return_value=models) if isinstance(models, list) else Mock(side_effect=models)
        context.injector.get(OpenRouterClient).list_models = context.catalog

    return step


def _price(key: str, *, json_answers: bool) -> LiteLLMModelPrice:
    return LiteLLMModelPrice(
        key=key,
        mode="chat",
        input_cost_per_token=Decimal("0.000001"),
        output_cost_per_token=Decimal("0.000005"),
        cache_read_input_token_cost=None,
        cache_creation_input_token_cost=None,
        supports_response_schema=json_answers,
    )


def a_connection(
    provider_type: ProviderType,
    name: str,
    access: OrganizationAccess,
    model_id: str,
    *,
    keyed=True,
    platform_features=True,
    json_answers: bool | None = True,
):
    def step(context):
        context.injector.get(LiteLLMClient).get_model_prices.return_value = (
            {} if json_answers is None else {model_id: _price(model_id, json_answers=json_answers)}
        )
        with Session(context.postgres_delegate.engine) as session:
            connection = LlmProviderConnection(
                slug=provider_type.value,
                name=name,
                provider_type=provider_type,
                organization_access=access,
                platform_features=platform_features,
                api_key_encrypted=encrypt_token("sk-test-key-a1b2", TEST_ENCRYPTION_KEY) if keyed else None,
                api_key_last4="a1b2" if keyed else None,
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

    return step


def anthropic_open_to_all():
    return a_connection(ProviderType.ANTHROPIC, "Anthropic", OrganizationAccess.ALL, ANTHROPIC_MODEL)


def _stored(context) -> str | None:
    with Session(context.postgres_delegate.engine) as session:
        row = session.get(PlatformPlaybookSettings, 1)
        return row.model if row else None


def _auth(context):
    return {"Authorization": f"Bearer {context.access_token}"}


def _changed_events(context):
    with Session(context.postgres_delegate.engine) as session:
        return session.exec(
            select(OutboxMessage).where(OutboxMessage.event_name == "platform.playbook_model.changed")
        ).all()


@pytest.mark.parametrize(
    "method,path,payload",
    [("GET", "", None), ("GET", "/models", None), ("PUT", "", {"model": "openrouter/anthropic/claude-sonnet"})],
)
def test_an_organization_owner_cannot_manage_the_platform_playbook_model(method, path, payload):
    with given(playbooks_api_setup(the_model_catalog_is(CATALOG))) as context:
        with when("an Organization Owner calls the Platform setting"):
            response = context.client.request(method, BASE + path, headers=_auth(context), json=payload)

        with then("it is forbidden"):
            assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_the_deployment_default_applies_until_a_model_is_chosen():
    with given(playbooks_api_setup(a_platform_admin_without_membership())) as context:
        with when("a Platform Administrator reads the setting"):
            response = context.client.get(BASE, headers=_auth(context))

        with then("the deployment default is reported with no change time"):
            assert_that(response.json(), has_entries(model="openrouter/openai/gpt-4.1-mini", updated_at=None))


def test_the_catalog_offers_only_text_models_that_answer_in_json():
    with given(playbooks_api_setup(a_platform_admin_without_membership(), the_model_catalog_is(CATALOG))) as context:
        with when("a Platform Administrator lists the models"):
            response = context.client.get(BASE + "/models", headers=_auth(context))

        with then("image-only models and models without JSON answers are left out"):
            assert_that(
                [item["value"] for item in response.json()],
                contains_exactly("openrouter/openai/gpt-4.1-mini", "openrouter/anthropic/claude-sonnet"),
            )


def test_choosing_a_model_persists_it_with_one_audit_event():
    with given(playbooks_api_setup(a_platform_admin_without_membership(), the_model_catalog_is(CATALOG))) as context:
        with when("a Platform Administrator saves the same new model twice"):
            first = context.client.put(
                BASE, headers=_auth(context), json={"model": "openrouter/anthropic/claude-sonnet"}
            )
            context.client.put(BASE, headers=_auth(context), json={"model": "openrouter/anthropic/claude-sonnet"})

        with then("the choice is stored once and audited once"):
            assert_that(first.status_code, equal_to(status.HTTP_200_OK))
            with Session(context.postgres_delegate.engine) as session:
                row = session.get(PlatformPlaybookSettings, 1)
            assert row is not None
            assert_that(row.model, equal_to("openrouter/anthropic/claude-sonnet"))
            events = _changed_events(context)
            assert_that(events, has_length(1))
            assert_that(
                events[0].payload,
                has_entries(previous="openrouter/openai/gpt-4.1-mini", current="openrouter/anthropic/claude-sonnet"),
            )


@pytest.mark.parametrize(
    "model",
    [
        "openrouter/image/only",
        "openrouter/text/no-json",
        "openrouter/unknown/model",
        "litellm/openrouter/openai/gpt-4.1-mini",
    ],
)
def test_unsupported_models_are_refused(model):
    with given(playbooks_api_setup(a_platform_admin_without_membership(), the_model_catalog_is(CATALOG))) as context:
        with when("a Platform Administrator saves an unsupported model"):
            response = context.client.put(BASE, headers=_auth(context), json={"model": model})

        with then("it is refused and nothing changes"):
            assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT))
            assert_that(_changed_events(context), has_length(0))


def test_an_unavailable_catalog_changes_nothing():
    with given(
        playbooks_api_setup(
            a_platform_admin_without_membership(), the_model_catalog_is(OpenRouterError("catalog down"))
        )
    ) as context:
        with when("a Platform Administrator saves while the catalog is unavailable"):
            response = context.client.put(
                BASE, headers=_auth(context), json={"model": "openrouter/anthropic/claude-sonnet"}
            )

        with then("the request fails without changing the setting"):
            assert_that(response.status_code, equal_to(status.HTTP_503_SERVICE_UNAVAILABLE))
            assert_that(_changed_events(context), has_length(0))


def test_the_models_include_stored_models_of_connections_with_platform_features_on_openrouter_first():
    with given(
        playbooks_api_setup(
            a_platform_admin_without_membership(), anthropic_open_to_all(), the_model_catalog_is(CATALOG)
        )
    ) as context:
        with when("a Platform Administrator lists the models"):
            response = context.client.get(BASE + "/models", headers=_auth(context))

        with then("OpenRouter's text models come first, then Anthropic's stored model"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
            assert_that(response.json(), equal_to([*OPENROUTER_OPTIONS, ANTHROPIC_OPTION]))


@pytest.mark.parametrize(
    ("platform_features", "keyed"), [(False, True), (True, False)], ids=["platform_features_off", "no_key"]
)
def test_a_connection_with_platform_features_off_or_without_a_key_is_left_out(platform_features, keyed):
    with given(
        playbooks_api_setup(
            a_platform_admin_without_membership(),
            a_connection(
                ProviderType.ANTHROPIC,
                "Anthropic",
                OrganizationAccess.ALL,
                ANTHROPIC_MODEL,
                keyed=keyed,
                platform_features=platform_features,
            ),
            the_model_catalog_is(CATALOG),
        )
    ) as context:
        with when("a Platform Administrator lists the models and saves the connection's model"):
            listed = context.client.get(BASE + "/models", headers=_auth(context))
            saved = context.client.put(BASE, headers=_auth(context), json={"model": ANTHROPIC_CHOICE})

        with then("the connection's model is neither listed nor saved"):
            assert_that(listed.json(), equal_to(OPENROUTER_OPTIONS))
            assert_that(saved.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT))
            assert_that(_stored(context), none())
            assert_that(_changed_events(context), has_length(0))


@pytest.mark.parametrize("json_answers", [False, None], ids=["no_structured_responses", "not_in_the_map"])
def test_a_stored_model_without_structured_responses_is_neither_listed_nor_saved(json_answers):
    with given(
        playbooks_api_setup(
            a_platform_admin_without_membership(),
            a_connection(
                ProviderType.ANTHROPIC, "Anthropic", OrganizationAccess.ALL, ANTHROPIC_MODEL, json_answers=json_answers
            ),
            the_model_catalog_is(CATALOG),
        )
    ) as context:
        with when("a Platform Administrator lists the models and saves Anthropic's model"):
            listed = context.client.get(BASE + "/models", headers=_auth(context))
            saved = context.client.put(BASE, headers=_auth(context), json={"model": ANTHROPIC_CHOICE})

        with then("the model is neither listed nor saved"):
            assert_that(listed.json(), equal_to(OPENROUTER_OPTIONS))
            assert_that(saved.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT))
            assert_that(_stored(context), none())
            assert_that(_changed_events(context), has_length(0))


def test_an_unreadable_model_map_leaves_stored_models_out_and_refuses_saving_one():
    with given(
        playbooks_api_setup(
            a_platform_admin_without_membership(), anthropic_open_to_all(), the_model_catalog_is(CATALOG)
        )
    ) as context:
        context.injector.get(LiteLLMClient).get_model_prices.side_effect = LiteLLMError("map down")

        with when("a Platform Administrator lists the models and saves Anthropic's model"):
            listed = context.client.get(BASE + "/models", headers=_auth(context))
            saved = context.client.put(BASE, headers=_auth(context), json={"model": ANTHROPIC_CHOICE})

        with then("only OpenRouter's models are listed and the save fails without changing the setting"):
            assert_that(listed.json(), equal_to(OPENROUTER_OPTIONS))
            assert_that(saved.status_code, equal_to(status.HTTP_503_SERVICE_UNAVAILABLE))
            assert_that(_stored(context), none())
            assert_that(_changed_events(context), has_length(0))


@pytest.mark.parametrize("access", [OrganizationAccess.ONLY, OrganizationAccess.NONE])
def test_a_connection_not_open_to_all_with_platform_features_on_is_listed_and_saved(access):
    with given(
        playbooks_api_setup(
            a_platform_admin_without_membership(),
            a_connection(ProviderType.ANTHROPIC, "Anthropic", access, ANTHROPIC_MODEL),
            the_model_catalog_is(CATALOG),
        )
    ) as context:
        with when("a Platform Administrator lists the models and saves the connection's model"):
            listed = context.client.get(BASE + "/models", headers=_auth(context))
            saved = context.client.put(BASE, headers=_auth(context), json={"model": ANTHROPIC_CHOICE})

        with then("the connection's model is listed and saved"):
            assert_that(listed.json(), equal_to([*OPENROUTER_OPTIONS, ANTHROPIC_OPTION]))
            assert_that(saved.status_code, equal_to(status.HTTP_200_OK), saved.text)
            assert_that(_stored(context), equal_to(ANTHROPIC_CHOICE))


def test_platform_features_turned_off_after_the_first_check_are_refused_under_the_lock():
    with given(
        playbooks_api_setup(
            a_platform_admin_without_membership(), anthropic_open_to_all(), the_model_catalog_is(CATALOG)
        )
    ) as context:
        original = LlmProviderAccessLookup.live_models

        def then_turned_off(self):
            found = original(self)
            with Session(context.postgres_delegate.engine) as session:
                session.exec(
                    update(LlmProviderConnection)
                    .where(col(LlmProviderConnection.slug) == ProviderType.ANTHROPIC.value)
                    .values(platform_features=False)
                )
                session.commit()
            return found

        with when("Anthropic's platform features are turned off after the first check"):
            with patch.object(LlmProviderAccessLookup, "live_models", then_turned_off):
                response = context.client.put(BASE, headers=_auth(context), json={"model": ANTHROPIC_CHOICE})

        with then("the save is refused and nothing is stored"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
            assert_that(
                response.json()["detail"],
                equal_to(f"{ANTHROPIC_CHOICE} is no longer offered by Anthropic. Nothing was saved."),
            )
            assert_that(_stored(context), none())
            assert_that(_changed_events(context), has_length(0))


def test_choosing_a_stored_model_persists_it_with_one_audit_event():
    with given(
        playbooks_api_setup(
            a_platform_admin_without_membership(), anthropic_open_to_all(), the_model_catalog_is(CATALOG)
        )
    ) as context:
        with when("a Platform Administrator saves Anthropic's model twice"):
            first = context.client.put(BASE, headers=_auth(context), json={"model": ANTHROPIC_CHOICE})
            context.client.put(BASE, headers=_auth(context), json={"model": ANTHROPIC_CHOICE})

        with then("the choice is stored once and audited once"):
            assert_that(first.status_code, equal_to(status.HTTP_200_OK), first.text)
            assert_that(_stored(context), equal_to(ANTHROPIC_CHOICE))
            events = _changed_events(context)
            assert_that(events, has_length(1))
            assert_that(
                events[0].payload, has_entries(previous="openrouter/openai/gpt-4.1-mini", current=ANTHROPIC_CHOICE)
            )


def test_a_model_removed_after_the_first_check_is_refused_under_the_lock():
    with given(
        playbooks_api_setup(
            a_platform_admin_without_membership(), anthropic_open_to_all(), the_model_catalog_is(CATALOG)
        )
    ) as context:
        original = LlmProviderAccessLookup.live_models

        def then_removed(self):
            found = original(self)
            with Session(context.postgres_delegate.engine) as session:
                session.exec(delete(LlmProviderModel).where(col(LlmProviderModel.model_id) == ANTHROPIC_MODEL))
                session.commit()
            return found

        with when("Anthropic's model is removed after the first check"):
            with patch.object(LlmProviderAccessLookup, "live_models", then_removed):
                response = context.client.put(BASE, headers=_auth(context), json={"model": ANTHROPIC_CHOICE})

        with then("the save is refused and nothing is stored"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
            assert_that(
                response.json()["detail"],
                equal_to(f"{ANTHROPIC_CHOICE} is no longer offered by Anthropic. Nothing was saved."),
            )
            assert_that(_stored(context), none())
            assert_that(_changed_events(context), has_length(0))
