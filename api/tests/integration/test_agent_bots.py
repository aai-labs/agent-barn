import json
from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import patch
from uuid import UUID, uuid7

import pytest
import yaml
from fastapi import status
from hamcrest import assert_that, contains_inanyorder, contains_string, equal_to, has_item, has_items, is_not
from sqlmodel import Session, select

from api.core.config import Config as AppConfig
from api.domains.agent_settings.models import OrganizationAgentSettings
from api.domains.agents.key_models import AgentKeyModelService
from api.domains.agents.models import AgentStatus, AgentType, CommandApprovalMode, pod_agent_id
from api.domains.agents.repository import AgentRepository
from api.domains.agents.service import AgentService
from api.domains.communications.models import CommunicationConnection
from api.domains.events import ActorIdentity, ActorIdentityType
from api.domains.integrations.runtime import RuntimeContext
from api.domains.llm_providers.models import (
    LlmProviderConnection,
    LlmProviderModel,
    OrganizationAccess,
    PriceSource,
    ProviderType,
)
from api.domains.organizations.models import Organization
from api.domains.organizations.repository import OrganizationRepository
from api.domains.rbac.catalog import AGENT_EDITOR_ROLE_ID, AGENT_OWNER_ROLE_ID, AGENT_VIEWER_ROLE_ID
from api.domains.templates.repository import TemplateRepository
from api.domains.usage.models import SuspensionReason
from api.domains.users.organization_users.models import OrganizationRole
from api.infrastructure.crypto import encrypt_token
from api.infrastructure.kubernetes.client import KubernetesClient
from api.infrastructure.litellm.client import LiteLLMClient, LiteLLMError
from api.infrastructure.openrouter.client import OpenRouterClient
from api.tests.core.givenpy import given
from api.tests.core.modules import create_test_client, prepare_api_server, prepare_injector, set_env_variable
from api.tests.integration.test_communication_connections import _discord_payload, _slack_payload
from api.tests.integration.test_organization_agent_limits import a_platform_administrator_is_signed_in
from api.tests.steps.agent import (
    FAKE_LITELLM_KEY,
    TEST_ENCRYPTION_KEY,
    MockK8sModule,
    MockLiteLLMModule,
    there_is_a_shared_credential,
    there_is_agent_access,
    there_is_an_agent,
    use_org_for_auth,
)
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.organization import there_is_an_organization, there_is_an_organization_with_user_and_access_token
from api.tests.steps.resource_usage import MockPrometheusModule
from api.tests.steps.template import there_is_a_template
from api.tests.steps.user import there_is_a_user, there_is_an_access_token_for_user

BASE = "/api/v1/organizations/{organization_id}/agents"
ROUTE_MISSING = "Not Found"
_SYSTEM = ActorIdentity(type=ActorIdentityType.SYSTEM, id="test")
CREATE = {"name": "Sales", "template_key": "test-template"}
UNSYNCABLE_MODEL = "litellm/openrouter/contract/unsyncable"
BOT_KEY = "sk-bot-key-for-tests"
ORGANIZATION_DEFAULT = "litellm/openrouter/qwen/qwen3.6-plus"
FIRECRAWL_SECRET = {"provider": "firecrawl", "content": {"api_key": "fc-bot-fixture"}}
RESTORE_POINT = "01a1b000-0000-7000-8000-000000000000"
CLOSED_MODEL_ID = "claude-sonnet-4-5"
CLOSED_MODEL = f"litellm/anthropic/{CLOSED_MODEL_ID}"
MODEL_UNAVAILABLE_SUMMARY = (
    "The agent couldn't run — its model was no longer available to this organization. "
    "Choose another model or ask a Platform Administrator, then start the agent again."
)
POD_OPERATIONS = [
    ("post", "/start", None),
    ("post", "/stop", None),
    ("post", "/managed-update", None),
    ("put", "/agent-size", {"agent_size_id": None}),
    ("post", "/restore-points", {}),
    ("post", f"/restore-points/{RESTORE_POINT}/restore", {}),
    ("delete", f"/restore-points/{RESTORE_POINT}", None),
    ("get", "/logs", None),
    ("get", "/logs/history", None),
    ("get", "/logs/stream", None),
    ("get", "/diagnostics", None),
    ("get", "/resource-usage", None),
    ("put", "/file-sync", {"enabled": True}),
]
_GIVEN = [
    set_env_variable(
        {
            "AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY,
            "LITELLM_BASE_URL": "http://litellm:4000",
            "LITELLM_SECRET_NAME": "litellm",
            "AGENT_DEFAULT_MODEL": "litellm/openrouter/gpt-5-mini",
            "SKIP_SLACK_TOKEN_VALIDATION": "true",
            "SKIP_DISCORD_TOKEN_VALIDATION": "true",
        }
    ),
    prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule(), MockPrometheusModule()]),
    prepare_api_server(),
    create_test_client(),
    database_repo_is_ready(),
    database_is_clean(),
    there_is_an_organization_with_user_and_access_token(),
    use_org_for_auth(),
]


def _auth(context):
    return {"Authorization": f"Bearer {context.access_token}"}


def _parent_with_bots(*slots, status=AgentStatus.STOPPED, agent_type=AgentType.HERMES):
    def step(context):
        there_is_an_agent(name="Parent", agent_type=agent_type, status=status)(context)
        context.parent = context.agent
        context.bots = []
        for slot in slots:
            there_is_an_agent(
                name=f"Bot {slot}",
                agent_type=agent_type,
                status=status,
                parent_agent_id=context.parent.id,
                bot_slot=slot,
            )(context)
            context.bots.append(context.agent)
        context.bot = context.bots[0] if context.bots else None

    return step


def _member(context):
    owner_token = context.access_token
    member_id = uuid7()
    there_is_a_user(
        id=member_id,
        email=f"member-{member_id}@example.com",
        role=OrganizationRole.MEMBER,
        organization_id=context.organization.id,
    )(context)
    context.member_id = member_id
    context.member_membership_id = context.organization_user.id
    context.access_token = owner_token


def _act_as_member(context):
    there_is_an_access_token_for_user(context.member_id)(context)


def _grant(context, agent, role_id):
    there_is_agent_access(membership_id=context.member_membership_id, agent_id=agent.id, access_role_id=role_id)(
        context
    )


def _get(context, path):
    return context.client.get(f"{BASE}{path}", headers=_auth(context))


def _share(context, agent, *, general_access_role_id=None, assignments=()):
    return context.client.put(
        f"{BASE}/{agent.id}/share",
        json={
            "general_access_role_id": str(general_access_role_id) if general_access_role_id else None,
            "assignments": [{"user_id": str(user_id), "access_role_id": str(role)} for user_id, role in assignments],
        },
        headers=_auth(context),
    )


def _names(response):
    return [item["name"] for item in response.json()["items"]]


def test_bots_are_left_out_of_the_agent_list():
    with given([*_GIVEN, _parent_with_bots(1, 2)]) as context:
        response = _get(context, "")

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        assert_that(_names(response), equal_to(["Parent"]))
        assert_that(response.json()["total"], equal_to(1))


def test_the_agent_list_includes_bots_only_when_asked():
    with given([*_GIVEN, _parent_with_bots(1, 2)]) as context:
        response = _get(context, "?include_bots=true")

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        assert_that(_names(response), equal_to(["Parent", "Bot 1", "Bot 2"]))
        assert_that(response.json()["total"], equal_to(3))
        parents = {item["name"]: item["parent_agent_id"] for item in response.json()["items"]}
        assert_that(parents["Bot 1"], equal_to(str(context.parent.id)))


def test_a_member_sees_the_bots_of_a_parent_they_can_read():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        _member(context)
        _grant(context, context.parent, AGENT_VIEWER_ROLE_ID)
        _act_as_member(context)

        response = _get(context, "?include_bots=true")

        assert_that(_names(response), equal_to(["Parent", "Bot 1"]))


def test_a_bot_is_reachable_by_its_own_id():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        response = _get(context, f"/{context.bot.id}")

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        assert_that(response.json()["parent_agent_id"], equal_to(str(context.parent.id)))


def test_an_agent_without_a_parent_reads_a_null_parent():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        response = _get(context, f"/{context.parent.id}")

        assert_that(response.json()["parent_agent_id"], equal_to(None))


def test_the_bots_route_lists_a_parents_bots_in_slot_order():
    with given([*_GIVEN, _parent_with_bots(2, 1)]) as context:
        response = _get(context, f"/{context.parent.id}/bots")

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        assert_that([bot["name"] for bot in response.json()], equal_to(["Bot 1", "Bot 2"]))


def test_an_agent_without_bots_lists_none():
    with given([*_GIVEN, _parent_with_bots()]) as context:
        response = _get(context, f"/{context.parent.id}/bots")

        assert_that(response.json(), equal_to([]))


def test_a_deleted_bot_is_gone_from_the_list_and_its_own_route():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        there_is_an_agent(
            name="Deleted bot",
            agent_type=AgentType.HERMES,
            parent_agent_id=context.parent.id,
            bot_slot=2,
            deleted=True,
        )(context)

        listed = _get(context, f"/{context.parent.id}/bots")
        direct = _get(context, f"/{context.agent.id}")

        assert_that([bot["name"] for bot in listed.json()], equal_to(["Bot 1"]))
        assert_that(direct.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_another_organizations_parent_is_not_found():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        parent_id = context.parent.id
        there_is_an_organization(name="Other Organization")(context)
        there_is_an_organization_with_user_and_access_token()(context)
        use_org_for_auth()(context)

        response = _get(context, f"/{parent_id}/bots")

        assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))
        assert_that(response.json()["detail"], is_not(equal_to(ROUTE_MISSING)))


def test_a_member_with_no_access_cannot_see_bots():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        _member(context)
        _act_as_member(context)

        assert_that(_get(context, f"/{context.bot.id}").status_code, equal_to(status.HTTP_404_NOT_FOUND))
        listed = _get(context, f"/{context.parent.id}/bots")
        assert_that(listed.status_code, equal_to(status.HTTP_404_NOT_FOUND))
        assert_that(listed.json()["detail"], is_not(equal_to(ROUTE_MISSING)))


def test_access_to_the_parent_reaches_its_bots():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        _member(context)
        _grant(context, context.parent, AGENT_VIEWER_ROLE_ID)
        _act_as_member(context)

        bot = _get(context, f"/{context.bot.id}")
        listed = _get(context, f"/{context.parent.id}/bots")

        assert_that(bot.status_code, equal_to(status.HTTP_200_OK))
        assert_that(bot.json()["allowed_actions"], is_not(has_item("agent.update")))
        assert_that([item["name"] for item in listed.json()], equal_to(["Bot 1"]))


def test_general_access_on_the_parent_reaches_its_bots():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        _member(context)
        assert_that(
            _share(context, context.parent, general_access_role_id=AGENT_VIEWER_ROLE_ID).status_code,
            equal_to(status.HTTP_200_OK),
        )
        _act_as_member(context)

        assert_that(_get(context, f"/{context.bot.id}").status_code, equal_to(status.HTTP_200_OK))


def test_a_bot_grant_adds_to_the_parents_grant():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        _member(context)
        _grant(context, context.parent, AGENT_VIEWER_ROLE_ID)
        _grant(context, context.bot, AGENT_EDITOR_ROLE_ID)
        _act_as_member(context)

        bot = _get(context, f"/{context.bot.id}").json()
        parent = _get(context, f"/{context.parent.id}").json()

        assert_that(bot["allowed_actions"], has_item("agent.update"))
        assert_that(parent["allowed_actions"], is_not(has_item("agent.update")))


def test_a_bot_cannot_be_shared_with_a_member_who_cannot_read_its_parent():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        _member(context)

        response = _share(context, context.bot, assignments=[(context.member_id, AGENT_VIEWER_ROLE_ID)])

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))


def test_a_bot_can_be_shared_with_a_member_who_reads_its_parent():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        _member(context)
        _grant(context, context.parent, AGENT_VIEWER_ROLE_ID)

        response = _share(context, context.bot, assignments=[(context.member_id, AGENT_EDITOR_ROLE_ID)])

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))


def test_general_access_on_a_bot_needs_general_access_on_its_parent():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        refused = _share(context, context.bot, general_access_role_id=AGENT_VIEWER_ROLE_ID)
        _share(context, context.parent, general_access_role_id=AGENT_VIEWER_ROLE_ID)
        allowed = _share(context, context.bot, general_access_role_id=AGENT_EDITOR_ROLE_ID)

        assert_that(refused.status_code, equal_to(status.HTTP_409_CONFLICT))
        assert_that(allowed.status_code, equal_to(status.HTTP_200_OK))


def test_losing_the_parent_hides_a_bot_shared_on_its_own():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        _member(context)
        _grant(context, context.parent, AGENT_VIEWER_ROLE_ID)
        _grant(context, context.bot, AGENT_EDITOR_ROLE_ID)
        assert_that(_share(context, context.parent).status_code, equal_to(status.HTTP_200_OK))
        _act_as_member(context)

        assert_that(_get(context, f"/{context.bot.id}").status_code, equal_to(status.HTTP_404_NOT_FOUND))
        assert_that(_names(_get(context, "?include_bots=true")), equal_to([]))
        assert_that(_get(context, f"/{context.parent.id}/bots").status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_a_restricted_parent_hides_a_bot_open_to_the_organization():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        _member(context)
        _share(context, context.parent, general_access_role_id=AGENT_VIEWER_ROLE_ID)
        _share(context, context.bot, general_access_role_id=AGENT_EDITOR_ROLE_ID)
        assert_that(_share(context, context.parent).status_code, equal_to(status.HTTP_200_OK))
        _act_as_member(context)

        assert_that(_get(context, f"/{context.bot.id}").status_code, equal_to(status.HTTP_404_NOT_FOUND))
        assert_that(_names(_get(context, "?include_bots=true")), equal_to([]))


def test_a_bot_open_to_the_organization_stays_visible_with_its_parent():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        _member(context)
        _share(context, context.parent, general_access_role_id=AGENT_VIEWER_ROLE_ID)
        _share(context, context.bot, general_access_role_id=AGENT_EDITOR_ROLE_ID)
        _act_as_member(context)

        bot = _get(context, f"/{context.bot.id}")

        assert_that(bot.status_code, equal_to(status.HTTP_200_OK))
        assert_that(bot.json()["allowed_actions"], has_item("agent.update"))


def test_a_bots_lifecycle_lock_is_its_parents():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        repository = context.injector.get(AgentRepository)

        with repository.lifecycle_lock(context.parent.id) as parent_acquired:
            with repository.lifecycle_lock(context.bot.id) as bot_acquired:
                assert_that((parent_acquired, bot_acquired), equal_to((True, False)))


def test_a_bot_runs_in_its_parents_pod():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        assert_that(pod_agent_id(context.bot), equal_to(context.parent.id))
        assert_that(pod_agent_id(context.parent), equal_to(context.parent.id))


def test_platform_pod_queries_leave_out_bots():
    with given([*_GIVEN, _parent_with_bots(1, status=AgentStatus.RUNNING)]) as context:
        repository = context.injector.get(AgentRepository)

        running = [agent.id for agent in repository.find_all_running()]
        live = [identity.id for identity in repository.find_live_for_platform_usage()]

        assert_that(running, contains_inanyorder(context.parent.id))
        assert_that(live, contains_inanyorder(context.parent.id))


def _create_bot(context, parent, **fields):
    return context.client.post(f"{BASE}/{parent.id}/bots", json={**CREATE, **fields}, headers=_auth(context))


def _stored(context, agent_id):
    return context.injector.get(AgentRepository).get_by_id(UUID(str(agent_id)))


def _organization_may_run(limit):
    def step(context):
        organizations = context.injector.get(OrganizationRepository)
        organization = organizations.get(context.organization.id)
        organization.agent_limit = limit
        organizations.save(organization)

    return step


def test_creating_a_bot_makes_a_stopped_hermes_agent_inside_its_parent():
    with given([*_GIVEN, there_is_a_template(), _parent_with_bots()]) as context:
        response = _create_bot(context, context.parent)

        assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
        body = response.json()
        assert_that(body["parent_agent_id"], equal_to(str(context.parent.id)))
        assert_that(body["agent_type"], equal_to("hermes"))
        assert_that(body["status"], equal_to("STOPPED"))
        stored = _stored(context, body["id"])
        assert_that((stored.bot_slot, stored.file_sync_enabled), equal_to((1, False)))


def test_a_new_bots_key_lists_its_own_model():
    with given([*_GIVEN, there_is_a_template(), _parent_with_bots()]) as context:
        response = _create_bot(context, context.parent, model="litellm/openrouter/openai/gpt-5-nano")

        assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
        assert_that(
            context.injector.get(LiteLLMClient).generate_key.call_args.kwargs["models"],
            has_item("openrouter/openai/gpt-5-nano"),
        )


def test_a_new_bot_takes_its_parents_turn_limit():
    with given([*_GIVEN, there_is_a_template(), _parent_with_bots()]) as context:
        context.parent.max_turns = 77
        context.injector.get(AgentRepository).save(context.parent)

        response = _create_bot(context, context.parent)

        assert_that(_stored(context, response.json()["id"]).max_turns, equal_to(77))


def test_a_new_bot_takes_the_lowest_free_slot():
    with given([*_GIVEN, there_is_a_template(), _parent_with_bots(1, 3)]) as context:
        response = _create_bot(context, context.parent)

        assert_that(_stored(context, response.json()["id"]).bot_slot, equal_to(2))


def test_a_deleted_bots_slot_is_reused():
    with given([*_GIVEN, there_is_a_template(), _parent_with_bots(1)]) as context:
        context.bot.deleted_at = datetime.now(UTC)
        context.injector.get(AgentRepository).save(context.bot)

        response = _create_bot(context, context.parent)

        assert_that(_stored(context, response.json()["id"]).bot_slot, equal_to(1))


def test_a_sixth_bot_is_refused():
    with given([*_GIVEN, there_is_a_template(), _parent_with_bots(1, 2, 3, 4, 5)]) as context:
        response = _create_bot(context, context.parent)

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
        assert_that(response.json()["detail"], contains_string("5"))


def test_a_bot_takes_no_place_in_the_organizations_agent_limit():
    # The Parent Agent fills a limit of one; its Bots run in its pod, so they still fit.
    with given([*_GIVEN, there_is_a_template(), _parent_with_bots(1), _organization_may_run(1)]) as context:
        response = _create_bot(context, context.parent)

        assert_that(response.status_code, equal_to(status.HTTP_201_CREATED), response.text)


def test_the_agent_limit_counts_parent_agents_only():
    with given([*_GIVEN, there_is_a_template(), _parent_with_bots(1, 2, 3), _organization_may_run(2)]) as context:
        organization = context.client.get(f"/api/v1/organizations/{context.organization.id}", headers=_auth(context))
        assert_that(organization.json()["agent_limit_reached"], equal_to(False))

        second = context.client.post(BASE, json={**CREATE, "name": "Second"}, headers=_auth(context))
        assert_that(second.status_code, equal_to(status.HTTP_201_CREATED), second.text)

        third = context.client.post(BASE, json={**CREATE, "name": "Third"}, headers=_auth(context))
        assert_that(third.status_code, equal_to(status.HTTP_409_CONFLICT))
        assert_that(third.json()["detail"], contains_string("2 agents"))


def _openclaw_parent_with_bots(*slots):
    return _parent_with_bots(*slots, agent_type=AgentType.OPENCLAW)


def test_creating_a_bot_under_an_openclaw_parent_makes_a_stopped_openclaw_bot():
    with given([*_GIVEN, there_is_a_template(), _openclaw_parent_with_bots()]) as context:
        response = _create_bot(context, context.parent)

        assert_that(response.status_code, equal_to(status.HTTP_201_CREATED), response.text)
        body = response.json()
        assert_that((body["parent_agent_id"], body["agent_type"]), equal_to((str(context.parent.id), "openclaw")))
        stored = _stored(context, body["id"])
        assert_that(
            (stored.status, stored.bot_slot, stored.approval_mode, stored.max_turns, stored.file_sync_enabled),
            equal_to((AgentStatus.STOPPED, 1, CommandApprovalMode.AUTO, None, False)),
        )


def test_a_sixth_openclaw_bot_is_refused():
    with given([*_GIVEN, there_is_a_template(), _openclaw_parent_with_bots(1, 2, 3, 4, 5)]) as context:
        response = _create_bot(context, context.parent)

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))


def test_an_openclaw_bot_refuses_verbose_mode():
    with given([*_GIVEN, there_is_a_template(), _openclaw_parent_with_bots()]) as context:
        response = _create_bot(context, context.parent, verbose_mode=True)

        assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST), response.text)
        assert_that(response.json()["detail"], contains_string("OpenClaw"))


def test_an_openclaw_bots_update_refuses_a_turn_limit():
    with given([*_GIVEN, _openclaw_parent_with_bots(1)]) as context:
        response = _update(context, context.bot, max_turns=7)

        assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST), response.text)
        assert_that(response.json()["detail"], contains_string("OpenClaw"))


def test_an_openclaw_bot_cannot_bring_its_own_firecrawl_credential():
    with given([*_GIVEN, there_is_a_template(), _openclaw_parent_with_bots(1)]) as context:
        created = _create_bot(context, context.parent, secrets=[FIRECRAWL_SECRET])
        updated = _update(context, context.bot, secrets=[FIRECRAWL_SECRET])

        for response in (created, updated):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST), response.text)
            assert_that(response.json()["detail"], contains_string("Firecrawl"))
        assert_that(context.injector.get(AgentRepository).get_secrets_for_agent(context.bot.id), equal_to([]))


def test_an_openclaw_bot_cannot_attach_a_shared_firecrawl_credential():
    shared = there_is_a_shared_credential(provider="firecrawl", name="Shared Firecrawl", content={"api_key": "fc-x"})
    with given([*_GIVEN, _openclaw_parent_with_bots(1), shared]) as context:
        response = _update(
            context, context.bot, shared_credentials=[{"shared_credential_id": str(context.shared_credential.id)}]
        )

        assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST), response.text)
        assert_that(response.json()["detail"], contains_string("Firecrawl"))


def test_an_openclaw_parent_keeps_its_own_firecrawl_credential():
    with given([*_GIVEN, _openclaw_parent_with_bots(1)]) as context:
        response = _update(context, context.parent, secrets=[FIRECRAWL_SECRET])

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)


def test_a_bot_cannot_hold_bots():
    with given([*_GIVEN, there_is_a_template(), _parent_with_bots(1)]) as context:
        response = _create_bot(context, context.bot)

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
        assert_that(response.json()["detail"], contains_string("Bot"))


def test_a_running_parent_refuses_a_new_bot():
    with given([*_GIVEN, there_is_a_template(), _parent_with_bots(status=AgentStatus.RUNNING)]) as context:
        response = _create_bot(context, context.parent)

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))


def test_a_parent_in_a_managed_update_refuses_a_new_bot():
    with given([*_GIVEN, there_is_a_template(), _parent_with_bots()]) as context:
        context.parent.managed_update_heartbeat_at = datetime.now(UTC)
        context.injector.get(AgentRepository).save(context.parent)

        response = _create_bot(context, context.parent)

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))


def test_a_parent_mid_lifecycle_refuses_a_new_bot():
    with given([*_GIVEN, there_is_a_template(), _parent_with_bots()]) as context:
        with context.injector.get(AgentRepository).lifecycle_lock(context.parent.id):
            response = _create_bot(context, context.parent)

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))


def test_an_unknown_template_is_not_found():
    with given([*_GIVEN, there_is_a_template(), _parent_with_bots()]) as context:
        response = _create_bot(context, context.parent, template_key="missing")

        assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))
        assert_that(response.json()["detail"], contains_string("missing"))


def test_settings_a_bot_cannot_choose_are_rejected():
    with given([*_GIVEN, there_is_a_template(), _parent_with_bots()]) as context:
        for field, value in (
            ("agent_type", "hermes"),
            ("file_sync_enabled", True),
            ("agent_size_id", str(uuid7())),
            ("max_turns", 10),
        ):
            response = _create_bot(context, context.parent, **{field: value})

            assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_ENTITY))


def test_a_viewer_of_the_parent_cannot_create_a_bot():
    with given([*_GIVEN, there_is_a_template(), _parent_with_bots()]) as context:
        _member(context)
        _grant(context, context.parent, AGENT_VIEWER_ROLE_ID)
        _act_as_member(context)

        assert_that(_create_bot(context, context.parent).status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_a_member_with_no_access_to_the_parent_gets_not_found():
    with given([*_GIVEN, there_is_a_template(), _parent_with_bots()]) as context:
        _member(context)
        _act_as_member(context)

        response = _create_bot(context, context.parent)

        assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))
        assert_that(response.json()["detail"], is_not(equal_to(ROUTE_MISSING)))


def test_an_editor_of_the_parent_creates_a_bot_and_owns_it():
    with given([*_GIVEN, there_is_a_template(), _parent_with_bots()]) as context:
        _member(context)
        _grant(context, context.parent, AGENT_EDITOR_ROLE_ID)
        _act_as_member(context)

        response = _create_bot(context, context.parent)

        assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
        assert_that(response.json()["allowed_actions"], has_item("agent.lifecycle.manage"))


def _k8s(context):
    return context.injector.get(KubernetesClient)


def _call(context, method, path, body=None):
    kwargs = {} if body is None else {"json": body}
    return context.client.request(method, path, headers=_auth(context), **kwargs)


def _deleted_names(mock_method):
    return [call.args[0] for call in mock_method.call_args_list]


@pytest.mark.parametrize(("method", "suffix", "body"), POD_OPERATIONS)
def test_a_pod_operation_on_a_bot_is_refused_and_names_its_parent(method, suffix, body):
    with given([*_GIVEN, _parent_with_bots(1, status=AgentStatus.RUNNING)]) as context:
        response = _call(context, method, f"{BASE}/{context.bot.id}{suffix}", body)

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT), suffix)
        assert_that(response.json()["detail"], contains_string(str(context.parent.id)))
        assert_that(_k8s(context).create_deployment.called, equal_to(False))
        assert_that(_k8s(context).delete_deployment.called, equal_to(False))


def test_a_pod_operation_on_a_bot_stays_hidden_from_someone_with_no_access():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        _member(context)
        _act_as_member(context)

        response = _call(context, "post", f"{BASE}/{context.bot.id}/start")

        assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_a_platform_administrator_cannot_resize_or_restart_a_bot():
    with given([*_GIVEN, _parent_with_bots(1), a_platform_administrator_is_signed_in()]) as context:
        size = _call(context, "put", f"/api/v1/platform/agents/{context.bot.id}/agent-size", {"agent_size_id": None})
        restart = _call(context, "post", f"/api/v1/platform/agents/{context.bot.id}/restart")

        assert_that(size.status_code, equal_to(status.HTTP_409_CONFLICT))
        assert_that(restart.status_code, equal_to(status.HTTP_409_CONFLICT))


def test_a_bots_health_comes_from_its_parents_pod():
    with given([*_GIVEN, _parent_with_bots(1, status=AgentStatus.RUNNING)]) as context:
        _k8s(context).fetch_agent_healthz.return_value = {"status": "ok"}

        response = _call(context, "get", f"{BASE}/{context.bot.id}/healthz")

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        assert_that(_k8s(context).fetch_agent_healthz.call_args.args[0], equal_to(f"agent-{context.parent.id}"))
        assert_that(_k8s(context).get_pod_readiness.call_args.args[0], equal_to(f"agent-{context.parent.id}"))


def test_a_batch_asks_a_parents_pod_once_for_the_parent_and_its_bot():
    with given([*_GIVEN, _parent_with_bots(1, status=AgentStatus.RUNNING)]) as context:
        k8s = _k8s(context)
        pod = f"agent-{context.parent.id}"
        k8s.get_pods_readiness.return_value = {pod: ("ready", None)}
        k8s.fetch_agent_healthz.return_value = {"status": "ok", "served_bots": [str(context.bot.id)]}

        response = context.client.get(
            f"{BASE}/health",
            params={"agent_ids": [str(context.parent.id), str(context.bot.id)]},
            headers=_auth(context),
        )

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        assert_that(
            {item["agent_id"]: item["status"] for item in response.json()},
            equal_to({str(context.parent.id): "ok", str(context.bot.id): "ok"}),
        )
        assert_that([c.args[0] for c in k8s.fetch_agent_healthz.call_args_list], equal_to([pod]))
        assert_that(set(k8s.get_pods_readiness.call_args.args[0]), equal_to({pod}))


def _firecrawl_configured(context):
    config = context.injector.get(AppConfig)
    config.agent_firecrawl_api_key = "fc-platform-fixture"
    config.agent_firecrawl_base_url = "https://configured.firecrawl.example/v1"


def _apply_isolation(context):
    return _call(
        context,
        "put",
        f"{BASE}/{context.bot.id}/integrations/firecrawl/isolation",
        {"isolated": True, "restart": True},
    )


def _apply_custom_api(context):
    return _call(
        context,
        "post",
        f"{BASE}/{context.bot.id}/custom-api-connections/apply",
        {
            "creates": [
                {
                    "name": "Inventory",
                    "base_url": "https://api.example.com/v1",
                    "auth": {"type": "bearer", "token": "fixture-private-token"},
                }
            ],
            "restart": True,
        },
    )


@pytest.mark.parametrize("apply", [_apply_isolation, _apply_custom_api])
def test_applying_a_change_on_a_bot_restarts_its_parent(apply):
    with given([*_GIVEN, _parent_with_bots(1, status=AgentStatus.RUNNING)]) as context:
        _firecrawl_configured(context)

        response = apply(context)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        assert_that(set(_deleted_names(_k8s(context).delete_deployment)), equal_to({f"agent-{context.parent.id}"}))
        created = _k8s(context).create_deployment.call_args.args[1]
        assert_that(created.metadata.name, equal_to(f"agent-{context.parent.id}"))


@pytest.mark.parametrize("apply", [_apply_isolation, _apply_custom_api])
def test_restarting_through_a_bot_needs_lifecycle_on_the_parent(apply):
    with given([*_GIVEN, _parent_with_bots(1, status=AgentStatus.RUNNING)]) as context:
        _firecrawl_configured(context)
        _member(context)
        _grant(context, context.parent, AGENT_VIEWER_ROLE_ID)
        _grant(context, context.bot, AGENT_OWNER_ROLE_ID)
        _act_as_member(context)

        response = apply(context)

        assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN), response.text)
        assert_that(_k8s(context).delete_deployment.called, equal_to(False))


@pytest.mark.parametrize("apply", [_apply_isolation, _apply_custom_api])
def test_a_parent_in_a_managed_update_refuses_a_change_on_its_bot(apply):
    with given([*_GIVEN, _parent_with_bots(1, status=AgentStatus.RUNNING)]) as context:
        _firecrawl_configured(context)
        context.parent.managed_update_heartbeat_at = datetime.now(UTC)
        context.injector.get(AgentRepository).save(context.parent)

        response = apply(context)

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT), response.text)


def test_deleting_a_bot_leaves_the_running_pod_alone():
    with given([*_GIVEN, _parent_with_bots(1, status=AgentStatus.RUNNING)]) as context:
        response = _call(context, "delete", f"{BASE}/{context.bot.id}")

        assert_that(response.status_code, equal_to(status.HTTP_204_NO_CONTENT))
        assert_that(_stored(context, context.bot.id), equal_to(None))
        assert_that(_stored(context, context.parent.id) is not None, equal_to(True))
        for method in ("delete_deployment", "delete_service", "delete_pvc", "delete_secret", "delete_config_map"):
            assert_that(getattr(_k8s(context), method).called, equal_to(False), method)
        context.injector.get(LiteLLMClient).block_key.assert_called_once_with(FAKE_LITELLM_KEY)


def test_a_parent_in_a_managed_update_refuses_deleting_its_bot():
    with given([*_GIVEN, _parent_with_bots(1, status=AgentStatus.RUNNING)]) as context:
        context.parent.managed_update_heartbeat_at = datetime.now(UTC)
        context.injector.get(AgentRepository).save(context.parent)

        response = _call(context, "delete", f"{BASE}/{context.bot.id}")

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))


def test_deleting_a_parent_deletes_its_bots():
    with given([*_GIVEN, _parent_with_bots(1, 2)]) as context:
        response = _call(context, "delete", f"{BASE}/{context.parent.id}")

        assert_that(response.status_code, equal_to(status.HTTP_204_NO_CONTENT))
        for agent in [context.parent, *context.bots]:
            assert_that(_stored(context, agent.id), equal_to(None))
        names = [f"agent-{context.parent.id}", *[f"agent-{bot.id}" for bot in context.bots]]
        assert_that(_deleted_names(_k8s(context).delete_deployment), equal_to(names[:1]))
        assert_that(_deleted_names(_k8s(context).delete_pvc), equal_to(names[:1]))
        assert_that(_deleted_names(_k8s(context).delete_secret), contains_inanyorder(*names))
        assert_that(_deleted_names(_k8s(context).delete_config_map), contains_inanyorder(*names))
        assert_that(context.injector.get(LiteLLMClient).block_key.call_count, equal_to(3))


def _start(context, agent=None):
    return _call(context, "post", f"{BASE}/{(agent or context.parent).id}/start")


def _created(mock_method):
    return {call.args[1].metadata.name: call.args[1] for call in mock_method.call_args_list}


def test_starting_a_parent_serves_its_bots_from_one_pod():
    with given([*_GIVEN, _parent_with_bots(1, 2)]) as context:
        response = _start(context)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        k8s = _k8s(context)
        names = [f"agent-{context.parent.id}", *[f"agent-{bot.id}" for bot in context.bots]]
        assert_that(list(_created(k8s.create_deployment)), equal_to(names[:1]))
        assert_that(list(_created(k8s.create_pvc)), equal_to(names[:1]))
        assert_that(list(_created(k8s.create_service)), equal_to(names[:1]))
        assert_that(list(_created(k8s.create_secret)), contains_inanyorder(*names))
        assert_that(list(_created(k8s.create_config_map)), contains_inanyorder(*names))
        pod = _created(k8s.create_deployment)[names[0]].spec.template.spec
        assert_that({v.name for v in pod.volumes} >= {f"bot-{bot.id}-secret" for bot in context.bots}, equal_to(True))
        env = {item.name: item.value for item in pod.containers[0].env}
        assert_that(env["GATEWAY_MULTIPLEX_PROFILES"], equal_to("1"))
        ports = [port.name for port in _created(k8s.create_service)[names[0]].spec.ports]
        assert_that("trg-1" in ports and "trg-2" in ports, equal_to(True))


def test_the_parent_ships_the_bot_manifest():
    with given([*_GIVEN, _parent_with_bots(1, 2)]) as context:
        _start(context)

        data = _created(_k8s(context).create_config_map)[f"agent-{context.parent.id}"].data
        manifest = json.loads(data["bots.json"])
        assert_that(
            manifest["bots"],
            equal_to([{"id": str(bot.id), "slot": bot.bot_slot} for bot in context.bots]),
        )
        assert_that("AAI_CONFIG" in manifest["passthrough"], equal_to(True))
        assert_that("bot-setup.py" in data, equal_to(True))


def test_the_parents_secret_has_placeholders_for_passthrough_names():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        _start(context)

        secret = _created(_k8s(context).create_secret)[f"agent-{context.parent.id}"].string_data
        assert_that(secret["AAI_CONFIG"], equal_to(""))


def test_a_bots_config_turns_off_its_api_server():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        _start(context)

        data = _created(_k8s(context).create_config_map)[f"agent-{context.bot.id}"].data
        config = yaml.safe_load(data["hermes-config.yaml"])
        assert_that(config["platforms"]["api_server"], equal_to({"enabled": False}))


def test_each_bot_gets_its_own_keys_and_keeps_its_litellm_key():
    with given([*_GIVEN, _parent_with_bots(1, 2)]) as context:
        _start(context)

        secrets = _created(_k8s(context).create_secret)
        keys = {name: secret.string_data["API_SERVER_KEY"] for name, secret in secrets.items()}
        ingest = {name: secret.string_data["INGEST_API_KEY"] for name, secret in secrets.items()}
        assert_that(len(set(keys.values())), equal_to(3))
        assert_that(len(set(ingest.values())), equal_to(3))
        for bot in context.bots:
            assert_that(secrets[f"agent-{bot.id}"].string_data["AGENT_ID"], equal_to(str(bot.id)))
            assert_that(_stored(context, bot.id).ingest_key_encrypted != "", equal_to(True))
        context.injector.get(LiteLLMClient).generate_key.assert_not_called()


def test_starting_mirrors_running_onto_the_bots():
    with given([*_GIVEN, _parent_with_bots(1, 2)]) as context:
        _start(context)

        for bot in context.bots:
            assert_that(_stored(context, bot.id).status, equal_to(AgentStatus.RUNNING))


def test_one_bad_bot_fails_alone_and_is_not_served():
    with given([*_GIVEN, _parent_with_bots(1, 2)]) as context:
        original = AgentService._assemble_agent
        bad = context.bots[0]

        def failing(self, agent, **fields):
            if agent.id == bad.id:
                raise RuntimeError("broken bot")
            return original(self, agent, **fields)

        with patch.object(AgentService, "_assemble_agent", failing):
            response = _start(context)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        k8s = _k8s(context)
        assert_that(_stored(context, bad.id).status, equal_to(AgentStatus.ERROR))
        assert_that(_stored(context, context.bots[1].id).status, equal_to(AgentStatus.RUNNING))
        data = _created(k8s.create_config_map)[f"agent-{context.parent.id}"].data
        assert_that(
            [entry["id"] for entry in json.loads(data["bots.json"])["bots"]],
            equal_to([str(context.bots[1].id)]),
        )
        assert_that(f"agent-{bad.id}" in _created(k8s.create_secret), equal_to(False))
        pod = _created(k8s.create_deployment)[f"agent-{context.parent.id}"].spec.template.spec
        assert_that(f"bot-{bad.id}-secret" in {v.name for v in pod.volumes}, equal_to(False))


def test_a_multi_line_value_refuses_a_parent_with_bots_naming_only_the_key():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        config = context.injector.get(AppConfig)
        config.agent_firecrawl_api_key = "line1\nline2"
        config.agent_firecrawl_base_url = "https://configured.firecrawl.example/v1"

        response = _start(context)

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT), response.text)
        assert_that(response.text, contains_string("FIRECRAWL_API_KEY"))
        assert_that("line1" in response.text, equal_to(False))
        assert_that(_k8s(context).create_deployment.called, equal_to(False))


def test_an_interpolated_value_refuses_a_parent_with_bots_naming_only_the_key():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        config = context.injector.get(AppConfig)
        config.agent_firecrawl_api_key = "fc-k3y${HOME}tail"
        config.agent_firecrawl_base_url = "https://configured.firecrawl.example/v1"

        response = _start(context)

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT), response.text)
        assert_that(response.text, contains_string("FIRECRAWL_API_KEY"))
        assert_that("fc-k3y" in response.text, equal_to(False))
        assert_that(_k8s(context).create_deployment.called, equal_to(False))


def test_an_interpolated_value_on_a_bot_fails_only_that_bot():
    with given([*_GIVEN, _parent_with_bots(1, 2)]) as context:
        bad = context.bots[0]
        context.postgres_delegate.save(
            CommunicationConnection(
                organization_id=bad.organization_id,
                agent_id=bad.id,
                platform_key="discord",
                display_name="Bot Discord",
                enabled=True,
                schema_version=1,
                settings={"allowed_user_ids": ["user-1"]},
                credentials_encrypted=encrypt_token(json.dumps({"bot_token": "bot${X}discord"}), TEST_ENCRYPTION_KEY),
            )
        )

        response = _start(context)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        assert_that(_stored(context, bad.id).status, equal_to(AgentStatus.ERROR))
        assert_that(_stored(context, context.bots[1].id).status, equal_to(AgentStatus.RUNNING))


def test_a_parent_without_bots_ships_no_manifest():
    with given([*_GIVEN, _parent_with_bots()]) as context:
        _start(context)

        data = _created(_k8s(context).create_config_map)[f"agent-{context.parent.id}"].data
        assert_that("bots.json" in data, equal_to(False))


def test_a_deleted_bot_is_cleaned_up_and_not_served():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        _call(context, "delete", f"{BASE}/{context.bot.id}")

        _start(context)

        k8s = _k8s(context)
        data = _created(k8s.create_config_map)[f"agent-{context.parent.id}"].data
        manifest = json.loads(data["bots.json"])
        assert_that(manifest["bots"], equal_to([]))
        assert_that(manifest["deleted_ids"], equal_to([str(context.bot.id)]))
        pod = _created(k8s.create_deployment)[f"agent-{context.parent.id}"].spec.template.spec
        assert_that("GATEWAY_MULTIPLEX_PROFILES" in {e.name for e in pod.containers[0].env}, equal_to(False))


def test_stopping_a_parent_stops_its_bots_and_removes_their_runtime_material():
    with given([*_GIVEN, _parent_with_bots(1, 2)]) as context:
        _start(context)
        _call(context, "delete", f"{BASE}/{context.bots[1].id}")
        k8s = _k8s(context)
        k8s.delete_secret.reset_mock()
        k8s.delete_config_map.reset_mock()

        response = _call(context, "post", f"{BASE}/{context.parent.id}/stop")

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        stopped = _stored(context, context.bots[0].id)
        assert_that((stopped.status, stopped.running_model), equal_to((AgentStatus.STOPPED, "")))
        names = [f"agent-{context.parent.id}", *[f"agent-{bot.id}" for bot in context.bots]]
        assert_that(_deleted_names(k8s.delete_secret), contains_inanyorder(*names))
        assert_that(_deleted_names(k8s.delete_config_map), contains_inanyorder(*names))


def test_a_running_bot_reports_no_update_or_pending_size():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        _start(context)
        stored = _stored(context, context.bot.id)
        stored.running_runtime_image = "runtime:old"
        context.injector.get(AgentRepository).save(stored)

        body = _call(context, "get", f"{BASE}/{context.bot.id}").json()

        assert_that((body["update_available"], body["pending_size"]), equal_to((False, False)))


def test_a_cluster_failure_on_one_bot_fails_only_that_bot():
    with given([*_GIVEN, _parent_with_bots(1, 2)]) as context:
        k8s = _k8s(context)
        bad = context.bots[0]

        def create_secret(namespace, secret):
            if secret.metadata.name == f"agent-{bad.id}":
                raise RuntimeError("cluster said no")

        k8s.create_secret.side_effect = create_secret

        response = _start(context)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        assert_that(_stored(context, bad.id).status, equal_to(AgentStatus.ERROR))
        assert_that(_stored(context, context.bots[1].id).status, equal_to(AgentStatus.RUNNING))
        assert_that(_stored(context, context.parent.id).status, equal_to(AgentStatus.RUNNING))


def test_a_bot_whose_key_models_cannot_be_set_fails_only_that_bot():
    with given([*_GIVEN, _parent_with_bots(1, 2)]) as context:
        bad = context.bots[0]
        bad.model = UNSYNCABLE_MODEL
        context.injector.get(AgentRepository).save(bad)

        def set_key_models(key, models):
            if "openrouter/contract/unsyncable" in models:
                raise LiteLLMError("LiteLLM is down")
            return True

        context.injector.get(LiteLLMClient).set_key_models.side_effect = set_key_models

        response = _start(context)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        assert_that(_stored(context, bad.id).status, equal_to(AgentStatus.ERROR))
        assert_that(_stored(context, context.bots[1].id).status, equal_to(AgentStatus.RUNNING))
        assert_that(_stored(context, context.parent.id).status, equal_to(AgentStatus.RUNNING))


def test_a_sweep_during_a_start_does_not_take_a_bots_started_model_off_its_key():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        bot = _stored(context, context.bot.id)
        bot.litellm_key_encrypted = encrypt_token(BOT_KEY, TEST_ENCRYPTION_KEY)
        context.injector.get(AgentRepository).save(bot)
        litellm = context.injector.get(LiteLLMClient)

        def create_deployment(*_):
            with Session(context.postgres_delegate.engine) as session:
                session.add(
                    OrganizationAgentSettings(
                        organization_id=context.organization.id, default_model=ORGANIZATION_DEFAULT
                    )
                )
                session.commit()
            context.injector.get(AgentKeyModelService).sync_by_id(bot.id)

        _k8s(context).create_deployment.side_effect = create_deployment

        response = _start(context)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        bot_lists = [c.args[1] for c in litellm.set_key_models.call_args_list if c.args[0] == BOT_KEY]
        assert_that(bot_lists[-1], has_items("openrouter/gpt-5-mini", "openrouter/qwen/qwen3.6-plus"))


def test_a_bot_whose_key_cannot_be_set_again_once_saved_still_runs():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        bot = _stored(context, context.bot.id)
        bot.litellm_key_encrypted = encrypt_token(BOT_KEY, TEST_ENCRYPTION_KEY)
        context.injector.get(AgentRepository).save(bot)
        bot_syncs: list[str] = []

        def set_key_models(key, models):
            if key == BOT_KEY:
                bot_syncs.append(key)
                if len(bot_syncs) > 1:
                    raise LiteLLMError("LiteLLM is down")
            return True

        context.injector.get(LiteLLMClient).set_key_models.side_effect = set_key_models

        response = _start(context)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        assert_that(len(bot_syncs), equal_to(2))
        assert_that(_stored(context, bot.id).status, equal_to(AgentStatus.RUNNING))
        assert_that(_stored(context, context.parent.id).status, equal_to(AgentStatus.RUNNING))


def _last_secret_call(k8s, name):
    calls = [
        call_name
        for call_name, args, _ in k8s.method_calls
        if (call_name == "create_secret" and args[1].metadata.name == name)
        or (call_name == "delete_secret" and args[0] == name)
    ]
    return calls[-1]


def test_a_parent_that_fails_to_start_fails_its_bots_and_revokes_their_keys():
    with given([*_GIVEN, _parent_with_bots(1, 2)]) as context:
        k8s = _k8s(context)
        k8s.create_deployment.side_effect = RuntimeError("cluster said no")
        gateway = context.injector.get(AgentService).credential_gateway

        with patch.object(gateway, "revoke_for_agent", wraps=gateway.revoke_for_agent) as revoke:
            response = _start(context)

        assert_that(response.status_code, equal_to(status.HTTP_500_INTERNAL_SERVER_ERROR), response.text)
        parent = _stored(context, context.parent.id)
        assert_that(parent.status, equal_to(AgentStatus.ERROR))
        for bot in context.bots:
            stored = _stored(context, bot.id)
            assert_that(
                (stored.status, stored.last_error_code),
                equal_to((AgentStatus.ERROR, parent.last_error_code)),
            )
            assert_that(_last_secret_call(k8s, f"agent-{bot.id}"), equal_to("delete_secret"))
        assert_that(
            {call.args[0] for call in revoke.call_args_list},
            equal_to({context.parent.id, *[bot.id for bot in context.bots]}),
        )


def test_a_bot_failing_alone_leaves_the_other_bots_running():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        context.injector.get(AgentService)._record_provisioning_failure(
            _stored(context, context.bot.id), RuntimeError("Agent runtime exited")
        )

        assert_that(_stored(context, context.parent.id).status, equal_to(AgentStatus.STOPPED))


def test_a_parents_stale_workload_goes_before_any_bot_is_assembled():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        service = context.injector.get(AgentService)
        order = []
        _k8s(context).delete_deployment.side_effect = lambda name, ns: order.append(name)
        assemble = service._assemble_agent

        def recording(agent, **kwargs):
            order.append(f"assemble-{agent.id}")
            return assemble(agent, **kwargs)

        with patch.object(service, "_assemble_agent", side_effect=recording):
            response = _start(context)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        assert_that(
            order.index(f"agent-{context.parent.id}") < order.index(f"assemble-{context.bot.id}"),
            equal_to(True),
        )


def test_starting_a_running_parent_is_refused_and_removes_nothing():
    with given([*_GIVEN, _parent_with_bots(1, status=AgentStatus.RUNNING)]) as context:
        response = _start(context)

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT), response.text)
        assert_that(_k8s(context).delete_deployment.called, equal_to(False))
        assert_that(_stored(context, context.bot.id).status, equal_to(AgentStatus.RUNNING))


def _hold(context, agent):
    repository = context.injector.get(AgentRepository)
    stored = repository.get_by_id(agent.id)
    stored.suspend(SuspensionReason.TIER, datetime.now(UTC))
    repository.save(stored)


def _served(context):
    data = _created(_k8s(context).create_config_map)[f"agent-{context.parent.id}"].data
    return [entry["id"] for entry in json.loads(data["bots.json"])["bots"]]


def test_a_held_bot_is_not_served_at_its_parents_start():
    with given([*_GIVEN, _parent_with_bots(1, 2)]) as context:
        held, kept = context.bots
        _hold(context, held)

        response = _start(context)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        assert_that(_served(context), equal_to([str(kept.id)]))
        assert_that(f"agent-{held.id}" in _created(_k8s(context).create_secret), equal_to(False))
        assert_that(_stored(context, held.id).status, equal_to(AgentStatus.STOPPED))
        assert_that(_stored(context, kept.id).status, equal_to(AgentStatus.RUNNING))


def test_holding_a_running_bot_restarts_its_parent_without_it():
    with given([*_GIVEN, _parent_with_bots(1, 2)]) as context:
        held, kept = context.bots
        _start(context)
        _hold(context, held)
        _k8s(context).reset_mock()

        context.injector.get(AgentService).stop_suspended(held.id, _SYSTEM)

        assert_that(list(_created(_k8s(context).create_deployment)), equal_to([f"agent-{context.parent.id}"]))
        assert_that(_served(context), equal_to([str(kept.id)]))
        assert_that(_stored(context, held.id).status, equal_to(AgentStatus.STOPPED))
        assert_that(_stored(context, context.parent.id).status, equal_to(AgentStatus.RUNNING))


def test_a_held_bot_under_a_stopped_parent_is_only_marked_stopped():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        stale = _stored(context, context.bot.id)
        stale.status = AgentStatus.RUNNING
        context.injector.get(AgentRepository).save(stale)
        _hold(context, context.bot)

        context.injector.get(AgentService).stop_suspended(context.bot.id, _SYSTEM)

        assert_that(_stored(context, context.bot.id).status, equal_to(AgentStatus.STOPPED))
        assert_that(_k8s(context).create_deployment.called, equal_to(False))


def test_a_bots_held_connection_restarts_its_parent_and_never_gives_the_bot_a_pod():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        _start(context)
        _k8s(context).reset_mock()

        context.injector.get(AgentService).restart_to_apply(context.bot.id, _SYSTEM)

        k8s = _k8s(context)
        assert_that(list(_created(k8s.create_deployment)), equal_to([f"agent-{context.parent.id}"]))
        assert_that(list(_created(k8s.create_service)), equal_to([f"agent-{context.parent.id}"]))
        assert_that(list(_created(k8s.create_pvc)), equal_to([f"agent-{context.parent.id}"]))
        assert_that(_stored(context, context.bot.id).status, equal_to(AgentStatus.RUNNING))


def test_a_bots_connection_held_during_its_parents_start_counts_for_the_parent():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        before = datetime.now(UTC)
        _connect(context, context.bot, "slack")
        repository = context.injector.get(AgentRepository)
        assert_that(repository.native_connection_suspended_since(context.parent.id, before), equal_to(False))
        with Session(context.postgres_delegate.engine) as session:
            connection = session.exec(
                select(CommunicationConnection).where(CommunicationConnection.agent_id == context.bot.id)
            ).one()
            connection.suspend(SuspensionReason.TIER, datetime.now(UTC))
            session.add(connection)
            session.commit()

        assert_that(repository.native_connection_suspended_since(context.parent.id, before), equal_to(True))


def _anthropic_closed_to_the_organization(context):
    with Session(context.postgres_delegate.engine) as session:
        connection = LlmProviderConnection(
            slug="anthropic",
            name="Anthropic",
            provider_type=ProviderType.ANTHROPIC,
            organization_access=OrganizationAccess.NONE,
        )
        session.add(connection)
        session.flush()
        session.add(
            LlmProviderModel(
                connection_id=connection.id,
                model_id=CLOSED_MODEL_ID,
                input_cost_per_token=Decimal("0.000003"),
                output_cost_per_token=Decimal("0.000015"),
                cache_read_input_token_cost=Decimal(0),
                cache_creation_input_token_cost=Decimal(0),
                price_source=PriceSource.MANUAL,
            )
        )
        organization = session.get_one(Organization, context.organization.id)
        organization.allowed_models = ["openrouter/*", f"anthropic/{CLOSED_MODEL_ID}"]
        session.add(organization)
        session.commit()


def test_a_bot_whose_provider_is_closed_fails_with_why_and_its_parent_runs():
    with given([*_GIVEN, _parent_with_bots(1, 2), _anthropic_closed_to_the_organization]) as context:
        closed, kept = context.bots
        closed.model = CLOSED_MODEL
        context.injector.get(AgentRepository).save(closed)

        response = _start(context)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        stored = _stored(context, closed.id)
        assert_that(
            (stored.status, stored.last_error_code, stored.last_error),
            equal_to(
                (
                    AgentStatus.ERROR,
                    "MODEL_UNAVAILABLE",
                    MODEL_UNAVAILABLE_SUMMARY,
                )
            ),
        )
        assert_that(_stored(context, kept.id).status, equal_to(AgentStatus.RUNNING))
        assert_that(_stored(context, context.parent.id).status, equal_to(AgentStatus.RUNNING))


def _connect(context, agent, platform):
    context.postgres_delegate.save(
        CommunicationConnection(
            organization_id=agent.organization_id,
            agent_id=agent.id,
            platform_key=platform,
            display_name=platform,
            enabled=True,
            schema_version=1,
            settings={},
            credentials_encrypted="",
        )
    )


def _new_connection(context, agent, platform="slack"):
    return _call(context, "post", f"{BASE}/{agent.id}/connections", {**_slack_payload(), "platform_key": platform})


@pytest.mark.parametrize("platform", ["teams", "agentbarn_telegram"])
def test_a_bot_cannot_use_a_platform_bots_do_not_support(platform):
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        response = _new_connection(context, context.bot, platform)

        assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST), response.text)
        assert_that(response.json()["detail"], contains_string("Bot"))


def test_a_bot_can_connect_discord():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        response = _call(context, "post", f"{BASE}/{context.bot.id}/connections", _discord_payload())

        assert_that(response.status_code, equal_to(status.HTTP_201_CREATED), response.text)


def test_a_bot_and_its_parent_can_share_discord():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        _connect(context, context.parent, "discord")

        response = _call(context, "post", f"{BASE}/{context.bot.id}/connections", _discord_payload())

        assert_that(response.status_code, equal_to(status.HTTP_201_CREATED), response.text)


def test_a_bots_discord_connection_reaches_its_secret_and_config():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        context.postgres_delegate.save(
            CommunicationConnection(
                organization_id=context.bot.organization_id,
                agent_id=context.bot.id,
                platform_key="discord",
                display_name="Bot Discord",
                enabled=True,
                schema_version=1,
                settings={"allowed_user_ids": ["user-1"], "require_mention": False},
                credentials_encrypted=encrypt_token(json.dumps({"bot_token": "bot-discord"}), TEST_ENCRYPTION_KEY),
            )
        )

        _start(context)

        secret = _created(_k8s(context).create_secret)[f"agent-{context.bot.id}"].string_data
        assert_that(secret["DISCORD_BOT_TOKEN"], equal_to("bot-discord"))
        assert_that(secret["DISCORD_ALLOWED_USERS"], equal_to("user-1"))
        data = _created(_k8s(context).create_config_map)[f"agent-{context.bot.id}"].data
        config = yaml.safe_load(data["hermes-config.yaml"])
        assert_that(
            config["platforms"]["discord"]["extra"],
            equal_to({"require_mention": False, "thread_require_mention": False, "free_response_channels": []}),
        )


def test_a_bots_slack_bot_access_reaches_its_own_secret_and_config():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        context.postgres_delegate.save(
            CommunicationConnection(
                organization_id=context.bot.organization_id,
                agent_id=context.bot.id,
                platform_key="slack",
                display_name="Bot Slack",
                enabled=True,
                schema_version=3,
                settings={"group_policy": "open", "bot_policy": "allowlist", "allowed_bot_ids": ["U0THEO"]},
                credentials_encrypted=encrypt_token(
                    json.dumps({"bot_token": "xoxb-bot", "app_token": "xapp-bot"}), TEST_ENCRYPTION_KEY
                ),
            )
        )

        _start(context)

        secrets = _created(_k8s(context).create_secret)
        bot_secret = secrets[f"agent-{context.bot.id}"].string_data
        assert_that(bot_secret["AGENTBARN_SLACK_BOT_POLICY"], equal_to("allowlist"))
        assert_that(bot_secret["AGENTBARN_SLACK_ALLOWED_BOTS"], equal_to("U0THEO"))
        assert_that("AGENTBARN_SLACK_BOT_POLICY" in secrets[f"agent-{context.parent.id}"].string_data, equal_to(False))
        data = _created(_k8s(context).create_config_map)[f"agent-{context.bot.id}"].data
        config = yaml.safe_load(data["hermes-config.yaml"])
        assert_that(config["platforms"]["slack"]["extra"]["allow_bots"], equal_to("mentions"))


def test_a_bot_can_connect_a_platform_its_parent_is_not_on():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        response = _new_connection(context, context.bot)

        assert_that(response.status_code, equal_to(status.HTTP_201_CREATED), response.text)


def test_a_bot_can_share_a_platform_with_its_parent():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        _connect(context, context.parent, "slack")

        response = _new_connection(context, context.bot)

        assert_that(response.status_code, equal_to(status.HTTP_201_CREATED), response.text)


def test_a_parent_can_share_a_platform_with_its_bot():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        _connect(context, context.bot, "slack")

        response = _new_connection(context, context.parent)

        assert_that(response.status_code, equal_to(status.HTTP_201_CREATED), response.text)


def test_a_parent_cannot_use_agentbarn_telegram_alongside_a_bots_telegram():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        _connect(context, context.bot, "telegram")

        response = _new_connection(context, context.parent, "agentbarn_telegram")

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT), response.text)


def test_a_bot_cannot_use_telegram_alongside_its_parents_agentbarn_telegram():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        _connect(context, context.parent, "agentbarn_telegram")

        response = _new_connection(context, context.bot, "telegram")

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT), response.text)


def test_two_bots_can_use_the_same_platform():
    with given([*_GIVEN, _parent_with_bots(1, 2)]) as context:
        _connect(context, context.bots[0], "slack")

        response = _new_connection(context, context.bots[1])

        assert_that(response.status_code, equal_to(status.HTTP_201_CREATED), response.text)


def test_a_retired_connection_does_not_count():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        _connect(context, context.parent, "agentbarn_telegram")
        with context.postgres_delegate.engine.begin() as connection:
            connection.exec_driver_sql(
                "UPDATE communication_connection SET retired_at = now() WHERE agent_id = %s",
                (str(context.parent.id),),
            )

        response = _new_connection(context, context.bot, "telegram")

        assert_that(response.status_code, is_not(equal_to(status.HTTP_409_CONFLICT)), response.text)


def _update(context, agent, **fields):
    return _call(context, "patch", f"{BASE}/{agent.id}", fields)


def _set_parent_approval(context, mode):
    context.parent.approval_mode = mode
    context.injector.get(AgentRepository).save(context.parent)


def test_a_manual_bot_needs_a_manual_parent():
    with given([*_GIVEN, there_is_a_template(), _parent_with_bots()]) as context:
        response = _create_bot(context, context.parent, approval_mode="manual")

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT), response.text)


def test_a_manual_parent_needs_manual_bots():
    with given([*_GIVEN, there_is_a_template(), _parent_with_bots()]) as context:
        _set_parent_approval(context, CommandApprovalMode.MANUAL)

        refused = _create_bot(context, context.parent)
        allowed = _create_bot(context, context.parent, approval_mode="manual")

        assert_that(refused.status_code, equal_to(status.HTTP_409_CONFLICT), refused.text)
        assert_that(allowed.status_code, equal_to(status.HTTP_201_CREATED), allowed.text)


def test_each_openclaw_bot_has_its_own_approval_mode():
    with given([*_GIVEN, there_is_a_template(), _openclaw_parent_with_bots(1, 2)]) as context:
        created = _create_bot(context, context.parent, approval_mode="manual")
        changed = _update(context, context.bots[0], approval_mode="off")

        assert_that(created.status_code, equal_to(status.HTTP_201_CREATED), created.text)
        assert_that(changed.status_code, equal_to(status.HTTP_200_OK), changed.text)
        assert_that(_stored(context, created.json()["id"]).approval_mode, equal_to(CommandApprovalMode.MANUAL))
        assert_that(_stored(context, context.bots[0].id).approval_mode, equal_to(CommandApprovalMode.OFF))


def test_an_openclaw_parents_approval_mode_is_not_copied_to_its_bots():
    with given([*_GIVEN, _openclaw_parent_with_bots(1)]) as context:
        response = _update(context, context.parent, approval_mode="manual")

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        assert_that(_stored(context, context.bot.id).approval_mode, equal_to(CommandApprovalMode.AUTO))


def test_a_bot_cannot_cross_the_manual_line_alone():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        response = _update(context, context.bot, approval_mode="manual")

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT), response.text)


def test_a_bot_can_change_between_non_manual_modes():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        response = _update(context, context.bot, approval_mode="off")

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)


def test_turning_manual_on_for_a_parent_turns_it_on_for_its_bots():
    with given([*_GIVEN, _parent_with_bots(1, 2)]) as context:
        response = _update(context, context.parent, approval_mode="manual")

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        for bot in context.bots:
            assert_that(_stored(context, bot.id).approval_mode, equal_to(CommandApprovalMode.MANUAL))


def test_turning_manual_off_for_a_parent_turns_it_off_for_its_bots():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        _set_parent_approval(context, CommandApprovalMode.MANUAL)
        context.bot.approval_mode = CommandApprovalMode.MANUAL
        context.injector.get(AgentRepository).save(context.bot)

        _update(context, context.parent, approval_mode="auto")

        assert_that(_stored(context, context.bot.id).approval_mode, equal_to(CommandApprovalMode.AUTO))


def test_a_bots_turn_limit_is_read_only():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        response = _update(context, context.bot, max_turns=7)

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT), response.text)


def test_a_parents_turn_limit_reaches_its_bots():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        response = _update(context, context.parent, max_turns=33)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        assert_that(_stored(context, context.bot.id).max_turns, equal_to(33))


def test_a_save_and_restart_is_refused_on_a_bot():
    with given([*_GIVEN, _parent_with_bots(1, status=AgentStatus.RUNNING)]) as context:
        response = _update(context, context.bot, restart=True)

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT), response.text)
        _k8s(context).create_deployment.assert_not_called()
        _k8s(context).delete_secret.assert_not_called()


def _select_template(context, agent, **fields):
    stored = _stored(context, agent.id)
    pinned = context.injector.get(TemplateRepository).get_pinned_template(stored)
    return _call(
        context,
        "post",
        f"{BASE}/{agent.id}/configuration/select",
        {
            "selection_type": "organization",
            "template_key": pinned.template_key,
            "template_version": pinned.version,
            "expected_agent_updated_at": stored.updated_at.isoformat(),
            **fields,
        },
    )


def test_selecting_a_template_cannot_change_a_bots_turn_limit():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        response = _select_template(context, context.bot, max_turns=7)

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT), response.text)
        assert_that(_stored(context, context.bot.id).max_turns, equal_to(None))


def test_selecting_a_template_cannot_take_a_bot_across_the_manual_line():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        response = _select_template(context, context.bot, approval_mode="manual")

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT), response.text)
        assert_that(_stored(context, context.bot.id).approval_mode, is_not(equal_to(CommandApprovalMode.MANUAL)))


def test_selecting_a_template_without_those_settings_still_works_on_a_bot():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        response = _select_template(context, context.bot)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)


def test_settings_from_a_parents_template_selection_reach_its_bots():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        response = _select_template(context, context.parent, max_turns=44, approval_mode="manual")

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        bot = _stored(context, context.bot.id)
        assert_that(bot.max_turns, equal_to(44))
        assert_that(bot.approval_mode, equal_to(CommandApprovalMode.MANUAL))


def test_a_bots_google_state_is_its_own_and_its_shim_is_shared():
    with given([*_GIVEN, _parent_with_bots(1)]) as context:
        service = context.injector.get(AgentService)
        with patch("api.domains.agents.service.RuntimeContext", wraps=RuntimeContext) as runtime_context:
            service._assemble_agent(context.bot, preflight=True)

        args = runtime_context.call_args
        assert_that(args.args[1], equal_to(f"/opt/data/profiles/{context.bot.id}"))
        assert_that(args.kwargs["gog_shim_home_dir"], equal_to("/home/hermes"))


def test_an_openclaw_bots_integration_files_live_in_its_own_home():
    with given([*_GIVEN, _openclaw_parent_with_bots(1)]) as context:
        service = context.injector.get(AgentService)
        with patch("api.domains.agents.service.RuntimeContext", wraps=RuntimeContext) as runtime_context:
            service._assemble_agent(context.bot, preflight=True)

        args = runtime_context.call_args
        home = f"/home/node/.openclaw/bots/{context.bot.id}"
        assert_that(
            (args.args[0], args.args[1], args.kwargs["gog_shim_home_dir"], args.kwargs["store_dir"]),
            equal_to((home, home, "/home/node", f"{home}/aai-cli")),
        )


def _bot_health(context, healthz):
    _k8s(context).fetch_agent_healthz.return_value = healthz
    return _call(context, "get", f"{BASE}/{context.bot.id}/healthz").json()


def test_a_bot_the_pod_is_serving_reports_the_pods_health():
    with given([*_GIVEN, _parent_with_bots(1, status=AgentStatus.RUNNING)]) as context:
        body = _bot_health(context, {"status": "ok", "served_bots": [str(context.bot.id)]})

        assert_that(body["status"], equal_to("ok"))


def test_a_bot_the_pod_is_not_serving_reports_an_error():
    with given([*_GIVEN, _parent_with_bots(1, status=AgentStatus.RUNNING)]) as context:
        body = _bot_health(context, {"status": "ok", "served_bots": []})

        assert_that(body["status"], equal_to("error"))
        assert_that(
            body["reason"],
            equal_to(
                "This Bot couldn't start. Try restarting its Parent Agent. "
                "If the error comes back, contact support with the Bot and Parent Agent names."
            ),
        )


def test_a_bot_is_initializing_until_the_pod_has_a_served_list():
    with given([*_GIVEN, _parent_with_bots(1, status=AgentStatus.RUNNING)]) as context:
        body = _bot_health(context, {"status": "starting"})

        assert_that(body["status"], equal_to("initializing"))


def test_a_bot_reports_its_parents_pod_going_down():
    with given([*_GIVEN, _parent_with_bots(1, status=AgentStatus.RUNNING)]) as context:
        _k8s(context).get_pod_readiness.return_value = ("crashed", "OOMKilled")

        body = _call(context, "get", f"{BASE}/{context.bot.id}/healthz").json()

        assert_that(body["status"], equal_to("crashed"))


def test_a_parents_health_ignores_the_served_list():
    with given([*_GIVEN, _parent_with_bots(1, status=AgentStatus.RUNNING)]) as context:
        _k8s(context).fetch_agent_healthz.return_value = {"status": "ok", "served_bots": []}

        body = _call(context, "get", f"{BASE}/{context.parent.id}/healthz").json()

        assert_that(body["status"], equal_to("ok"))


def _overlay(context, agent):
    data = _created(_k8s(context).create_config_map)[f"agent-{agent.id}"].data
    return json.loads(data["openclaw-config-overlay.json"])


def _discord(agent, token):
    return CommunicationConnection(
        organization_id=agent.organization_id,
        agent_id=agent.id,
        platform_key="discord",
        display_name="Discord",
        enabled=True,
        schema_version=1,
        settings={"allowed_user_ids": ["user-1"]},
        credentials_encrypted=encrypt_token(json.dumps({"bot_token": token}), TEST_ENCRYPTION_KEY),
    )


def test_starting_an_openclaw_parent_serves_its_bots_from_one_pod():
    with given([*_GIVEN, _openclaw_parent_with_bots(1, 2)]) as context:
        response = _start(context)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        k8s = _k8s(context)
        names = [f"agent-{context.parent.id}", *[f"agent-{bot.id}" for bot in context.bots]]
        assert_that(list(_created(k8s.create_deployment)), equal_to(names[:1]))
        assert_that(list(_created(k8s.create_pvc)), equal_to(names[:1]))
        assert_that(list(_created(k8s.create_secret)), contains_inanyorder(*names))
        assert_that(list(_created(k8s.create_config_map)), contains_inanyorder(*names))
        pod = _created(k8s.create_deployment)[names[0]].spec.template.spec
        volumes = {volume.name for volume in pod.volumes}
        for bot in context.bots:
            assert_that({f"bot-{bot.id}-secret", f"bot-{bot.id}-config"} <= volumes, equal_to(True))
        ports = [port.name for port in _created(k8s.create_service)[names[0]].spec.ports]
        assert_that("trg-1" in ports and "trg-2" in ports, equal_to(True))
        for bot in context.bots:
            assert_that(_stored(context, bot.id).status, equal_to(AgentStatus.RUNNING))


def test_an_openclaw_parent_with_bots_runs_them_as_agents_of_its_gateway():
    with given([*_GIVEN, _openclaw_parent_with_bots(1, 2)]) as context:
        _start(context)

        overlay = _overlay(context, context.parent)
        assert_that(list(overlay["agents"]["entries"]), equal_to(["main", *[str(bot.id) for bot in context.bots]]))
        secret = _created(_k8s(context).create_secret)[f"agent-{context.parent.id}"].string_data
        assert_that(
            (secret["RUNTIME_MODEL"], secret["RUNTIME_SESSION_PREFIX"]), equal_to(("openclaw/main", "agent:main:"))
        )
        names = overlay["plugins"]["entries"]["agentbarn-bot-env"]["config"]["parentNames"]
        assert_that(names, equal_to(sorted(secret)))


@pytest.mark.parametrize("reads_images", ["parent", "bot"])
def test_an_openclaw_parent_and_its_bot_each_get_images_by_their_own_model(reads_images):
    models = {"parent": "contract/parent-model", "bot": "contract/bot-model"}
    catalogue = [
        {"id": model_id, "input_modalities": ["text", "image"] if owner == reads_images else ["text"]}
        for owner, model_id in models.items()
    ]
    with given([*_GIVEN, _openclaw_parent_with_bots(1)]) as context:
        for owner, agent in (("parent", context.parent), ("bot", context.bot)):
            agent.model = f"litellm/openrouter/{models[owner]}"
            context.injector.get(AgentRepository).save(agent)

        with patch.object(context.injector.get(OpenRouterClient), "list_models", return_value=catalogue):
            response = _start(context)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        providers = _overlay(context, context.parent)["models"]["providers"]
        inputs = {model["id"]: model["input"] for provider in providers.values() for model in provider["models"]}
        expected = {
            f"openrouter/{model_id}": ["text", "image"] if owner == reads_images else ["text"]
            for owner, model_id in models.items()
        }
        assert_that(inputs, equal_to(expected))


def test_an_openclaw_parent_ships_the_bot_manifest_and_boot_scripts():
    with given([*_GIVEN, _openclaw_parent_with_bots(1, 2)]) as context:
        _start(context)

        data = _created(_k8s(context).create_config_map)[f"agent-{context.parent.id}"].data
        expected = {"bots": [{"id": str(bot.id), "slot": bot.bot_slot} for bot in context.bots], "deleted_ids": []}
        assert_that(json.loads(data["bots.json"]), equal_to(expected))
        for name in ("bot-setup.py", "bot-run.py", "agentbarn-bot-env-index.js"):
            assert_that(name in data, equal_to(True))
        secret = _created(_k8s(context).create_secret)[f"agent-{context.parent.id}"].string_data
        assert_that("AAI_CONFIG" in secret, equal_to(False))


def test_each_openclaw_bot_gets_its_own_secret_and_config_map():
    with given([*_GIVEN, _openclaw_parent_with_bots(1, 2)]) as context:
        _start(context)

        secrets = _created(_k8s(context).create_secret)
        config_maps = _created(_k8s(context).create_config_map)
        assert_that(len({secret.string_data["INGEST_API_KEY"] for secret in secrets.values()}), equal_to(3))
        for bot in context.bots:
            bot_secret = secrets[f"agent-{bot.id}"].string_data
            assert_that(bot_secret["AGENT_ID"], equal_to(str(bot.id)))
            assert_that(bot_secret["LITELLM_API_KEY"] != "", equal_to(True))
            assert_that("AGENTS.md" in config_maps[f"agent-{bot.id}"].data, equal_to(True))


def test_an_openclaw_bots_platform_becomes_its_own_account_on_the_parents_gateway():
    with given([*_GIVEN, _openclaw_parent_with_bots(1)]) as context:
        context.postgres_delegate.save(_discord(context.bot, "bot-discord"))

        _start(context)

        discord = _overlay(context, context.parent)["channels"]["discord"]
        assert_that(list(discord["accounts"]), equal_to([str(context.bot.id)]))
        assert_that(
            discord["accounts"][str(context.bot.id)]["token"],
            equal_to({"source": "file", "provider": "bot1", "id": "/DISCORD_BOT_TOKEN"}),
        )
        secrets = _created(_k8s(context).create_secret)
        assert_that(secrets[f"agent-{context.bot.id}"].string_data["DISCORD_BOT_TOKEN"], equal_to("bot-discord"))
        parent_secret = secrets[f"agent-{context.parent.id}"].string_data
        assert_that(parent_secret["AGENTBARN_NATIVE_CHANNELS"], equal_to("discord"))
        assert_that("DISCORD_BOT_TOKEN" in parent_secret, equal_to(False))


def test_one_bad_openclaw_bot_fails_alone_and_is_left_out_of_the_gateway():
    with given([*_GIVEN, _openclaw_parent_with_bots(1, 2)]) as context:
        original = AgentService._assemble_agent
        bad = context.bots[0]

        def failing(self, agent, **fields):
            if agent.id == bad.id:
                raise RuntimeError("broken bot")
            return original(self, agent, **fields)

        with patch.object(AgentService, "_assemble_agent", failing):
            response = _start(context)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        assert_that(_stored(context, bad.id).status, equal_to(AgentStatus.ERROR))
        assert_that(_stored(context, context.bots[1].id).status, equal_to(AgentStatus.RUNNING))
        entries = _overlay(context, context.parent)["agents"]["entries"]
        assert_that(list(entries), equal_to(["main", str(context.bots[1].id)]))
        pod = _created(_k8s(context).create_deployment)[f"agent-{context.parent.id}"].spec.template.spec
        assert_that(f"bot-{bad.id}-secret" in {volume.name for volume in pod.volumes}, equal_to(False))


def test_an_openclaw_parent_that_fails_to_start_fails_its_bots():
    with given([*_GIVEN, _openclaw_parent_with_bots(1, 2)]) as context:
        k8s = _k8s(context)
        k8s.create_deployment.side_effect = RuntimeError("cluster said no")

        response = _start(context)

        assert_that(response.status_code, equal_to(status.HTTP_500_INTERNAL_SERVER_ERROR), response.text)
        assert_that(_stored(context, context.parent.id).status, equal_to(AgentStatus.ERROR))
        for bot in context.bots:
            assert_that(_stored(context, bot.id).status, equal_to(AgentStatus.ERROR))
            assert_that(_last_secret_call(k8s, f"agent-{bot.id}"), equal_to("delete_secret"))


def test_a_held_openclaw_bot_is_left_out_of_the_gateway():
    with given([*_GIVEN, _openclaw_parent_with_bots(1, 2)]) as context:
        held, kept = context.bots
        _hold(context, held)

        response = _start(context)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        entries = _overlay(context, context.parent)["agents"]["entries"]
        assert_that(list(entries), equal_to(["main", str(kept.id)]))
        assert_that(f"agent-{held.id}" in _created(_k8s(context).create_secret), equal_to(False))
        assert_that(_stored(context, held.id).status, equal_to(AgentStatus.STOPPED))


def test_an_openclaw_parent_with_bots_accepts_a_multi_line_value():
    with given([*_GIVEN, _openclaw_parent_with_bots(1)]) as context:
        config = context.injector.get(AppConfig)
        config.agent_firecrawl_api_key = "line1\nline2"
        config.agent_firecrawl_base_url = "https://configured.firecrawl.example/v1"

        response = _start(context)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)


def test_an_openclaw_parent_without_bots_keeps_its_single_agent_pod():
    with given([*_GIVEN, _openclaw_parent_with_bots()]) as context:
        _start(context)

        data = _created(_k8s(context).create_config_map)[f"agent-{context.parent.id}"].data
        assert_that("bots.json" in data, equal_to(False))
        assert_that("ownership" in json.loads(data["openclaw-config-overlay.json"])["agents"], equal_to(False))
        secret = _created(_k8s(context).create_secret)[f"agent-{context.parent.id}"].string_data
        assert_that(secret["RUNTIME_MODEL"], equal_to("openclaw/default"))
        assert_that("RUNTIME_SESSION_PREFIX" in secret, equal_to(False))


def test_an_openclaw_parent_whose_last_bot_was_deleted_returns_to_one_agent():
    with given([*_GIVEN, _openclaw_parent_with_bots(1)]) as context:
        _call(context, "delete", f"{BASE}/{context.bot.id}")

        _start(context)

        data = _created(_k8s(context).create_config_map)[f"agent-{context.parent.id}"].data
        assert_that(json.loads(data["bots.json"]), equal_to({"bots": [], "deleted_ids": [str(context.bot.id)]}))
        assert_that("entries" in json.loads(data["openclaw-config-overlay.json"])["agents"], equal_to(False))
        secret = _created(_k8s(context).create_secret)[f"agent-{context.parent.id}"].string_data
        assert_that(secret["RUNTIME_MODEL"], equal_to("openclaw/default"))


def test_stopping_an_openclaw_parent_stops_its_bots_and_removes_their_runtime_material():
    with given([*_GIVEN, _openclaw_parent_with_bots(1, 2)]) as context:
        _start(context)
        k8s = _k8s(context)
        k8s.delete_secret.reset_mock()
        k8s.delete_config_map.reset_mock()

        response = _call(context, "post", f"{BASE}/{context.parent.id}/stop")

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        for bot in context.bots:
            assert_that(_stored(context, bot.id).status, equal_to(AgentStatus.STOPPED))
        names = [f"agent-{context.parent.id}", *[f"agent-{bot.id}" for bot in context.bots]]
        assert_that(_deleted_names(k8s.delete_secret), contains_inanyorder(*names))
        assert_that(_deleted_names(k8s.delete_config_map), contains_inanyorder(*names))
