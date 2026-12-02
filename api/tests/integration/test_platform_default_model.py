from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import Mock, patch
from uuid import UUID, uuid7

import pytest
from fastapi import status
from hamcrest import assert_that, empty, equal_to, has_entries, has_length, is_not, none
from sqlalchemy import delete, text
from sqlalchemy.exc import OperationalError
from sqlmodel import Session, col, select

from api.domains.agent_settings.models import OrganizationAgentSettings, PlatformAgentSettings
from api.domains.agents.models import Agent
from api.domains.events.models import OutboxMessage
from api.domains.llm_providers.lookup import LlmProviderAccessLookup
from api.domains.llm_providers.models import (
    LlmProviderConnection,
    LlmProviderConnectionOrganization,
    LlmProviderModel,
    OrganizationAccess,
    PriceSource,
    ProviderType,
)
from api.infrastructure.crypto import encrypt_token
from api.infrastructure.openrouter.client import OpenRouterClient, OpenRouterError
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.tests.core.givenpy import given
from api.tests.core.modules import create_test_client, prepare_api_server, prepare_injector, set_env_variable
from api.tests.steps.agent import TEST_ENCRYPTION_KEY, MockK8sModule, MockLiteLLMModule, there_is_an_agent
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
ANTHROPIC_DEFAULT = f"litellm/anthropic/{ANTHROPIC_MODEL}"
EVENT = "platform.default_model.changed"
LOCK_TIMEOUT = "SET LOCAL lock_timeout = '200ms'"
PLATFORM_LOCK_SHARED = "SELECT pg_advisory_xact_lock_shared(hashtextextended('platform_default_model', 0))"
NOT_LISTED = "Choose one of the listed models."
OPENROUTER_OPTIONS = [
    {"value": "litellm/openrouter/openai/gpt-4o", "label": "GPT-4o", "connection": "OpenRouter"},
    {"value": "litellm/openrouter/z-ai/glm-5.2", "label": "GLM 5.2", "connection": "OpenRouter"},
]


def _setup(*steps, openrouter_key: str = "sk-or-v1-environment-key"):
    return [
        set_env_variable(
            {
                "AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY,
                "SKIP_SLACK_TOKEN_VALIDATION": "true",
                "AGENT_DEFAULT_MODEL": ENVIRONMENT_DEFAULT,
                "OPENROUTER_API_KEY": openrouter_key,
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


def _connection(
    context,
    provider_type: ProviderType,
    name: str,
    access: OrganizationAccess,
    model_id: str,
    *,
    keyed: bool = True,
    listed: tuple[UUID, ...] = (),
) -> None:
    with _session(context) as session:
        connection = LlmProviderConnection(
            slug=provider_type.value,
            name=name,
            provider_type=provider_type,
            organization_access=access,
            api_key_encrypted=encrypt_token("sk-test-key-a1b2", TEST_ENCRYPTION_KEY) if keyed else None,
            api_key_last4="a1b2" if keyed else None,
        )
        session.add(connection)
        session.flush()
        for organization_id in listed:
            session.add(LlmProviderConnectionOrganization(connection_id=connection.id, organization_id=organization_id))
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


def _put(context, model: str):
    return context.client.put(BASE, json={"model": model}, headers=_auth(context))


def _stored(context) -> str | None:
    with _session(context) as session:
        row = session.get(PlatformAgentSettings, 1)
        return row.model if row else None


def _events(context) -> list[OutboxMessage]:
    with _session(context) as session:
        return list(session.exec(select(OutboxMessage).where(OutboxMessage.event_name == EVENT)).all())


def _organization_inheriting(context, *, own_default: bool, inheriting_agent: bool) -> UUID:
    organization_id = context.organization.id
    if own_default:
        with _session(context) as session:
            session.add(OrganizationAgentSettings(organization_id=organization_id, default_model=ENVIRONMENT_DEFAULT))
            session.commit()
    if inheriting_agent:
        there_is_an_agent(name="Inheriting Agent", organization_id=organization_id)(context)
    return organization_id


@pytest.mark.parametrize(
    ("method", "path", "payload"),
    [("GET", "", None), ("GET", "/models", None), ("PUT", "", {"model": ANTHROPIC_DEFAULT})],
)
def test_an_organization_owner_cannot_manage_the_platform_default_model(method, path, payload):
    with given(_setup(the_catalogue_is(CATALOGUE))) as context:
        response = context.client.request(method, BASE + path, headers=_auth(context), json=payload)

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


def test_providers_without_a_key_are_left_out_of_the_pool():
    with given(_setup(admin, the_catalogue_is(CATALOGUE), openrouter_key="")) as context:
        _connection(context, ProviderType.ANTHROPIC, "Anthropic", OrganizationAccess.ALL, ANTHROPIC_MODEL)
        _connection(context, ProviderType.OPENAI, "OpenAI", OrganizationAccess.ALL, CLOSED_MODEL, keyed=False)

        listed = context.client.get(f"{BASE}/models", headers=_auth(context))
        refused = [_put(context, "litellm/openrouter/z-ai/glm-5.2"), _put(context, f"litellm/openai/{CLOSED_MODEL}")]

        assert_that(listed.json(), equal_to(OTHER_OPTIONS[:1]))
        assert_that([response.status_code for response in refused], equal_to([422, 422]))
        assert_that([response.json()["detail"] for response in refused], equal_to([NOT_LISTED, NOT_LISTED]))
        assert_that(_stored(context), none())


def test_a_save_stores_the_model_and_records_it_once():
    with given(_setup(admin, anthropic_connected, the_catalogue_is(CATALOGUE))) as context:
        first = _put(context, ANTHROPIC_DEFAULT)
        again = _put(context, ANTHROPIC_DEFAULT)

        assert_that(first.status_code, equal_to(status.HTTP_200_OK), first.text)
        assert_that(first.json()["model"], equal_to(ANTHROPIC_DEFAULT))
        assert_that(first.json()["updated_at"], is_not(none()))
        assert_that(again.json(), equal_to(first.json()))
        assert_that(_stored(context), equal_to(ANTHROPIC_DEFAULT))
        events = _events(context)
        assert_that(events, has_length(1))
        assert_that(
            events[0].payload,
            has_entries(previous=ENVIRONMENT_DEFAULT, current=ANTHROPIC_DEFAULT, subject_display="Default model"),
        )


@pytest.mark.parametrize(
    "model", ["litellm/openrouter/not/in-the-catalogue", "litellm/anthropic/claude-not-stored", "litellm/nobody/x"]
)
def test_a_model_outside_the_pool_is_refused(model):
    with given(_setup(admin, anthropic_connected, the_catalogue_is(CATALOGUE))) as context:
        response = _put(context, model)

        assert_that(response.status_code, equal_to(422))
        assert_that(response.json()["detail"], equal_to(NOT_LISTED))
        assert_that(_stored(context), none())
        assert_that(_events(context), empty())


def test_an_openrouter_model_is_refused_while_the_catalogue_cannot_be_read():
    with given(_setup(admin, anthropic_connected, the_catalogue_is(OpenRouterError("down")))) as context:
        response = _put(context, "litellm/openrouter/z-ai/glm-5.2")

        assert_that(response.status_code, equal_to(503))
        assert_that(_stored(context), none())


def test_a_model_removed_after_the_first_check_is_refused_under_the_lock():
    with given(_setup(admin, anthropic_connected, the_catalogue_is(CATALOGUE))) as context:
        original = LlmProviderAccessLookup.live_models

        def then_removed(self):
            found = original(self)
            with _session(context) as session:
                session.exec(delete(LlmProviderModel).where(col(LlmProviderModel.model_id) == ANTHROPIC_MODEL))
                session.commit()
            return found

        with patch.object(LlmProviderAccessLookup, "live_models", then_removed):
            response = _put(context, ANTHROPIC_DEFAULT)

        assert_that(response.status_code, equal_to(409))
        assert_that(
            response.json()["detail"],
            equal_to(f"{ANTHROPIC_DEFAULT} is no longer one of Anthropic's models. Nothing was saved."),
        )
        assert_that(_stored(context), none())


def test_a_save_that_strands_an_organizations_inheriting_agents_is_refused():
    with given(_setup(admin, the_catalogue_is(CATALOGUE))) as context:
        organization_id = _organization_inheriting(context, own_default=False, inheriting_agent=True)
        _connection(
            context,
            ProviderType.ANTHROPIC,
            "Anthropic",
            OrganizationAccess.ALL_EXCEPT,
            ANTHROPIC_MODEL,
            listed=(organization_id,),
        )

        response = _put(context, ANTHROPIC_DEFAULT)

        assert_that(response.status_code, equal_to(409))
        assert_that(
            response.json()["detail"],
            equal_to(
                f"Anthropic isn't open to {context.organization.name}, whose Agents follow the platform default."
                " Nothing was saved."
            ),
        )
        assert_that(_stored(context), none())
        assert_that(_events(context), empty())


@pytest.mark.parametrize(
    ("own_default", "inheriting_agent"), [(True, True), (False, False)], ids=["own_default", "no_inheriting_agent"]
)
def test_an_organization_that_does_not_follow_the_default_does_not_block_it(own_default, inheriting_agent):
    with given(_setup(admin, the_catalogue_is(CATALOGUE))) as context:
        organization_id = _organization_inheriting(context, own_default=own_default, inheriting_agent=inheriting_agent)
        _connection(
            context,
            ProviderType.ANTHROPIC,
            "Anthropic",
            OrganizationAccess.ALL_EXCEPT,
            ANTHROPIC_MODEL,
            listed=(organization_id,),
        )

        response = _put(context, ANTHROPIC_DEFAULT)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        assert_that(_stored(context), equal_to(ANTHROPIC_DEFAULT))


def test_a_deleted_inheriting_agent_does_not_block_it():
    with given(_setup(admin, the_catalogue_is(CATALOGUE))) as context:
        organization_id = _organization_inheriting(context, own_default=False, inheriting_agent=True)
        with _session(context) as session:
            agent = session.get_one(Agent, context.agent.id)
            agent.deleted_at = datetime.now(UTC)
            session.add(agent)
            session.commit()
        _connection(
            context,
            ProviderType.ANTHROPIC,
            "Anthropic",
            OrganizationAccess.ALL_EXCEPT,
            ANTHROPIC_MODEL,
            listed=(organization_id,),
        )

        response = _put(context, ANTHROPIC_DEFAULT)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        assert_that(_stored(context), equal_to(ANTHROPIC_DEFAULT))


def test_saving_a_model_off_openrouter_does_not_read_the_catalogue():
    with given(_setup(admin, anthropic_connected, the_catalogue_is(CATALOGUE))) as context:
        response = _put(context, ANTHROPIC_DEFAULT)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        context.injector.get(OpenRouterClient).list_models.assert_not_called()


def test_the_save_holds_the_platform_default_lock():
    with given(_setup(admin, anthropic_connected, the_catalogue_is(CATALOGUE))) as context:
        original = LlmProviderAccessLookup.require_platform_default
        blocked: list[bool] = []

        def while_saving(self, session, model):
            with _session(context) as other:
                other.connection().execute(text(LOCK_TIMEOUT))
                try:
                    other.connection().execute(text(PLATFORM_LOCK_SHARED))
                    blocked.append(False)
                except OperationalError as error:
                    blocked.append("lock timeout" in str(error))
            return original(self, session, model)

        with patch.object(LlmProviderAccessLookup, "require_platform_default", while_saving):
            response = _put(context, ANTHROPIC_DEFAULT)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        assert_that(blocked, equal_to([True]))
