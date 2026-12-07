from contextlib import nullcontext
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import Mock, patch
from uuid import UUID, uuid7

import pytest
from fastapi import status
from hamcrest import assert_that, equal_to, has_length
from sqlmodel import Session, col, select

from api.domains.agent_settings.models import OrganizationAgentSettings
from api.domains.agents.model_cutoff import SWEEP_ACTOR, AgentModelCutoffService
from api.domains.agents.models import Agent, AgentStatus, StorageMoveStep
from api.domains.agents.repository import AgentRepository
from api.domains.events import ActorIdentity, ActorIdentityType
from api.domains.events.models import OutboxMessage
from api.domains.llm_providers.models import (
    OPENROUTER_CONNECTION_ID,
    LlmProviderConnection,
    LlmProviderConnectionOrganization,
    LlmProviderModel,
    OrganizationAccess,
    PriceSource,
    ProviderType,
)
from api.domains.organizations.llm_budget_service import OrganizationLlmBudgetService
from api.domains.organizations.models import Organization
from api.domains.restore_points.service import RestorePointService
from api.domains.usage.models import SuspensionReason
from api.infrastructure.crypto import encrypt_token
from api.infrastructure.litellm.client import LiteLLMClient
from api.infrastructure.llm_provider_catalogue.catalogue import LlmProviderCatalogue
from api.tests.core.givenpy import given
from api.tests.integration.test_agent_bots import _GIVEN, _stored
from api.tests.steps.agent import TEST_ENCRYPTION_KEY, there_is_an_agent
from api.tests.steps.user import there_is_a_user, there_is_an_access_token_for_user

PROVIDERS = "/api/v1/platform/settings/llm-providers"
DEFAULT_MODEL = "/api/v1/platform/settings/default-model"
OPENROUTER_RUNNING = "litellm/openrouter/gpt-5-mini"
SONNET = "claude-sonnet-4-5"
HAIKU = "claude-haiku-4-5"
SONNET_STORED = f"litellm/anthropic/{SONNET}"
HAIKU_STORED = f"litellm/anthropic/{HAIKU}"
MODEL_UNAVAILABLE_SUMMARY = (
    "The agent couldn't run — its model was no longer available to this organization. "
    "Choose another model or ask a Platform Administrator, then start the agent again."
)
_SYSTEM = ActorIdentity(type=ActorIdentityType.SYSTEM, id="test")
CUT_OFF = (AgentStatus.ERROR, "MODEL_UNAVAILABLE")
RUNNING = (AgentStatus.RUNNING, None)


def _session(context) -> Session:
    return Session(context.postgres_delegate.engine)


def _organization(context, name: str) -> UUID:
    with _session(context) as session:
        organization = Organization(name=name, allowed_models=["openrouter/*"])
        session.add(organization)
        session.commit()
        return organization.id


def _allow_anthropic(context) -> None:
    with _session(context) as session:
        organization = session.get_one(Organization, context.organization.id)
        organization.allowed_models = ["openrouter/*", f"anthropic/{SONNET}", f"anthropic/{HAIKU}"]
        session.add(organization)
        session.commit()


def anthropic_connected(context) -> None:
    with _session(context) as session:
        connection = LlmProviderConnection(
            slug="anthropic",
            name="Anthropic",
            provider_type=ProviderType.ANTHROPIC,
            api_key_encrypted=encrypt_token("sk-test-key-a1b2", TEST_ENCRYPTION_KEY),
            api_key_last4="a1b2",
        )
        session.add(connection)
        session.flush()
        for model_id in (SONNET, HAIKU):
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
    _allow_anthropic(context)
    litellm = context.injector.get(LiteLLMClient)
    litellm.list_model_deployments.return_value = []
    litellm.delete_model_deployment.return_value = True
    context.injector.get(LlmProviderCatalogue).list_models = Mock(return_value=[SONNET, HAIKU])


def _running(
    context,
    name: str,
    *,
    organization_id: UUID | None = None,
    model: str = "",
    running_model: str = OPENROUTER_RUNNING,
    parent: UUID | None = None,
    slot: int | None = None,
) -> UUID:
    there_is_an_agent(
        name=name,
        status=AgentStatus.RUNNING,
        organization_id=organization_id,
        model=model,
        parent_agent_id=parent,
        bot_slot=slot,
    )(context)
    with _session(context) as session:
        agent = session.get_one(Agent, context.agent.id)
        agent.running_model = running_model
        session.add(agent)
        session.commit()
        return agent.id


def _admin(context) -> dict:
    owner, organization, token = context.user, context.organization, context.access_token
    del context.organization
    try:
        admin_id = uuid7()
        there_is_a_user(id=admin_id, email=f"platform-{admin_id}@example.com", is_platform_admin=True)(context)
        there_is_an_access_token_for_user(admin_id)(context)
        context.admin_id = admin_id
        return {"Authorization": f"Bearer {context.access_token}"}
    finally:
        context.user, context.organization, context.access_token = owner, organization, token


def _narrow(context, slug: str, organization_id: UUID):
    return context.client.put(
        f"{PROVIDERS}/{slug}/organizations",
        json={"organization_access": "all_except", "organization_ids": [str(organization_id)]},
        headers=_admin(context),
    )


def _stopped_events(context, organization_id: UUID) -> list[OutboxMessage]:
    with _session(context) as session:
        return list(
            session.exec(
                select(OutboxMessage).where(
                    col(OutboxMessage.event_name) == "agent.stopped",
                    col(OutboxMessage.organization_id) == organization_id,
                )
            ).all()
        )


def _outcome(context, agent_id: UUID) -> tuple:
    stored = _stored(context, agent_id)
    return stored.status, stored.last_error_code


def _close_openrouter_to_acme(context) -> None:
    with _session(context) as session:
        connection = session.get_one(LlmProviderConnection, OPENROUTER_CONNECTION_ID)
        connection.organization_access = OrganizationAccess.ALL_EXCEPT
        session.add(connection)
        session.add(
            LlmProviderConnectionOrganization(connection_id=connection.id, organization_id=context.organization.id)
        )
        session.commit()


def test_narrowing_openrouter_away_from_acme_stops_its_running_agent_with_why():
    with given(_GIVEN) as context:
        acme = _running(context, "Acme Agent")
        beta = _organization(context, "Beta")
        beta_agent = _running(context, "Beta Agent", organization_id=beta)

        response = _narrow(context, "openrouter", context.organization.id)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        stored = _stored(context, acme)
        assert_that(
            (stored.status, stored.last_error_code, stored.last_error, stored.running_model),
            equal_to((AgentStatus.ERROR, "MODEL_UNAVAILABLE", MODEL_UNAVAILABLE_SUMMARY, "")),
        )
        [event] = _stopped_events(context, context.organization.id)
        assert_that(
            (event.payload["new_status"], event.actor["type"], event.actor["id"]),
            equal_to((AgentStatus.ERROR.value, ActorIdentityType.USER.value, str(context.admin_id))),
        )
        assert_that(_outcome(context, beta_agent), equal_to(RUNNING))
        assert_that(_stopped_events(context, beta), has_length(0))


def test_removing_a_model_stops_only_the_agents_running_it():
    with given([*_GIVEN, anthropic_connected]) as context:
        on_haiku = _running(context, "Haiku Agent", model=HAIKU_STORED, running_model=HAIKU_STORED)
        on_sonnet = _running(context, "Sonnet Agent", model=SONNET_STORED, running_model=SONNET_STORED)

        response = context.client.put(
            f"{PROVIDERS}/anthropic/models",
            json={"models": [{"model_id": SONNET, "price": "stored"}]},
            headers=_admin(context),
        )

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        assert_that((_outcome(context, on_haiku), _outcome(context, on_sonnet)), equal_to((CUT_OFF, RUNNING)))


def test_deleting_a_connection_stops_its_agents():
    with given([*_GIVEN, anthropic_connected]) as context:
        on_sonnet = _running(context, "Sonnet Agent", model=SONNET_STORED, running_model=SONNET_STORED)
        on_openrouter = _running(context, "OpenRouter Agent")

        response = context.client.delete(f"{PROVIDERS}/anthropic", headers=_admin(context))

        assert_that(response.status_code, equal_to(status.HTTP_204_NO_CONTENT), response.text)
        assert_that((_outcome(context, on_sonnet), _outcome(context, on_openrouter)), equal_to((CUT_OFF, RUNNING)))


def test_a_platform_default_acme_cannot_use_stops_its_inheriting_agent_not_its_pinned_one():
    with given([*_GIVEN, anthropic_connected]) as context:
        inheriting = _running(context, "Inheriting Agent")
        pinned = _running(context, "Pinned Agent", model=OPENROUTER_RUNNING)
        admin = _admin(context)
        context.client.put(
            f"{PROVIDERS}/anthropic/organizations",
            json={"organization_access": "all_except", "organization_ids": [str(context.organization.id)]},
            headers=admin,
        )

        response = context.client.put(DEFAULT_MODEL, json={"model": SONNET_STORED}, headers=admin)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        assert_that((_outcome(context, inheriting), _outcome(context, pinned)), equal_to((CUT_OFF, RUNNING)))


def test_a_bot_cut_off_alone_restarts_its_parent_without_it():
    with given([*_GIVEN, anthropic_connected]) as context:
        parent = _running(context, "Parent")
        bot = _running(context, "Bot", model=SONNET_STORED, running_model=SONNET_STORED, parent=parent, slot=1)

        response = _narrow(context, "anthropic", context.organization.id)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        assert_that(_outcome(context, parent), equal_to(RUNNING))
        stored = _stored(context, bot)
        assert_that(
            (stored.status, stored.last_error_code, stored.last_error),
            equal_to((AgentStatus.ERROR, "MODEL_UNAVAILABLE", MODEL_UNAVAILABLE_SUMMARY)),
        )


def test_a_cut_off_parent_stops_with_its_cut_off_bot_and_its_other_bot_stops():
    with given([*_GIVEN, anthropic_connected]) as context:
        parent = _running(context, "Parent")
        cut_bot = _running(context, "OpenRouter Bot", parent=parent, slot=1)
        other_bot = _running(
            context, "Anthropic Bot", model=SONNET_STORED, running_model=SONNET_STORED, parent=parent, slot=2
        )

        response = _narrow(context, "openrouter", context.organization.id)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        assert_that(
            (_outcome(context, parent), _outcome(context, cut_bot), _outcome(context, other_bot)),
            equal_to((CUT_OFF, CUT_OFF, (AgentStatus.STOPPED, None))),
        )


def _busy_lock(context, agent_id):
    return context.injector.get(AgentRepository).lifecycle_lock(agent_id)


def _updating(context, agent_id):
    with _session(context) as session:
        agent = session.get_one(Agent, agent_id)
        agent.managed_update_heartbeat_at = datetime.now(UTC)
        session.add(agent)
        session.commit()
    return nullcontext()


def _moving_storage(context, agent_id):
    with _session(context) as session:
        agent = session.get_one(Agent, agent_id)
        agent.storage_move_step = StorageMoveStep.CAPTURING
        agent.storage_move_heartbeat_at = datetime.now(UTC)
        session.add(agent)
        session.commit()
    return nullcontext()


def _restoring(context, agent_id):
    return patch.object(RestorePointService, "has_blocking_operation", side_effect=lambda pod_id: pod_id == agent_id)


@pytest.mark.parametrize(
    "busy",
    [_busy_lock, _updating, _moving_storage, _restoring],
    ids=["lock", "managed_update", "storage_move", "restore"],
)
def test_a_busy_agent_is_left_running_and_the_others_stop(busy):
    with given(_GIVEN) as context:
        held = _running(context, "Busy Agent")
        other = _running(context, "Other Agent")

        with busy(context, held):
            response = _narrow(context, "openrouter", context.organization.id)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        assert_that((_outcome(context, held), _outcome(context, other)), equal_to((RUNNING, CUT_OFF)))


def test_stopping_cut_off_agents_again_changes_nothing():
    with given(_GIVEN) as context:
        acme = _running(context, "Acme Agent")
        _narrow(context, "openrouter", context.organization.id)

        context.injector.get(AgentModelCutoffService).stop_cut_off(lambda _: _SYSTEM, True)

        assert_that(_outcome(context, acme), equal_to(CUT_OFF))
        assert_that(_stopped_events(context, context.organization.id), has_length(1))


def test_re_opening_openrouter_stops_nothing():
    with given(_GIVEN) as context:
        acme = _running(context, "Acme Agent")
        _close_openrouter_to_acme(context)

        response = context.client.put(
            f"{PROVIDERS}/openrouter/organizations",
            json={"organization_access": "all", "organization_ids": []},
            headers=_admin(context),
        )

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        assert_that(_outcome(context, acme), equal_to(RUNNING))
        assert_that(_stopped_events(context, context.organization.id), has_length(0))


def test_the_llm_reconciliation_stops_an_agent_a_save_missed():
    with given(_GIVEN) as context:
        acme = _running(context, "Acme Agent")
        _close_openrouter_to_acme(context)

        context.injector.get(OrganizationLlmBudgetService).reconcile_llm_budgets()

        assert_that(_outcome(context, acme), equal_to(CUT_OFF))
        [event] = _stopped_events(context, context.organization.id)
        assert_that((event.actor["type"], event.actor["id"]), equal_to((SWEEP_ACTOR.type.value, SWEEP_ACTOR.id)))


def test_the_llm_reconciliation_stops_the_parent_of_a_cut_off_bot_instead_of_restarting_it():
    with given([*_GIVEN, anthropic_connected]) as context:
        parent = _running(context, "Parent")
        bot = _running(context, "Bot", model=SONNET_STORED, running_model=SONNET_STORED, parent=parent, slot=1)
        with _session(context) as session:
            connection = session.exec(
                select(LlmProviderConnection).where(col(LlmProviderConnection.slug) == "anthropic")
            ).one()
            connection.organization_access = OrganizationAccess.ALL_EXCEPT
            session.add(connection)
            session.add(
                LlmProviderConnectionOrganization(connection_id=connection.id, organization_id=context.organization.id)
            )
            session.commit()

        context.injector.get(OrganizationLlmBudgetService).reconcile_llm_budgets()

        assert_that(
            (_outcome(context, parent), _outcome(context, bot)), equal_to(((AgentStatus.STOPPED, None), CUT_OFF))
        )


def _set(context, agent_id: UUID, **fields) -> None:
    with _session(context) as session:
        agent = session.get_one(Agent, agent_id)
        for name, value in fields.items():
            setattr(agent, name, value)
        session.add(agent)
        session.commit()


def test_a_parent_pinned_to_a_model_taken_away_stops_with_its_bot_and_why():
    with given([*_GIVEN, anthropic_connected]) as context:
        parent = _running(context, "Parent", model=SONNET_STORED)
        bot = _running(context, "Bot", model=SONNET_STORED, running_model=SONNET_STORED, parent=parent, slot=1)

        response = _narrow(context, "anthropic", context.organization.id)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        assert_that((_outcome(context, parent), _outcome(context, bot)), equal_to((CUT_OFF, CUT_OFF)))


def test_an_agent_pinned_to_a_model_taken_away_stops_though_it_runs_another():
    with given([*_GIVEN, anthropic_connected]) as context:
        pinned = _running(context, "Pinned Agent", model=SONNET_STORED)

        _narrow(context, "anthropic", context.organization.id)

        assert_that(_outcome(context, pinned), equal_to(CUT_OFF))


def test_an_inheriting_agent_running_another_connection_stops_when_its_default_is_taken_away():
    with given([*_GIVEN, anthropic_connected]) as context:
        inheriting = _running(context, "Inheriting Agent")
        with _session(context) as session:
            session.add(OrganizationAgentSettings(organization_id=context.organization.id, default_model=SONNET_STORED))
            session.commit()

        _narrow(context, "anthropic", context.organization.id)

        assert_that(_outcome(context, inheriting), equal_to(CUT_OFF))
        [event] = _stopped_events(context, context.organization.id)
        assert_that(
            (event.actor["type"], event.actor["id"]), equal_to((ActorIdentityType.USER.value, str(context.admin_id)))
        )


def test_a_running_bot_of_a_stopped_parent_is_marked_cut_off_and_the_parent_left():
    with given(_GIVEN) as context:
        parent = _running(context, "Parent", running_model=SONNET_STORED)
        bot = _running(context, "Bot", parent=parent, slot=1)
        _set(context, parent, status=AgentStatus.STOPPED, running_model="")

        _narrow(context, "openrouter", context.organization.id)

        assert_that(
            (_outcome(context, parent), _outcome(context, bot)), equal_to(((AgentStatus.STOPPED, None), CUT_OFF))
        )


def test_a_suspended_parent_of_a_cut_off_bot_stops_instead_of_restarting():
    with given([*_GIVEN, anthropic_connected]) as context:
        parent = _running(context, "Parent")
        bot = _running(context, "Bot", model=SONNET_STORED, running_model=SONNET_STORED, parent=parent, slot=1)
        _set(context, parent, suspended_at=datetime.now(UTC), suspension_reason=SuspensionReason.TIER)
        agents = context.injector.get(AgentModelCutoffService).agents

        with patch.object(agents, "_start_agent_unchecked") as start:
            _narrow(context, "anthropic", context.organization.id)

        start.assert_not_called()
        assert_that(
            (_outcome(context, parent), _outcome(context, bot)), equal_to(((AgentStatus.STOPPED, None), CUT_OFF))
        )
