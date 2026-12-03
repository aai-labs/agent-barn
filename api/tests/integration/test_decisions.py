from decimal import Decimal
from unittest.mock import Mock, patch

import pytest
from fastapi import status
from hamcrest import assert_that, equal_to, has_entries, has_length, none, same_instance
from sqlalchemy import update
from sqlmodel import Session, col, select

from api.core.config import Config
from api.domains.agents.repository import AgentRepository
from api.domains.decisions.models import PlatformDecisionSettings
from api.domains.decisions.service import DecisionService
from api.domains.events.models import OutboxMessage
from api.domains.llm_providers.lookup import LlmProviderAccessLookup
from api.domains.llm_providers.models import LlmProviderConnection, LlmProviderModel, PriceSource, ProviderType
from api.infrastructure.crypto import encrypt_token
from api.infrastructure.litellm.client import LiteLLMClient, LiteLLMError, LiteLLMModelPrice
from api.infrastructure.litellm.decisions import (
    DEFAULT_TIMEOUT_SECONDS,
    DecisionError,
    DecisionFailure,
    DecisionResult,
    LiteLLMDecisionClient,
    YesNoAnswer,
    YesNoQuestion,
)
from api.infrastructure.openrouter.client import OpenRouterClient, OpenRouterError
from api.tests.core.givenpy import given, then, when
from api.tests.steps.agent import FAKE_LITELLM_KEY, TEST_ENCRYPTION_KEY, there_is_an_agent
from api.tests.steps.decisions import (
    a_platform_admin_without_membership,
    decisions_api_setup,
    the_decision_model_answers,
)

BASE = "/api/v1/platform/settings/decisions"
JEV = "openrouter/typesafe/jev-1.14"
LUNA_DECISIONS = "openrouter/openai/gpt-6-luna-decisions"
LUNA = "gpt-6-luna"
LUNA_CHOICE = f"openai/{LUNA}"
NO_DECISIONS_MODEL = "gpt-4o"
TEST_OPENROUTER_KEY = "sk-or-v1-test-key"
DECISION_CATALOG = [
    {"id": "typesafe/jev-1.14", "name": "TypeSafe: Jev 1.14"},
    {"id": "openai/gpt-6-luna-decisions", "name": "GPT-6 Luna Decisions"},
    {"id": "~typesafe/jev-latest", "name": "TypeSafe: Jev Latest"},
]
OPENROUTER_OPTIONS = [
    {"value": JEV, "label": "TypeSafe: Jev 1.14", "connection": "OpenRouter"},
    {"value": LUNA_DECISIONS, "label": "GPT-6 Luna Decisions", "connection": "OpenRouter"},
]
LUNA_OPTION = {"value": LUNA_CHOICE, "label": LUNA, "connection": "OpenAI"}
QUESTIONS = {"q": YesNoQuestion("Is this unusual?")}
ANSWER = DecisionResult(answers={"q": YesNoAnswer(0.9)}, input_tokens=10, output_tokens=1)


def _auth(context):
    return {"Authorization": f"Bearer {context.access_token}"}


def _changed_events(context):
    with Session(context.postgres_delegate.engine) as session:
        return session.exec(
            select(OutboxMessage).where(OutboxMessage.event_name == "platform.decision_model.changed")
        ).all()


def _stored_model(context) -> str | None:
    with Session(context.postgres_delegate.engine) as session:
        row = session.get(PlatformDecisionSettings, 1)
        return row.model if row else None


def _price(key: str, *, decisions: bool) -> LiteLLMModelPrice:
    return LiteLLMModelPrice(
        key=key,
        mode="chat",
        input_cost_per_token=Decimal("0.000001"),
        output_cost_per_token=Decimal("0.000005"),
        cache_read_input_token_cost=None,
        cache_creation_input_token_cost=None,
        supports_decisions=decisions,
    )


def openrouter_lists_decision_models(*, keyed: bool = True):
    def step(context):
        context.injector.get(Config).openrouter_api_key = TEST_OPENROUTER_KEY if keyed else ""
        context.injector.get(OpenRouterClient).list_decision_models = Mock(return_value=DECISION_CATALOG)
        context.injector.get(LiteLLMClient).get_model_prices.return_value = {
            LUNA: _price(LUNA, decisions=True),
            NO_DECISIONS_MODEL: _price(NO_DECISIONS_MODEL, decisions=False),
        }

    return step


def openai_connected(*, platform_features: bool = True, keyed: bool = True):
    def step(context):
        with Session(context.postgres_delegate.engine) as session:
            connection = LlmProviderConnection(
                slug=ProviderType.OPENAI.value,
                name="OpenAI",
                provider_type=ProviderType.OPENAI,
                platform_features=platform_features,
                api_key_encrypted=encrypt_token("sk-test-key-a1b2", TEST_ENCRYPTION_KEY) if keyed else None,
                api_key_last4="a1b2" if keyed else None,
            )
            session.add(connection)
            session.flush()
            for model_id in (LUNA, NO_DECISIONS_MODEL):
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

    return step


def _admin_setup(*steps):
    return decisions_api_setup(a_platform_admin_without_membership(), openrouter_lists_decision_models(), *steps)


def the_decision_model_rejects_then_answers():
    def step(context):
        context.rejection = DecisionError(DecisionFailure.KEY_OR_MODEL_REJECTED)
        context.decide = Mock(side_effect=[context.rejection, ANSWER])
        context.injector.get(LiteLLMDecisionClient).decide = context.decide

    return step


def _decide(context, **options):
    return context.injector.get(DecisionService).decide(context.agent.id, {"ratio": 3.2}, QUESTIONS, **options)


# --- the Platform setting ---------------------------------------------------------------


@pytest.mark.parametrize(
    "method,path,payload",
    [("GET", "", None), ("GET", "/models", None), ("PUT", "", {"model": LUNA_DECISIONS})],
)
def test_an_organization_owner_cannot_manage_the_platform_decision_model(method, path, payload):
    with given(decisions_api_setup()) as context:
        with when("an Organization Owner calls the Platform setting"):
            response = context.client.request(method, BASE + path, headers=_auth(context), json=payload)

        with then("it is forbidden"):
            assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_the_deployment_default_applies_until_a_model_is_chosen():
    with given(_admin_setup()) as context:
        with when("a Platform Administrator reads the setting"):
            response = context.client.get(BASE, headers=_auth(context))

        with then("the default slug is reported with no change time"):
            assert_that(response.json(), has_entries(model=JEV, updated_at=None, available=True))


def test_the_choices_are_openrouters_decision_models_and_stored_models_that_serve_decisions():
    with given(_admin_setup(openai_connected())) as context:
        with when("a Platform Administrator lists the models"):
            response = context.client.get(BASE + "/models", headers=_auth(context))

        with then("OpenRouter's decision models without aliases come first, then OpenAI's stored decision model"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
            assert_that(response.json(), equal_to([*OPENROUTER_OPTIONS, LUNA_OPTION]))


@pytest.mark.parametrize(
    "connection",
    [openai_connected(platform_features=False), openai_connected(keyed=False)],
    ids=["platform_features_off", "no_key"],
)
def test_a_connection_with_platform_features_off_or_without_a_key_is_left_out_and_refused(connection):
    with given(_admin_setup(connection)) as context:
        with when("a Platform Administrator lists the models and saves the stored one"):
            listed = context.client.get(BASE + "/models", headers=_auth(context))
            response = context.client.put(BASE, headers=_auth(context), json={"model": LUNA_CHOICE})

        with then("it is neither listed nor saved"):
            assert_that(listed.json(), equal_to(OPENROUTER_OPTIONS))
            assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT))
            assert_that(_stored_model(context), none())


def test_choosing_a_model_persists_its_slug_with_one_audit_event():
    with given(_admin_setup()) as context:
        with when("a Platform Administrator saves the same new model twice"):
            first = context.client.put(BASE, headers=_auth(context), json={"model": LUNA_DECISIONS})
            context.client.put(BASE, headers=_auth(context), json={"model": LUNA_DECISIONS})

        with then("the slug is stored once and audited once"):
            assert_that(first.status_code, equal_to(status.HTTP_200_OK), first.text)
            assert_that(first.json(), has_entries(model=LUNA_DECISIONS, available=True))
            assert_that(_stored_model(context), equal_to(LUNA_DECISIONS))
            events = _changed_events(context)
            assert_that(events, has_length(1))
            assert_that(events[0].payload, has_entries(previous=JEV, current=LUNA_DECISIONS))


def test_a_stored_model_that_serves_decisions_is_saved():
    with given(_admin_setup(openai_connected())) as context:
        with when("a Platform Administrator saves OpenAI's stored decision model"):
            response = context.client.put(BASE, headers=_auth(context), json={"model": LUNA_CHOICE})

        with then("it is stored"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
            assert_that(_stored_model(context), equal_to(LUNA_CHOICE))


def test_saving_the_default_before_any_choice_records_nothing():
    with given(_admin_setup()) as context:
        with when("a Platform Administrator saves the default model on a fresh Platform"):
            response = context.client.put(BASE, headers=_auth(context), json={"model": JEV})

        with then("the default is reported and nothing is stored or audited"):
            assert_that(response.json(), has_entries(model=JEV, updated_at=None))
            assert_that(_stored_model(context), none())
            assert_that(_changed_events(context), has_length(0))


@pytest.mark.parametrize(
    "model",
    ["openrouter/unknown/model", "openrouter/~typesafe/jev-latest", f"openai/{NO_DECISIONS_MODEL}", "jev", ""],
)
def test_models_that_are_not_listed_are_refused(model):
    with given(_admin_setup(openai_connected())) as context:
        with when("a Platform Administrator saves a model that is not listed"):
            response = context.client.put(BASE, headers=_auth(context), json={"model": model})

        with then("it is refused and nothing changes"):
            assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT))
            assert_that(_stored_model(context), none())
            assert_that(_changed_events(context), has_length(0))


def test_an_unreadable_decision_list_refuses_openrouter_models_and_keeps_stored_ones_listed():
    with given(_admin_setup(openai_connected())) as context:
        context.injector.get(OpenRouterClient).list_decision_models.side_effect = OpenRouterError("down")

        with when("a Platform Administrator lists the models and saves an OpenRouter one"):
            listed = context.client.get(BASE + "/models", headers=_auth(context))
            response = context.client.put(BASE, headers=_auth(context), json={"model": LUNA_DECISIONS})

        with then("the stored model is still listed and the save is unavailable"):
            assert_that(listed.json(), equal_to([LUNA_OPTION]))
            assert_that(response.status_code, equal_to(status.HTTP_503_SERVICE_UNAVAILABLE))
            assert_that(_stored_model(context), none())


def test_an_unreadable_model_map_refuses_stored_models():
    with given(_admin_setup(openai_connected())) as context:
        context.injector.get(LiteLLMClient).get_model_prices.side_effect = LiteLLMError("map down")

        with when("a Platform Administrator saves OpenAI's stored model"):
            response = context.client.put(BASE, headers=_auth(context), json={"model": LUNA_CHOICE})

        with then("the save is unavailable"):
            assert_that(response.status_code, equal_to(status.HTTP_503_SERVICE_UNAVAILABLE))
            assert_that(_stored_model(context), none())


def test_platform_features_turned_off_after_the_first_check_are_refused_under_the_lock():
    with given(_admin_setup(openai_connected())) as context:
        original = LlmProviderAccessLookup.live_models

        def then_turned_off(self):
            found = original(self)
            with Session(context.postgres_delegate.engine) as session:
                session.exec(
                    update(LlmProviderConnection)
                    .where(col(LlmProviderConnection.slug) == ProviderType.OPENAI.value)
                    .values(platform_features=False)
                )
                session.commit()
            return found

        with when("OpenAI's platform features are turned off while the save is checked"):
            with patch.object(LlmProviderAccessLookup, "live_models", then_turned_off):
                response = context.client.put(BASE, headers=_auth(context), json={"model": LUNA_CHOICE})

        with then("it is refused and nothing is saved"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
            assert_that(
                response.json()["detail"],
                equal_to(f"{LUNA_CHOICE} is no longer offered by OpenAI. Nothing was saved."),
            )
            assert_that(_stored_model(context), none())


def test_the_default_is_not_available_without_openrouters_key():
    with given(
        decisions_api_setup(a_platform_admin_without_membership(), openrouter_lists_decision_models(keyed=False))
    ) as context:
        with when("a Platform Administrator reads the setting"):
            response = context.client.get(BASE, headers=_auth(context))

        with then("the default is reported as not available"):
            assert_that(response.json(), has_entries(model=JEV, available=False))


def test_a_saved_stored_model_is_available_without_openrouters_key():
    with given(
        decisions_api_setup(
            a_platform_admin_without_membership(), openrouter_lists_decision_models(keyed=False), openai_connected()
        )
    ) as context:
        with when("a Platform Administrator saves OpenAI's stored model and reads the setting"):
            context.client.put(BASE, headers=_auth(context), json={"model": LUNA_CHOICE})
            response = context.client.get(BASE, headers=_auth(context))

        with then("it is available"):
            assert_that(response.json(), has_entries(model=LUNA_CHOICE, available=True))


def test_an_openrouter_model_its_decision_list_no_longer_offers_is_not_available():
    with given(_admin_setup()) as context:
        context.injector.get(OpenRouterClient).list_decision_models.return_value = DECISION_CATALOG[1:]

        with when("a Platform Administrator reads the setting"):
            response = context.client.get(BASE, headers=_auth(context))

        with then("the default is reported as not available"):
            assert_that(response.json(), has_entries(model=JEV, available=False))


def test_an_openrouter_model_counts_as_available_while_its_decision_list_cannot_be_read():
    with given(_admin_setup()) as context:
        context.injector.get(OpenRouterClient).list_decision_models.side_effect = OpenRouterError("down")

        with when("a Platform Administrator reads the setting"):
            response = context.client.get(BASE, headers=_auth(context))

        with then("the default is reported as available"):
            assert_that(response.json(), has_entries(model=JEV, available=True))


# --- asking a decision ------------------------------------------------------------------


def test_a_decision_uses_the_platform_model_and_bills_the_agent_key():
    with given(decisions_api_setup(there_is_an_agent(), the_decision_model_answers())) as context:
        with when("a feature asks a decision for an Agent"):
            result = _decide(context)

        with then("the Agent's own key and the default slug are used"):
            assert_that(result.answers["q"].probability, equal_to(0.9))
            context.decide.assert_called_once_with(
                FAKE_LITELLM_KEY, JEV, {"ratio": 3.2}, QUESTIONS, timeout_seconds=DEFAULT_TIMEOUT_SECONDS
            )


def test_a_caller_can_bound_how_long_the_model_may_take():
    with given(decisions_api_setup(there_is_an_agent(), the_decision_model_answers())) as context:
        with when("a feature asks with a short timeout"):
            _decide(context, timeout_seconds=5)

        with then("the model call is bounded by it"):
            assert_that(context.decide.call_args.kwargs["timeout_seconds"], equal_to(5))


@pytest.mark.parametrize("model", [LUNA_DECISIONS, LUNA_CHOICE])
def test_the_saved_platform_choice_applies_to_later_decisions(model):
    with given(_admin_setup(openai_connected(), there_is_an_agent(), the_decision_model_answers())) as context:
        with when("a Platform Administrator saves a model and a feature then asks a decision"):
            context.client.put(BASE, headers=_auth(context), json={"model": model})
            _decide(context)

        with then("the saved slug is used"):
            assert_that(context.decide.call_args.args[1], equal_to(model))


@pytest.mark.parametrize("deleted", [True, False])
def test_an_agent_without_a_usable_key_cannot_be_billed(deleted):
    with given(decisions_api_setup(there_is_an_agent(deleted=deleted), the_decision_model_answers())) as context:
        if not deleted:
            context.agent.litellm_key_encrypted = ""
            context.injector.get(AgentRepository).save(context.agent)

        with when("a feature asks a decision for it"):
            with pytest.raises(DecisionError) as raised:
                _decide(context)

        with then("it is rejected without a call"):
            assert_that(raised.value.failure, equal_to(DecisionFailure.KEY_OR_MODEL_REJECTED))
            context.decide.assert_not_called()


def test_an_agent_whose_key_cannot_be_decrypted_cannot_be_billed():
    with given(decisions_api_setup(there_is_an_agent(), the_decision_model_answers())) as context:
        context.agent.litellm_key_encrypted = "not-a-fernet-token"
        context.injector.get(AgentRepository).save(context.agent)

        with when("a feature asks a decision for it"):
            with pytest.raises(DecisionError) as raised:
                _decide(context)

        with then("it is rejected without a call"):
            assert_that(raised.value.failure, equal_to(DecisionFailure.KEY_OR_MODEL_REJECTED))
            context.decide.assert_not_called()


def test_a_rejected_decision_is_asked_again_once_after_the_keys_models_are_set():
    with given(decisions_api_setup(there_is_an_agent(), the_decision_model_rejects_then_answers())) as context:
        litellm = context.injector.get(LiteLLMClient)
        litellm.set_key_models.return_value = True

        with when("LiteLLM rejects the model and the key's list was out of date"):
            result = _decide(context)

        with then("the key's list is set and the second ask answers"):
            assert_that(litellm.set_key_models.call_args.args[0], equal_to(FAKE_LITELLM_KEY))
            assert_that(context.decide.call_count, equal_to(2))
            assert_that(result, equal_to(ANSWER))


@pytest.mark.parametrize(
    "sync",
    [{"return_value": False}, {"side_effect": LiteLLMError("Failed to set the Agent key's models")}],
    ids=["already-current", "sync-failed"],
)
def test_a_rejected_decision_is_not_asked_again_unless_the_keys_models_changed(sync):
    with given(decisions_api_setup(there_is_an_agent(), the_decision_model_rejects_then_answers())) as context:
        context.injector.get(LiteLLMClient).set_key_models.configure_mock(**sync)

        with when("LiteLLM rejects the model"):
            with pytest.raises(DecisionError) as raised:
                _decide(context)

        with then("the original rejection is raised after one ask"):
            assert_that(raised.value, same_instance(context.rejection))
            assert_that(context.decide.call_count, equal_to(1))


def test_without_a_proxy_decisions_are_unavailable():
    with given(
        decisions_api_setup(there_is_an_agent(), the_decision_model_answers(), env={"LITELLM_BASE_URL": ""})
    ) as context:
        with when("a feature asks a decision"):
            with pytest.raises(DecisionError) as raised:
                _decide(context)

        with then("it is unavailable without a call"):
            assert_that(raised.value.failure, equal_to(DecisionFailure.UNAVAILABLE))
            context.decide.assert_not_called()
