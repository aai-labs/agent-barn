import json
import threading
import time
from datetime import UTC, datetime, timedelta
from typing import cast
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid7

import httpx
import httpx2
import pytest
import yaml
from fastapi import HTTPException, status
from hamcrest import (
    assert_that,
    contains_inanyorder,
    contains_string,
    equal_to,
    greater_than,
    has_entries,
    has_item,
    has_key,
    has_length,
    is_,
    is_in,
    is_not,
    none,
)
from kubernetes.client.exceptions import ApiException
from sqlmodel import Session
from starlette.testclient import TestClient

from api.core.config import Config
from api.domains.agent_settings.models import OrganizationAgentSettings
from api.domains.agents.builders import HERMES_DEFAULT_MAX_TURNS, OPENCLAW_BOOTSTRAP_MAX_CHARS
from api.domains.agents.key_models import AgentKeyModelService
from api.domains.agents.models import (
    Agent,
    AgentSecret,
    AgentStatus,
    AgentTemplateOverrideSourceType,
    AgentTemplateOverrideVersion,
    AgentType,
    ApolloContent,
    CommandApprovalMode,
    SecretProvider,
    decrypt_content,
)
from api.domains.agents.override_repository import AgentOverrideRepository
from api.domains.agents.repository import AgentRepository
from api.domains.agents.runtime_versions import MANIFESTS, snapshot
from api.domains.agents.service import AgentService
from api.domains.communications.models import CommunicationConnection
from api.domains.conversations.models import MessageDirection
from api.domains.events.catalog import (
    AGENT_CREATED,
    AGENT_DELETED,
    AGENT_LIFECYCLE_EMAIL_HANDLER,
    AGENT_SECRET_ADDED,
    AGENT_SECRET_REMOVED,
    AGENT_SECRET_UPDATED,
    AGENT_STARTED,
    AGENT_STOPPED,
    AGENT_TEMPLATE_OVERRIDE_DRAFT_SAVED,
    AGENT_TEMPLATE_OVERRIDE_PUBLISHED,
    AGENT_TEMPLATE_OVERRIDE_SELECTED,
    AGENT_UPDATED,
    PRODUCT_ANALYTICS_HANDLER,
    SECURITY_AUDIT_HANDLER,
)
from api.domains.events.models import ActorIdentity, ActorIdentityType, EventDeliveryStatus, OutboxMessage
from api.domains.events.processor import EventDeliveryProcessor
from api.domains.events.repository import OutboxMessageRepository
from api.domains.events.security_audit import SecurityAuditRepository
from api.domains.organizations.models import Organization
from api.domains.organizations.repository import OrganizationRepository
from api.domains.rbac.catalog import AGENT_VIEWER_ROLE_ID, PERMISSION_ID_BY_KEY, PermissionKey
from api.domains.rbac.models import AgentAccessRole, AgentAccessRolePermission
from api.domains.skills.models import Skill
from api.domains.skills.repository import SkillRepository
from api.domains.skills.skill_seeder import seed_aai_cli_skills
from api.domains.templates.models import AgentTemplate, PlatformTemplate
from api.domains.templates.repository import TemplateRepository
from api.domains.users.organization_users.models import OrganizationRole
from api.infrastructure.crypto import decrypt_token, encrypt_token
from api.infrastructure.google.gmail_imap import MailSignInFailed
from api.infrastructure.integration_validators.result import IntegrationValidationResult
from api.infrastructure.kubernetes.client import KubernetesClient
from api.infrastructure.litellm.client import LiteLLMClient, LiteLLMError
from api.infrastructure.openrouter.client import OpenRouterClient, OpenRouterError
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.tests.core.givenpy import given, then, when
from api.tests.core.modules import (
    create_test_client,
    prepare_api_server,
    prepare_injector,
    set_env_variable,
)
from api.tests.steps.agent import (
    FAKE_LITELLM_KEY,
    TEST_ENCRYPTION_KEY,
    MockK8sModule,
    MockLiteLLMModule,
    providers_accept_credentials,
    skill_is_assigned_to_agent,
    there_is_a_skill,
    there_is_a_skill_for_another_org,
    there_is_agent_access,
    there_is_an_agent,
    use_org_for_auth,
)
from api.tests.steps.conversation import there_is_a_recorded_message
from api.tests.steps.cost import cost_records_are_clean, there_are_cost_records
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.organization import (
    there_is_an_organization,
    there_is_an_organization_with_user_and_access_token,
)
from api.tests.steps.template import (
    there_is_a_template,
    there_is_a_template_skill,
    there_is_a_template_skill_group,
)
from api.tests.steps.user import there_is_a_user, there_is_an_access_token_for_user

_BASE = "/api/v1/organizations/{organization_id}/agents"

# Agents run in k3d while the API runs outside it (compose or the host), so the
# pod-facing ingest URL is an override, not the in-cluster default.
_INGEST_BASE_URL = "http://host.docker.internal:8001/ingest/v1"

_VALID_CREATE = {
    "name": "My Agent",
    "template_key": "test-template",
}
_PLATFORM_KEY_MODELS = [
    "openrouter/openai/gpt-4.1-mini",
    "openrouter/typesafe/jev-1.14",
]
_ORGANIZATION_DEFAULT = "litellm/openrouter/qwen/qwen3.6-plus"

_GIVEN = [
    set_env_variable(
        {
            "AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY,
            "LITELLM_BASE_URL": "http://litellm:4000",
            "LITELLM_SECRET_NAME": "litellm",
            "AGENT_DEFAULT_MODEL": "litellm/openrouter/gpt-5-mini",
            "AGENT_LITELLM_BASE_URL": "http://litellm:4000",
            "API_EXTERNAL_URL": "https://api.test.com",
            "SKIP_SLACK_TOKEN_VALIDATION": "true",
        }
    ),
    prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
    prepare_api_server(),
    create_test_client(),
    database_repo_is_ready(),
    database_is_clean(),
    there_is_an_organization_with_user_and_access_token(),
    use_org_for_auth(),
    there_is_a_template(),
]

_VALID_CREATE_HERMES = {
    "name": "My Hermes Agent",
    "agent_type": "hermes",
    "template_key": "test-template",
}

_GIVEN_WITH_HERMES_IMAGE = [
    set_env_variable(
        {
            "AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY,
            "LITELLM_BASE_URL": "http://litellm:4000",
            "LITELLM_SECRET_NAME": "litellm",
            "AGENT_DEFAULT_MODEL": "litellm/openrouter/gpt-5-mini",
            "AGENT_LITELLM_BASE_URL": "http://litellm:4000",
            "API_EXTERNAL_URL": "https://api.test.com",
            "HERMES_IMAGE": "nousresearch/hermes-agent:v1.0",
        }
    ),
    prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
    prepare_api_server(),
    create_test_client(),
    database_repo_is_ready(),
    database_is_clean(),
    there_is_an_organization_with_user_and_access_token(),
    use_org_for_auth(),
    there_is_a_template(),
]

# Same as _GIVEN but with no server-owned Google OAuth client. Set here rather than in a
# later step because Config is built (and cached) when the injector is prepared, and a
# developer's root .env may define real Google credentials.
_GIVEN_WITHOUT_GOOGLE_CLIENT = [
    set_env_variable(
        {
            "AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY,
            "LITELLM_BASE_URL": "http://litellm:4000",
            "LITELLM_SECRET_NAME": "litellm",
            "AGENT_DEFAULT_MODEL": "litellm/openrouter/gpt-5-mini",
            "AGENT_LITELLM_BASE_URL": "http://litellm:4000",
            "API_EXTERNAL_URL": "https://api.test.com",
            "SKIP_SLACK_TOKEN_VALIDATION": "true",
            "GOOGLE_CLOUD_CLIENT_ID": "",
            "GOOGLE_CLOUD_CLIENT_SECRET": "",
        }
    ),
    *_GIVEN[1:],
]


def _auth(context) -> dict:
    return {"Authorization": f"Bearer {context.access_token}"}


def _outbox_messages(context) -> list[OutboxMessage]:
    return context.injector.get(PostgresRepositoryDelegate).find_all(OutboxMessage)


def _pin_override_to_source(
    context, source: AgentTemplate | PlatformTemplate, source_type: AgentTemplateOverrideSourceType
):
    version = AgentTemplateOverrideVersion(
        organization_id=context.agent.organization_id,
        agent_id=context.agent.id,
        version=1,
        created_by_user_id=context.user.id,
        source_type=source_type,
        source_template_key=source.template_key,
        source_template_version=source.version,
        source_platform_template_id=source.id if source_type == AgentTemplateOverrideSourceType.PLATFORM else None,
        source_agent_template_id=source.id if source_type == AgentTemplateOverrideSourceType.ORGANIZATION else None,
        template_name=source.template_name,
        description=source.description,
        soul_md=source.soul_md,
        identity_md=source.identity_md,
        user_md=source.user_md,
        tools_md=source.tools_md,
        agents_md=source.agents_md,
        boot_md=source.boot_md,
        bootstrap_md=source.bootstrap_md,
        heartbeat_md=source.heartbeat_md,
    )
    delegate = context.injector.get(PostgresRepositoryDelegate)
    delegate.save(version)
    context.agent.platform_template_id = None
    context.agent.agent_template_id = None
    context.agent.agent_template_override_version_id = version.id
    context.injector.get(AgentRepository).save(context.agent)
    return version


def test_create_agent_rejects_model_not_in_org_allowlist():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        litellm: MagicMock = context.injector.get(LiteLLMClient)
        org_repo: OrganizationRepository = context.injector.get(OrganizationRepository)
        org = org_repo.get(context.organization.id)
        assert org is not None
        org.allowed_models = []
        org_repo.save(org)

        with when("I create an agent with a model while the org allowlist is empty"):
            payload = {**_VALID_CREATE, "model": "litellm/openrouter/openai/gpt-4o"}
            response = client.post(_BASE, json=payload, headers=_auth(context))

        with then("it returns 400"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(response.json()["detail"], contains_string("not in the allowed model list"))
            litellm.generate_key.assert_not_called()


def test_create_agent_emits_created_domain_event():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create a Slack agent with valid data"):
            response = client.post(_BASE, json=_VALID_CREATE, headers=_auth(context))

        with then("an Agent created Domain Event is persisted"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            messages = _outbox_messages(context)
            created_events = [message for message in messages if message.event_name == AGENT_CREATED]
            assert_that(len(created_events), equal_to(1))
            assert_that(created_events[0].payload["agent_name"], equal_to("My Agent"))
            assert_that(created_events[0].payload["created_by_user_id"], equal_to(str(context.user.id)))


def test_create_agent_with_file_sync_turned_off_stores_it():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create an agent with file sync turned off"):
            response = client.post(_BASE, json={**_VALID_CREATE, "file_sync_enabled": False}, headers=_auth(context))

        with then("the agent is stored with file sync turned off"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            stored = context.injector.get(AgentRepository).get_by_id(UUID(response.json()["id"]))
            assert stored is not None
            assert_that(stored.file_sync_enabled, equal_to(False))


def test_create_agent_without_file_sync_choice_syncs_files():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create an agent without choosing file sync"):
            response = client.post(_BASE, json=_VALID_CREATE, headers=_auth(context))

        with then("the agent is stored with file sync turned on"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            stored = context.injector.get(AgentRepository).get_by_id(UUID(response.json()["id"]))
            assert stored is not None
            assert_that(stored.file_sync_enabled, equal_to(True))


def test_create_agent_missing_template_key_returns_422():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        payload = {**_VALID_CREATE}
        del payload["template_key"]

        with when("I create an agent without template_key"):
            response = client.post(_BASE, json=payload, headers=_auth(context))

        with then("it returns 422"):
            assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_ENTITY))


def test_create_agent_rejects_template_slug_after_key_migration():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        payload = {**_VALID_CREATE, "template_slug": _VALID_CREATE["template_key"]}
        del payload["template_key"]

        with when("I create an agent using the removed template_slug field"):
            response = client.post(_BASE, json=payload, headers=_auth(context))

        with then("it returns 422"):
            assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_ENTITY))


def test_create_agent_unknown_template_key_returns_404():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        litellm: MagicMock = context.injector.get(LiteLLMClient)
        payload = {**_VALID_CREATE, "template_key": "no-such-template"}

        with when("I create an agent referencing a non-existent template"):
            response = client.post(_BASE, json=payload, headers=_auth(context))

        with then("it returns 404"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))
            litellm.generate_key.assert_not_called()


def test_create_agent_missing_shared_credential_returns_404_before_litellm_key_generation():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        litellm: MagicMock = context.injector.get(LiteLLMClient)
        payload = {
            **_VALID_CREATE,
            "shared_credentials": [{"shared_credential_id": str(uuid7())}],
        }

        with when("I create an agent with a missing shared credential"):
            response = client.post(_BASE, json=payload, headers=_auth(context))

        with then("it returns 404 without allocating a LiteLLM key"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))
            litellm.generate_key.assert_not_called()


def test_create_agent_no_auth_returns_401():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create an agent without a token"):
            response = client.post(_BASE, json=_VALID_CREATE)

        with then("it returns 401"):
            assert_that(response.status_code, equal_to(status.HTTP_401_UNAUTHORIZED))


def test_create_agent_pins_latest_template_version():
    with given([*_GIVEN, there_is_a_template(version=2, soul_md="# Soul v2")]) as context:
        client: TestClient = context.client

        with when("I create an agent referencing a lineage with two versions"):
            response = client.post(_BASE, json=_VALID_CREATE, headers=_auth(context))

        with then("it returns 201 pinned to the latest version"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            body = response.json()
            assert_that(body["template_key"], equal_to("test-template"))
            assert_that(body["template_version"], equal_to(2))


def test_create_agent_pins_specific_version():
    with given([*_GIVEN, there_is_a_template(version=2, soul_md="# Soul v2")]) as context:
        client: TestClient = context.client

        with when("I create an agent requesting v1 of a two-version lineage"):
            payload = {**_VALID_CREATE, "template_version": 1}
            response = client.post(_BASE, json=payload, headers=_auth(context))

        with then("it pins to the requested version, not the latest"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(response.json()["template_version"], equal_to(1))


def test_create_agent_unknown_version_returns_404():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create an agent requesting a non-existent version"):
            payload = {**_VALID_CREATE, "template_version": 99}
            response = client.post(_BASE, json=payload, headers=_auth(context))

        with then("it returns 404"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_create_agent_does_not_create_template_rows():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create an agent from the shared template"):
            response = client.post(_BASE, json=_VALID_CREATE, headers=_auth(context))

        with then("the lineage still has only its original version"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            template_repository: TemplateRepository = context.injector.get(TemplateRepository)
            latest = template_repository.get_latest_org_template(context.organization.id, "test-template")
            assert_that(latest, is_not(none()))
            assert latest is not None
            assert_that(latest.version, equal_to(1))


def test_create_agent_default_approval_mode_is_auto():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create an agent without specifying approval_mode"):
            response = client.post(_BASE, json=_VALID_CREATE, headers=_auth(context))

        with then("the response has approval_mode set to auto"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(response.json()["approval_mode"], equal_to("auto"))


def test_create_agent_default_verbose_mode_is_false():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create an agent without specifying verbose_mode"):
            response = client.post(_BASE, json=_VALID_CREATE, headers=_auth(context))

        with then("the response has verbose_mode set to false"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(response.json()["verbose_mode"], equal_to(False))


def test_create_hermes_agent_with_verbose_mode_true():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create a Hermes agent with verbose_mode true"):
            response = client.post(
                _BASE,
                json={**_VALID_CREATE_HERMES, "verbose_mode": True},
                headers=_auth(context),
            )

        with then("the response has verbose_mode set to true"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(response.json()["verbose_mode"], equal_to(True))


def test_create_openclaw_agent_with_verbose_mode_true_returns_400():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create an OpenClaw agent with verbose_mode true"):
            response = client.post(
                _BASE,
                json={**_VALID_CREATE, "verbose_mode": True},
                headers=_auth(context),
            )

        with then("it returns 400 because OpenClaw does not support verbose progress messages"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(response.json()["detail"], contains_string("OpenClaw"))


def test_create_agent_without_a_turn_limit_follows_the_platform_default():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create a Hermes agent without a turn limit"):
            response = client.post(_BASE, json=_VALID_CREATE_HERMES, headers=_auth(context))

        with then("it follows the platform default and the read says what that is"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(response.json()["max_turns"], none())
            assert_that(response.json()["effective_max_turns"], equal_to(HERMES_DEFAULT_MAX_TURNS))


def test_create_hermes_agent_with_its_own_turn_limit():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create a Hermes agent with its own turn limit"):
            response = client.post(
                _BASE,
                json={**_VALID_CREATE_HERMES, "max_turns": 150},
                headers=_auth(context),
            )

        with then("the limit is the effective one"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(response.json()["max_turns"], equal_to(150))
            assert_that(response.json()["effective_max_turns"], equal_to(150))


def test_create_openclaw_agent_with_a_turn_limit_returns_400():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create an OpenClaw agent with a turn limit"):
            response = client.post(
                _BASE,
                json={**_VALID_CREATE, "max_turns": 150},
                headers=_auth(context),
            )

        with then("it returns 400 because only Hermes reads the limit"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(response.json()["detail"], contains_string("OpenClaw"))


def test_create_agent_rejects_a_turn_limit_outside_its_bounds():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        for value in (0, 501):
            with when(f"I create a Hermes agent with a turn limit of {value}"):
                response = client.post(
                    _BASE,
                    json={**_VALID_CREATE_HERMES, "max_turns": value},
                    headers=_auth(context),
                )

            with then("it is a validation error"):
                assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_ENTITY))


@pytest.mark.parametrize("mode", ["manual", "auto", "off"])
def test_create_openclaw_agent_keeps_the_chosen_approval_mode(mode: str):
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when(f"I create an OpenClaw agent with approval_mode {mode}"):
            created = client.post(_BASE, json={**_VALID_CREATE, "approval_mode": mode}, headers=_auth(context))

        with then("it is created and read back with that mode"):
            assert_that(created.status_code, equal_to(status.HTTP_201_CREATED), created.text)
            read = client.get(f"{_BASE}/{created.json()['id']}", headers=_auth(context)).json()
            assert_that(read["approval_mode"], equal_to(mode))


def test_create_hermes_agent_with_approval_mode_manual():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create a Hermes agent with approval_mode manual"):
            response = client.post(
                _BASE,
                json={**_VALID_CREATE_HERMES, "approval_mode": "manual"},
                headers=_auth(context),
            )

        with then("the response has approval_mode set to manual"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(response.json()["approval_mode"], equal_to("manual"))


def test_create_hermes_agent_with_approval_mode_auto():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create a Hermes agent with approval_mode auto"):
            response = client.post(
                _BASE,
                json={**_VALID_CREATE_HERMES, "approval_mode": "auto"},
                headers=_auth(context),
            )

        with then("the response has approval_mode set to auto"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(response.json()["approval_mode"], equal_to("auto"))


def test_create_hermes_agent_with_approval_mode_off():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create a Hermes agent with approval_mode off"):
            response = client.post(
                _BASE,
                json={**_VALID_CREATE_HERMES, "approval_mode": "off"},
                headers=_auth(context),
            )

        with then("the response has approval_mode set to off"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(response.json()["approval_mode"], equal_to("off"))


def test_list_agents_returns_active_only():
    with given(
        [
            *_GIVEN,
            there_is_an_agent(name="Active Agent"),
            there_is_an_agent(name="Deleted Agent", deleted=True),
        ]
    ) as context:
        client: TestClient = context.client

        with when("I list agents"):
            response = client.get(_BASE, headers=_auth(context))

        with then("only the active agent is returned"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            items = response.json()["items"]
            assert_that(len(items), equal_to(1))
            assert_that(items[0]["name"], equal_to("Active Agent"))


def test_list_agents_status_filter():
    with given(
        [
            *_GIVEN,
            there_is_an_agent(name="Stopped Agent", status=AgentStatus.STOPPED),
            there_is_an_agent(name="Running Agent", status=AgentStatus.RUNNING),
        ]
    ) as context:
        client: TestClient = context.client

        with when("I filter by status=RUNNING"):
            response = client.get(f"{_BASE}?status=RUNNING", headers=_auth(context))

        with then("only the running agent is returned"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            items = response.json()["items"]
            assert_that(len(items), equal_to(1))
            assert_that(items[0]["name"], equal_to("Running Agent"))


def test_list_agents_no_auth_returns_401():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I list agents without a token"):
            response = client.get(_BASE)

        with then("it returns 401"):
            assert_that(response.status_code, equal_to(status.HTTP_401_UNAUTHORIZED))


def test_get_agent_returns_agent():
    with given([*_GIVEN, there_is_an_agent(name="Fetchable Agent")]) as context:
        client: TestClient = context.client

        with when("I get the agent by id"):
            response = client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context))

        with then("it returns the agent"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json()["name"], equal_to("Fetchable Agent"))


def test_get_deleted_agent_returns_404():
    with given([*_GIVEN, there_is_an_agent(deleted=True)]) as context:
        client: TestClient = context.client

        with when("I get a deleted agent"):
            response = client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context))

        with then("it returns 404"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_get_agent_no_auth_returns_401():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client

        with when("I get an agent without a token"):
            response = client.get(f"{_BASE}/{context.agent.id}")

        with then("it returns 401"):
            assert_that(response.status_code, equal_to(status.HTTP_401_UNAUTHORIZED))


def test_patch_agent_updates_name():
    with given([*_GIVEN, there_is_an_agent(name="Old Name")]) as context:
        client: TestClient = context.client

        with when("I patch the agent name"):
            response = client.patch(
                f"{_BASE}/{context.agent.id}",
                json={"name": "New Name"},
                headers=_auth(context),
            )

        with then("it returns 200 with the updated name"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json()["name"], equal_to("New Name"))


def test_patch_agent_repins_template():
    # _GIVEN seeds the "test-template" lineage; the agent has its own generated
    # lineage, so re-pinning to "test-template" v1 is an observable change.
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client

        with when("I re-pin the agent to a different template version"):
            response = client.patch(
                f"{_BASE}/{context.agent.id}",
                json={"template_key": "test-template", "template_version": 1},
                headers=_auth(context),
            )

        with then("it returns 200 pinned to the requested template"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            body = response.json()
            assert_that(body["template_key"], equal_to("test-template"))
            assert_that(body["template_version"], equal_to(1))


def test_patch_agent_repin_unknown_version_returns_404():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client

        with when("I re-pin to a non-existent version"):
            response = client.patch(
                f"{_BASE}/{context.agent.id}",
                json={"template_key": "test-template", "template_version": 99},
                headers=_auth(context),
            )

        with then("it returns 404"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_patch_agent_repin_requires_both_template_key_and_version():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client

        with when("I send only template_key without a version"):
            response = client.patch(
                f"{_BASE}/{context.agent.id}",
                json={"template_key": "test-template"},
                headers=_auth(context),
            )

        with then("it returns 422"):
            assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_ENTITY))


def test_patch_agent_repin_rejects_template_slug_after_key_migration():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client

        with when("I re-pin using the removed template_slug field"):
            response = client.patch(
                f"{_BASE}/{context.agent.id}",
                json={"template_slug": "test-template", "template_version": 1},
                headers=_auth(context),
            )

        with then("it returns 422"):
            assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_ENTITY))


def test_patch_running_agent_returns_409():
    with given(
        [
            *_GIVEN,
            there_is_an_agent(status=AgentStatus.RUNNING),
        ]
    ) as context:
        client: TestClient = context.client

        with when("I patch a running agent"):
            response = client.patch(
                f"{_BASE}/{context.agent.id}",
                json={"name": "Should Fail"},
                headers=_auth(context),
            )

        with then("it returns 409"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))


def test_patch_agent_no_auth_returns_401():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client

        with when("I patch an agent without a token"):
            response = client.patch(f"{_BASE}/{context.agent.id}", json={"name": "X"})

        with then("it returns 401"):
            assert_that(response.status_code, equal_to(status.HTTP_401_UNAUTHORIZED))


def test_patch_hermes_agent_approval_mode_to_manual():
    with given([*_GIVEN, there_is_an_agent(agent_type=AgentType.HERMES)]) as context:
        client: TestClient = context.client
        agent_id = str(context.agent.id)

        with when("I update the Hermes agent's approval_mode to manual"):
            response = client.patch(
                f"{_BASE}/{agent_id}",
                json={"approval_mode": "manual"},
                headers=_auth(context),
            )

        with then("the response reflects the new approval_mode"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json()["approval_mode"], equal_to("manual"))


def test_patch_hermes_agent_verbose_mode_to_true():
    with given([*_GIVEN, there_is_an_agent(agent_type=AgentType.HERMES)]) as context:
        client: TestClient = context.client
        agent_id = str(context.agent.id)

        with when("I update the Hermes agent's verbose_mode to true"):
            response = client.patch(
                f"{_BASE}/{agent_id}",
                json={"verbose_mode": True},
                headers=_auth(context),
            )

        with then("the response reflects the new verbose_mode"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json()["verbose_mode"], equal_to(True))


def test_patch_hermes_agent_turn_limit():
    with given([*_GIVEN, there_is_an_agent(agent_type=AgentType.HERMES)]) as context:
        client: TestClient = context.client
        agent_id = str(context.agent.id)

        with when("I give the Hermes agent its own turn limit"):
            response = client.patch(f"{_BASE}/{agent_id}", json={"max_turns": 150}, headers=_auth(context))

        with then("the response carries it as the effective limit"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json()["max_turns"], equal_to(150))
            assert_that(response.json()["effective_max_turns"], equal_to(150))


def test_patch_hermes_agent_turn_limit_to_null_returns_to_the_platform_default():
    with given([*_GIVEN, there_is_an_agent(agent_type=AgentType.HERMES)]) as context:
        client: TestClient = context.client
        agent_id = str(context.agent.id)
        client.patch(f"{_BASE}/{agent_id}", json={"max_turns": 150}, headers=_auth(context))

        with when("I send an explicit null turn limit"):
            response = client.patch(f"{_BASE}/{agent_id}", json={"max_turns": None}, headers=_auth(context))

        with then("the agent follows the platform default again"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json()["max_turns"], none())
            assert_that(response.json()["effective_max_turns"], equal_to(HERMES_DEFAULT_MAX_TURNS))


def test_patch_openclaw_agent_turn_limit_returns_400():
    with given([*_GIVEN, there_is_an_agent(agent_type=AgentType.OPENCLAW)]) as context:
        client: TestClient = context.client
        agent_id = str(context.agent.id)

        with when("I give an OpenClaw agent a turn limit"):
            response = client.patch(f"{_BASE}/{agent_id}", json={"max_turns": 150}, headers=_auth(context))

        with then("it is refused because only Hermes reads the limit"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(response.json()["detail"], contains_string("OpenClaw"))


def test_patch_hermes_agent_approval_mode_to_off():
    with given([*_GIVEN, there_is_an_agent(agent_type=AgentType.HERMES)]) as context:
        client: TestClient = context.client
        agent_id = str(context.agent.id)

        with when("I update the Hermes agent's approval_mode to off"):
            response = client.patch(
                f"{_BASE}/{agent_id}",
                json={"approval_mode": "off"},
                headers=_auth(context),
            )

        with then("the response reflects the new approval_mode"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json()["approval_mode"], equal_to("off"))


@pytest.mark.parametrize("mode", ["manual", "off"])
def test_patch_openclaw_agent_approval_mode(mode: str):
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client
        url = f"{_BASE}/{context.agent.id}"

        with when(f"I update the OpenClaw agent's approval_mode to {mode}"):
            response = client.patch(url, json={"approval_mode": mode}, headers=_auth(context))

        with then("the agent reads back with that mode"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
            assert_that(client.get(url, headers=_auth(context)).json()["approval_mode"], equal_to(mode))


def test_patch_agent_approval_mode_null_returns_422_and_leaves_agent_unchanged():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client
        agent_id = str(context.agent.id)

        with when("I update approval_mode to null"):
            response = client.patch(
                f"{_BASE}/{agent_id}",
                json={"approval_mode": None},
                headers=_auth(context),
            )

        with then("it rejects null rather than clearing the non-null setting"):
            assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_ENTITY))
            current = client.get(f"{_BASE}/{agent_id}", headers=_auth(context)).json()
            assert_that(current["approval_mode"], equal_to("auto"))


_JIRA_CONTENT = {
    "site_url": "https://acme.atlassian.net",
    "email": "a@b.com",
    "api_token": "jira-tok",
}


def _providers(response) -> list[str]:
    return [s["provider"] for s in response.json()["secrets"]]


def test_patch_agent_adds_secret():
    with given([*_GIVEN, there_is_an_agent(), providers_accept_credentials()]) as context:
        client: TestClient = context.client

        with when("I patch the agent with a jira secret"):
            response = client.patch(
                f"{_BASE}/{context.agent.id}",
                json={"secrets": [{"provider": "jira", "content": _JIRA_CONTENT}]},
                headers=_auth(context),
            )

        with then("it returns 200 and the agent exposes the jira secret"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(_providers(response), equal_to(["jira"]))
            jira = response.json()["secrets"][0]
            assert_that(jira["secret_name"], equal_to("Jira credential"))


def test_patch_agent_rejects_retired_google_provider():
    """The per-service Google providers were removed outright — enum member, content
    model and rows (deleted by migration c9f1b30a7d42). A stale client naming one must be
    refused by request validation rather than reaching the database."""
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client

        with when("I patch the agent with a retired google sheets secret"):
            response = client.patch(
                f"{_BASE}/{context.agent.id}",
                json={
                    "secrets": [
                        {
                            "provider": "google_sheets",
                            "content": {"refresh_token": "rt-sheets"},
                        }
                    ]
                },
                headers=_auth(context),
            )

        with then("it is rejected as an unknown provider"):
            assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_ENTITY))
            assert_that("google_sheets" in response.text, equal_to(True))


def test_patch_agent_upserts_existing_secret():
    with given([*_GIVEN, there_is_an_agent(), providers_accept_credentials()]) as context:
        client: TestClient = context.client
        repository: AgentRepository = context.injector.get(AgentRepository)

        with when("I patch the same provider twice with different content"):
            client.patch(
                f"{_BASE}/{context.agent.id}",
                json={"secrets": [{"provider": "jira", "content": _JIRA_CONTENT}]},
                headers=_auth(context),
            )
            response = client.patch(
                f"{_BASE}/{context.agent.id}",
                json={
                    "secrets": [
                        {
                            "provider": "jira",
                            "content": {**_JIRA_CONTENT, "api_token": "new-tok"},
                        }
                    ]
                },
                headers=_auth(context),
            )

        with then("there is exactly one jira row (upsert, not duplicate)"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            rows = repository.get_secrets_for_agent(context.agent.id)
            jira_rows = [r for r in rows if r.provider == SecretProvider.JIRA]
            assert_that(len(jira_rows), equal_to(1))


def test_patch_agent_removes_secret():
    with given([*_GIVEN, there_is_an_agent(), providers_accept_credentials()]) as context:
        client: TestClient = context.client

        with when("I add then remove a jira secret"):
            saved = client.patch(
                f"{_BASE}/{context.agent.id}",
                json={"secrets": [{"provider": "jira", "content": _JIRA_CONTENT}]},
                headers=_auth(context),
            )
            assert_that(saved.status_code, equal_to(status.HTTP_200_OK), saved.text)
            response = client.patch(
                f"{_BASE}/{context.agent.id}",
                json={"removed_secret_providers": ["jira"]},
                headers=_auth(context),
            )

        with then("the jira secret is gone"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(_providers(response), equal_to([]))


def test_patch_running_agent_with_secret_returns_409():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        client: TestClient = context.client

        with when("I patch a running agent with a secret"):
            response = client.patch(
                f"{_BASE}/{context.agent.id}",
                json={"secrets": [{"provider": "jira", "content": _JIRA_CONTENT}]},
                headers=_auth(context),
            )

        with then("it returns 409"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))


def test_patch_agent_secret_in_both_lists_returns_422():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client

        with when("I patch with a provider in both secrets and removed lists"):
            response = client.patch(
                f"{_BASE}/{context.agent.id}",
                json={
                    "secrets": [{"provider": "jira", "content": _JIRA_CONTENT}],
                    "removed_secret_providers": ["jira"],
                },
                headers=_auth(context),
            )

        with then("it returns 422"):
            assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_ENTITY))


def test_patch_agent_invalid_secret_content_returns_422():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client

        with when("I patch with jira content missing api_token"):
            response = client.patch(
                f"{_BASE}/{context.agent.id}",
                json={
                    "secrets": [
                        {"provider": "jira", "content": {"site_url": "https://acme.atlassian.net", "email": "y"}}
                    ]
                },
                headers=_auth(context),
            )

        with then("it returns 422"):
            assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_ENTITY))


# --- optional/multi repos for GitHub and Bitbucket secrets (AF-162) ---

_GITHUB_CONTENT_NO_REPOS = {
    "token": "ghp_token",
    "owner": "my-org",
    "org": "my-org",
}

_BITBUCKET_CONTENT_NO_REPOS = {
    "workspace": "my-workspace",
    "email": "a@b.com",
    "api_token": "bb-tok",
}


def test_patch_agent_adds_github_secret_without_repos():
    with given([*_GIVEN, there_is_an_agent(), providers_accept_credentials()]) as context:
        client: TestClient = context.client

        with when("I patch the agent with a GitHub secret and no repos"):
            response = client.patch(
                f"{_BASE}/{context.agent.id}",
                json={"secrets": [{"provider": "github", "content": _GITHUB_CONTENT_NO_REPOS}]},
                headers=_auth(context),
            )

        with then("it returns 200 and the agent exposes the github secret"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(_providers(response), equal_to(["github"]))


def test_patch_agent_adds_github_secret_with_multiple_repos():
    with given([*_GIVEN, there_is_an_agent(), providers_accept_credentials()]) as context:
        client: TestClient = context.client

        with when("I patch the agent with a GitHub secret listing multiple repos"):
            response = client.patch(
                f"{_BASE}/{context.agent.id}",
                json={
                    "secrets": [
                        {
                            "provider": "github",
                            "content": {
                                **_GITHUB_CONTENT_NO_REPOS,
                                "repos": ["repo-a", "repo-b"],
                            },
                        }
                    ]
                },
                headers=_auth(context),
            )

        with then("it returns 200 and the agent exposes the github secret"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(_providers(response), equal_to(["github"]))


def test_patch_agent_adds_bitbucket_secret_without_repos():
    with given([*_GIVEN, there_is_an_agent(), providers_accept_credentials()]) as context:
        client: TestClient = context.client

        with when("I patch the agent with a Bitbucket secret and no repos"):
            response = client.patch(
                f"{_BASE}/{context.agent.id}",
                json={
                    "secrets": [
                        {
                            "provider": "bitbucket",
                            "content": _BITBUCKET_CONTENT_NO_REPOS,
                        }
                    ]
                },
                headers=_auth(context),
            )

        with then("it returns 200 and the agent exposes the bitbucket secret"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(_providers(response), equal_to(["bitbucket"]))


def test_patch_agent_adds_bitbucket_secret_with_multiple_repos():
    with given([*_GIVEN, there_is_an_agent(), providers_accept_credentials()]) as context:
        client: TestClient = context.client

        with when("I patch the agent with a Bitbucket secret listing multiple repos"):
            response = client.patch(
                f"{_BASE}/{context.agent.id}",
                json={
                    "secrets": [
                        {
                            "provider": "bitbucket",
                            "content": {
                                **_BITBUCKET_CONTENT_NO_REPOS,
                                "repos": ["repo-a", "repo-b"],
                            },
                        }
                    ]
                },
                headers=_auth(context),
            )

        with then("it returns 200 and the agent exposes the bitbucket secret"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(_providers(response), equal_to(["bitbucket"]))


def test_validate_integration_with_no_repos_returns_valid():
    """A credential with zero configured repos is a legitimate config — the validate
    endpoint must not report it as invalid."""
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client
        user_resp = httpx.Response(
            200,
            json={"login": "alice"},
            request=httpx.Request("GET", "https://api.github.com/user"),
        )
        # Saving the credential runs the same GitHub validator as the endpoint below.
        with patch("api.infrastructure.integration_validators.github.httpx.get", return_value=user_resp):
            saved = client.patch(
                f"{_BASE}/{context.agent.id}",
                json={"secrets": [{"provider": "github", "content": _GITHUB_CONTENT_NO_REPOS}]},
                headers=_auth(context),
            )
        assert_that(saved.status_code, equal_to(status.HTTP_200_OK), saved.text)

        with (
            when("I validate the GitHub integration"),
            patch(
                "api.infrastructure.integration_validators.github.httpx.get",
                return_value=user_resp,
            ),
        ):
            response = client.post(
                f"{_BASE}/{context.agent.id}/integrations/github/validate",
                headers=_auth(context),
            )

        with then("it returns a valid status, not invalid, despite no repos configured"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json()["validation_status"], equal_to("valid"))


def test_start_agent_sets_status_running():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I start the agent"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("it returns 200 with status RUNNING and k8s resources are created"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json()["status"], equal_to(AgentStatus.RUNNING.value))
            k8s.delete_config_map.assert_called_once()
            k8s.delete_secret.assert_called_once()
            k8s.create_config_map.assert_called_once()
            k8s.create_secret.assert_called_once()
            k8s.create_pvc.assert_called_once()
            k8s.create_service.assert_called_once()
            k8s.create_deployment.assert_called_once()
            service = k8s.create_service.call_args.args[1]
            assert_that(
                service.metadata.labels["org-name"],
                equal_to("test-organization"),
            )
            assert_that(
                service.metadata.labels["agent-name"],
                equal_to("test-agent"),
            )


def test_start_agent_sets_its_keys_models_to_the_started_model():
    with given([*_GIVEN, there_is_an_agent(model="litellm/openrouter/openai/gpt-5-nano")]) as context:
        litellm: MagicMock = context.injector.get(LiteLLMClient)

        with when("I start the agent"):
            response = context.client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("its key lists the started model and the platform's, before the pod and again once saved"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
            expected = (FAKE_LITELLM_KEY, sorted(["openrouter/openai/gpt-5-nano", *_PLATFORM_KEY_MODELS]))
            assert_that([c.args for c in litellm.set_key_models.call_args_list], equal_to([expected, expected]))


def _organization_default_changes_and_a_sweep_runs_during_the_start(context, agent_id: UUID) -> None:
    def create_deployment(*_):
        with Session(context.postgres_delegate.engine) as session:
            session.add(
                OrganizationAgentSettings(organization_id=context.organization.id, default_model=_ORGANIZATION_DEFAULT)
            )
            session.commit()
        context.injector.get(AgentKeyModelService).sync_by_id(agent_id)

    context.injector.get(KubernetesClient).create_deployment.side_effect = create_deployment


def test_a_sweep_during_a_start_does_not_take_the_started_model_off_the_key():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        litellm: MagicMock = context.injector.get(LiteLLMClient)
        _organization_default_changes_and_a_sweep_runs_during_the_start(context, context.agent.id)

        with when("the inheriting agent starts while its Organization default changes and a sweep syncs its key"):
            response = context.client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("the key's last list holds the model its pod started on and the new default"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
            assert_that(
                litellm.set_key_models.call_args.args,
                equal_to(
                    (
                        FAKE_LITELLM_KEY,
                        sorted(["openrouter/gpt-5-mini", "openrouter/qwen/qwen3.6-plus", *_PLATFORM_KEY_MODELS]),
                    )
                ),
            )


def test_a_start_whose_key_cannot_be_set_again_once_saved_still_runs(caplog):
    with given([*_GIVEN, there_is_an_agent()]) as context:
        context.injector.get(LiteLLMClient).set_key_models.side_effect = [True, LiteLLMError("LiteLLM is down")]

        with when("I start the agent and LiteLLM fails after the pod was created"):
            response = context.client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("the agent runs, and the failure is logged by Agent id"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
            persisted = context.injector.get(AgentRepository).get_by_id(context.agent.id)
            assert persisted is not None
            assert_that(persisted.status, equal_to(AgentStatus.RUNNING))
            assert_that(str(context.agent.id) in caplog.text, equal_to(True))


def test_a_restart_after_an_organization_default_change_lists_the_new_default():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        litellm: MagicMock = context.injector.get(LiteLLMClient)
        context.client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))
        with Session(context.postgres_delegate.engine) as session:
            session.add(
                OrganizationAgentSettings(organization_id=context.organization.id, default_model=_ORGANIZATION_DEFAULT)
            )
            session.commit()
        context.client.post(f"{_BASE}/{context.agent.id}/stop", headers=_auth(context))

        with when("I start the inheriting agent again"):
            response = context.client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("its key lists the new default"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
            assert_that(
                litellm.set_key_models.call_args.args,
                equal_to((FAKE_LITELLM_KEY, sorted(["openrouter/qwen/qwen3.6-plus", *_PLATFORM_KEY_MODELS]))),
            )


def test_a_preflight_does_not_set_the_keys_models():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        agent = context.injector.get(AgentRepository).get_by_id(context.agent.id)

        context.injector.get(AgentService)._provision_and_start(agent, preflight=True)

        context.injector.get(LiteLLMClient).set_key_models.assert_not_called()


@pytest.mark.parametrize("runtime", [AgentType.OPENCLAW, AgentType.HERMES])
def test_start_agent_records_only_its_runtime_version(runtime):
    with given([*_GIVEN_WITH_HERMES_IMAGE, there_is_an_agent(agent_type=runtime)]) as context:
        client: TestClient = context.client
        config: Config = context.injector.get(Config)
        base = f"{_BASE}/{context.agent.id}"
        image = f"{runtime.value}_image"
        other = AgentType.HERMES if runtime == AgentType.OPENCLAW else AgentType.OPENCLAW

        with when("the Agent starts"):
            response = client.post(f"{base}/start", headers=_auth(context))

        with then("its actual image and its runtime's configuration version are recorded"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            persisted = context.injector.get(AgentRepository).get_by_id(context.agent.id)
            assert persisted is not None
            assert persisted.running_runtime_image == getattr(config, image)
            assert persisted.running_runtime_manifest == snapshot(runtime)

        change = {"priority": "required", "category": "fix", "summary": "Fix startup."}
        updated = {"fingerprint": "new", "entries": {**MANIFESTS[runtime]["entries"], "fix": change}}
        with then("another runtime's image and configuration can move independently"):
            with (
                patch.object(config, f"{other.value}_image", "other:new"),
                patch.dict(MANIFESTS, {other: updated}),
            ):
                assert client.get(base, headers=_auth(context)).json()["update_available"] is False

        with then("either a new image or a configuration bump for this runtime offers an update"):
            with patch.object(config, image, "runtime:new"):
                assert client.get(base, headers=_auth(context)).json()["update_available"] is True
            with patch.dict(MANIFESTS, {runtime: updated}):
                result = client.get(base, headers=_auth(context)).json()
                assert result["update_available"] is True
                assert result["runtime_changes"] == [{"id": "fix", **change}]
                change["priority"] = "passive"
                assert client.get(base, headers=_auth(context)).json()["update_available"] is False


def test_failed_start_records_no_runtime_version():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)
        k8s.create_deployment.side_effect = RuntimeError("cluster unavailable")

        with when("provisioning fails before the runtime is created"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("no version is recorded because no pod was built"):
            assert_that(response.status_code, equal_to(status.HTTP_500_INTERNAL_SERVER_ERROR))
            persisted = context.injector.get(AgentRepository).get_by_id(context.agent.id)
            assert persisted is not None
            assert_that(persisted.status, equal_to(AgentStatus.ERROR))
            assert persisted.running_runtime_image is None
            assert persisted.running_runtime_manifest is None


def test_agent_read_reports_no_update_available_after_a_start():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client

        with when("I start the agent and read it back"):
            client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))
            response = client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context))

        with then("it reports no available update because the pod matches the current platform"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json()["update_available"], equal_to(False))


def test_agent_read_reports_update_available_for_a_legacy_pod():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        client: TestClient = context.client
        repository: AgentRepository = context.injector.get(AgentRepository)
        context.agent.running_config_digest = "a" * 64
        repository.save(context.agent)

        with when("I read an Agent whose pod was built from older platform code"):
            response = client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context))

        with then("it reports an available update"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json()["update_available"], equal_to(True))


def test_agent_restart_reasons_and_platform_update_are_independent():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        agent = context.agent
        agent.running_model = "old-model"
        agent.running_listen_in_tools = {"allowed_tools": ["web_search"]}
        context.injector.get(AgentRepository).save(agent)

        with when("a pod predates version recording and two settings have changed"):
            response = context.client.get(f"{_BASE}/{agent.id}", headers=_auth(context))

        with then("the update and both pending changes are reported together"):
            assert response.status_code == 200
            assert response.json()["update_available"]
            assert response.json()["restart_required"]
            assert response.json()["restart_reasons"] == ["model", "listen_in_tools"]


def test_stopped_agent_reports_no_update_available():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        client: TestClient = context.client

        with when("I read a stopped Agent"):
            response = client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context))

        with then("it reports no available update because it has no pod to update"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json()["update_available"], equal_to(False))


def test_errored_agent_reports_no_update_available():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.ERROR)]) as context:
        client: TestClient = context.client
        repository: AgentRepository = context.injector.get(AgentRepository)
        context.agent.running_config_digest = "a" * 64
        repository.save(context.agent)

        with when("I read an Agent whose last start failed"):
            response = client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context))

        with then("it reports no available update whatever version is recorded"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json()["update_available"], equal_to(False))


def test_start_agent_emits_started_domain_event_and_delivery():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client

        with when("I start the agent"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("an Agent started Domain Event and pending email delivery are persisted"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            messages = _outbox_messages(context)
            started_events = [message for message in messages if message.event_name == AGENT_STARTED]
            assert_that(len(started_events), equal_to(1))
            assert_that(started_events[0].payload["previous_status"], equal_to(AgentStatus.STOPPED.value))
            assert_that(started_events[0].payload["new_status"], equal_to(AgentStatus.RUNNING.value))
            deliveries = context.injector.get(AgentRepository).outbox_repository.list_deliveries_for_event(
                started_events[0].event_id
            )
            assert_that(
                [delivery.handler_name for delivery in deliveries],
                contains_inanyorder(AGENT_LIFECYCLE_EMAIL_HANDLER, PRODUCT_ANALYTICS_HANDLER),
            )
            # Delivery is always persisted PENDING; the immediate enqueue attempt right
            # after is best-effort (falls back to background reconciliation on failure),
            # so whether it's already ENQUEUED here depends on Redis being reachable.
            for delivery in deliveries:
                assert_that(delivery.status, is_in([EventDeliveryStatus.PENDING, EventDeliveryStatus.ENQUEUED]))


def test_start_agent_wires_telemetry_push_into_the_secret():
    with given(
        [
            set_env_variable({"INGEST_BASE_URL": _INGEST_BASE_URL}),
            *_GIVEN,
            there_is_an_agent(),
        ]
    ) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I start the agent"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("the secret carries the telemetry push wiring the plugins read"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            _, secret = k8s.create_secret.call_args.args
            assert_that(secret.string_data["AGENT_ID"], equal_to(str(context.agent.id)))
            assert_that(secret.string_data["INGEST_URL"], equal_to(_INGEST_BASE_URL))
            assert_that(secret.string_data["INGEST_API_KEY"], is_not(equal_to("")))


def test_start_with_stored_secret_that_no_longer_validates_returns_400():
    """Stored content is re-validated on every start. A Pipedrive domain saved before the
    single-label rule must stop the start with a fixable message, not an unhandled error."""
    with given([*_GIVEN, there_is_an_agent(), providers_accept_credentials()]) as context:
        client: TestClient = context.client
        client.patch(
            f"{_BASE}/{context.agent.id}",
            json={"secrets": [{"provider": "pipedrive", "content": {"api_token": "pd-token", "domain": "acme"}}]},
            headers=_auth(context),
        )
        delegate = context.injector.get(PostgresRepositoryDelegate)
        [stored] = [s for s in delegate.find_all(AgentSecret) if s.agent_id == context.agent.id]
        stored.content = encrypt_token(json.dumps({"api_token": "pd-token", "domain": "foo.bar"}), TEST_ENCRYPTION_KEY)
        delegate.save(stored)
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I start the agent"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("it returns 400 naming the integration, and nothing is deployed"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that("Pipedrive" in response.json()["detail"], equal_to(True))
            assert_that("save it again" in response.json()["detail"], equal_to(True))
            assert_that(
                response.json()["detail"],
                contains_string('(domain: domain must be the company subdomain only, e.g. "aai-labs")'),
            )
            k8s.create_deployment.assert_not_called()


def test_start_already_running_returns_409():
    with given(
        [
            *_GIVEN,
            there_is_an_agent(status=AgentStatus.RUNNING),
        ]
    ) as context:
        client: TestClient = context.client

        with when("I start an already running agent"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("it returns 409"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))


def test_concurrent_start_requests_reject_the_loser_and_keep_credentials_consistent():
    """Regression test for AF-287 / agent-barn#160: a second start request that
    arrives while the first is still mid-provisioning must be rejected, not race
    it to persist its own (different) credentials."""
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        entered_provisioning = threading.Event()
        release_first_request = threading.Event()

        def block_mid_provisioning(*args, **kwargs):
            entered_provisioning.set()
            release_first_request.wait(timeout=5)

        k8s.create_deployment.side_effect = block_mid_provisioning

        responses: dict[str, httpx2.Response] = {}

        def start_first():
            responses["first"] = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with when("a second start request arrives while the first is still provisioning the runtime"):
            first_thread = threading.Thread(target=start_first)
            first_thread.start()
            assert_that(entered_provisioning.wait(timeout=5), equal_to(True))

            responses["second"] = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

            release_first_request.set()
            first_thread.join(timeout=5)

        with then("the second, competing request is rejected as a lifecycle conflict, not raced through"):
            assert_that(responses["second"].status_code, equal_to(status.HTTP_409_CONFLICT))
            assert_that(responses["second"].json()["detail"], contains_string("already in progress"))

        with then("the first request completes and starts the agent"):
            assert_that(responses["first"].status_code, equal_to(status.HTTP_200_OK))

        with then("the persisted credentials match what was written into the runtime secret"):
            persisted = context.injector.get(AgentRepository).get_by_id(context.agent.id)
            assert persisted is not None
            _, secret = k8s.create_secret.call_args.args
            decrypted_ingest_key = decrypt_token(persisted.ingest_key_encrypted, TEST_ENCRYPTION_KEY)
            assert_that(decrypted_ingest_key, equal_to(secret.string_data["INGEST_API_KEY"]))


def test_start_agent_returns_404_if_deleted_while_racing_the_lock():
    """Regression test for review feedback on AF-287: if the agent is soft-deleted
    between the caller's authorization check and this request acquiring the
    lifecycle lock, start must 404 rather than silently starting a stale copy."""
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        client: TestClient = context.client
        repository: AgentRepository = context.injector.get(AgentRepository)

        entered_before_lock = threading.Event()
        release_start = threading.Event()
        original_lifecycle_lock = repository.lifecycle_lock

        def blocked_lifecycle_lock(agent_id: UUID):
            # Only the start request (the first caller) should stall here; the
            # delete that races it must go straight through to the real lock.
            if not entered_before_lock.is_set():
                entered_before_lock.set()
                release_start.wait(timeout=5)
            return original_lifecycle_lock(agent_id)

        responses: dict[str, httpx2.Response] = {}

        def start_agent():
            responses["start"] = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with when(
            "the agent is deleted after the start request passes authorization "
            "but before it acquires the lifecycle lock"
        ):
            with patch.object(repository, "lifecycle_lock", side_effect=blocked_lifecycle_lock):
                start_thread = threading.Thread(target=start_agent)
                start_thread.start()
                assert_that(entered_before_lock.wait(timeout=5), equal_to(True))

                delete_response = client.delete(f"{_BASE}/{context.agent.id}", headers=_auth(context))
                assert_that(delete_response.status_code, equal_to(status.HTTP_204_NO_CONTENT))

                release_start.set()
                start_thread.join(timeout=5)

        with then("start 404s instead of provisioning a runtime for the deleted agent"):
            assert_that(responses["start"].status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_concurrent_delete_while_starting_is_rejected_as_conflict():
    """Regression test for review feedback on AF-287: delete_agent now shares the
    lifecycle lock with start/stop, so a delete racing an in-flight start is
    rejected instead of tearing down k8s resources the start is still creating."""
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        entered_provisioning = threading.Event()
        release_start = threading.Event()

        def block_mid_provisioning(*args, **kwargs):
            entered_provisioning.set()
            release_start.wait(timeout=5)

        k8s.create_deployment.side_effect = block_mid_provisioning

        responses: dict[str, httpx2.Response] = {}

        def start_agent():
            responses["start"] = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with when("a delete request arrives while start is still provisioning the runtime"):
            start_thread = threading.Thread(target=start_agent)
            start_thread.start()
            assert_that(entered_provisioning.wait(timeout=5), equal_to(True))

            responses["delete"] = client.delete(f"{_BASE}/{context.agent.id}", headers=_auth(context))

            release_start.set()
            start_thread.join(timeout=5)

        with then("the delete is rejected as a lifecycle conflict rather than tearing down the runtime mid-start"):
            assert_that(responses["delete"].status_code, equal_to(status.HTTP_409_CONFLICT))
            # Start reconciles a previous incomplete workload before provisioning;
            # the concurrent delete must not add another teardown.
            k8s.delete_deployment.assert_called_once()

        with then("the start request completes normally"):
            assert_that(responses["start"].status_code, equal_to(status.HTTP_200_OK))


def _mark_deleted(context, *agent_ids: UUID) -> None:
    repository: AgentRepository = context.injector.get(AgentRepository)
    with Session(repository.delegate.engine) as session:
        for agent_id in agent_ids:
            row = session.get(Agent, agent_id)
            assert row is not None
            row.deleted_at = datetime.now(UTC)
            session.add(row)
        session.commit()


def _parent_and_bot_deleted_mid_start(context) -> tuple[MagicMock, Agent, Agent]:
    """A Parent Agent with a Bot whose rows are soft-deleted while the start creates the
    Deployment, its last create, so the start's save finds no live row. The calls made
    until then are forgotten, so the test sees only what happens after."""
    there_is_an_agent(name="Parent", agent_type=AgentType.HERMES)(context)
    parent = context.agent
    there_is_an_agent(name="Bot", agent_type=AgentType.HERMES, parent_agent_id=parent.id, bot_slot=1)(context)
    bot = context.agent
    context.agent = parent
    k8s: MagicMock = context.injector.get(KubernetesClient)

    def create_deployment(*args, **kwargs):
        _mark_deleted(context, parent.id, bot.id)
        k8s.reset_mock()

    k8s.create_deployment.side_effect = create_deployment
    return k8s, parent, bot


def _names(method: MagicMock) -> list[str]:
    return [call.args[0] for call in method.call_args_list]


def test_start_whose_agent_is_deleted_before_its_save_removes_everything_it_made():
    with given(_GIVEN) as context:
        k8s, parent, bot = _parent_and_bot_deleted_mid_start(context)

        with when("the Agent and its Bot are deleted while the start creates their runtime"):
            response = context.client.post(f"{_BASE}/{parent.id}/start", headers=_auth(context))

        with then("the start answers as it does for a deleted Agent"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))

        with then("everything the start made is removed, the volume included"):
            name = f"agent-{parent.id}"
            for method in (k8s.delete_deployment, k8s.delete_service, k8s.delete_pvc):
                assert_that(_names(method), equal_to([name]))
            assert_that(_names(k8s.delete_config_map), contains_inanyorder(name, f"agent-{bot.id}"))
            assert_that(_names(k8s.delete_secret), contains_inanyorder(name, f"agent-{bot.id}"))


def test_start_whose_save_misses_a_live_agent_keeps_its_volume():
    with given(_GIVEN) as context:
        k8s, parent, _ = _parent_and_bot_deleted_mid_start(context)
        repository: AgentRepository = context.injector.get(AgentRepository)
        original_get_by_id = repository.get_by_id

        def second_read_finds_it_live(agent_id: UUID):
            return original_get_by_id(agent_id) or (parent if agent_id == parent.id else None)

        with when("the save misses the Agent but a second read still finds it live"):
            with patch.object(repository, "get_by_id", side_effect=second_read_finds_it_live):
                response = context.client.post(f"{_BASE}/{parent.id}/start", headers=_auth(context))

        with then("the start fails and its runtime is removed, but not the volume"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))
            assert_that(_names(k8s.delete_deployment), equal_to([f"agent-{parent.id}"]))
            k8s.delete_pvc.assert_not_called()


def test_start_whose_agent_is_deleted_keeps_the_volume_when_the_database_fails():
    with given(_GIVEN) as context:
        k8s, parent, _ = _parent_and_bot_deleted_mid_start(context)
        repository: AgentRepository = context.injector.get(AgentRepository)
        original_get_by_id = repository.get_by_id

        def database_fails_after_the_save(agent_id: UUID):
            if k8s.delete_deployment.called:
                raise RuntimeError("database unavailable")
            return original_get_by_id(agent_id)

        with when("the Agent is deleted mid-start and the database fails when it is read again"):
            with patch.object(repository, "get_by_id", side_effect=database_fails_after_the_save):
                response = context.client.post(f"{_BASE}/{parent.id}/start", headers=_auth(context))

        with then("the start answers 404 and removes the runtime, but keeps the volume"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))
            assert_that(_names(k8s.delete_deployment), equal_to([f"agent-{parent.id}"]))
            k8s.delete_pvc.assert_not_called()


def test_start_whose_agent_is_deleted_still_removes_the_rest_when_one_removal_fails():
    with given(_GIVEN) as context:
        k8s, parent, bot = _parent_and_bot_deleted_mid_start(context)
        k8s.delete_service.side_effect = ApiException(status=500)

        with when("the Agent is deleted mid-start and removing its Service fails"):
            response = context.client.post(f"{_BASE}/{parent.id}/start", headers=_auth(context))

        with then("the start still answers 404 and every other removal runs"):
            name = f"agent-{parent.id}"
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))
            assert_that(_names(k8s.delete_deployment), equal_to([name]))
            assert_that(_names(k8s.delete_pvc), equal_to([name]))
            assert_that(_names(k8s.delete_config_map), contains_inanyorder(name, f"agent-{bot.id}"))
            assert_that(_names(k8s.delete_secret), contains_inanyorder(name, f"agent-{bot.id}"))


def test_start_agent_rejects_model_removed_from_allowlist():
    with given(
        [
            *_GIVEN,
            there_is_an_agent(model="litellm/openrouter/openai/gpt-4o"),
        ]
    ) as context:
        client: TestClient = context.client
        org_repo: OrganizationRepository = context.injector.get(OrganizationRepository)
        org = org_repo.get(context.organization.id)
        assert org is not None
        # Allowlist changed after the agent was created: gpt-4o is no longer permitted.
        org.allowed_models = ["openrouter/anthropic/*"]
        org_repo.save(org)

        with when("I start the agent"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("it returns 400"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(response.json()["detail"], contains_string("allowed model list"))


def test_start_agent_no_auth_returns_401():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client

        with when("I start an agent without a token"):
            response = client.post(f"{_BASE}/{context.agent.id}/start")

        with then("it returns 401"):
            assert_that(response.status_code, equal_to(status.HTTP_401_UNAUTHORIZED))


def test_stop_agent_sets_status_stopped():
    with given(
        [
            *_GIVEN,
            there_is_an_agent(status=AgentStatus.RUNNING),
        ]
    ) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I stop the agent"):
            response = client.post(f"{_BASE}/{context.agent.id}/stop", headers=_auth(context))

        with then("it returns 200 with status STOPPED and deployment is deleted"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json()["status"], equal_to(AgentStatus.STOPPED.value))
            k8s.delete_deployment.assert_called_once()


def test_stop_agent_clears_the_runtime_version():
    with given(
        [
            *_GIVEN,
            there_is_an_agent(status=AgentStatus.RUNNING),
        ]
    ) as context:
        client: TestClient = context.client
        repository: AgentRepository = context.injector.get(AgentRepository)
        context.agent.running_runtime_image = "runtime:old"
        context.agent.running_runtime_manifest = snapshot(context.agent.agent_type)
        repository.save(context.agent)

        with when("I stop the agent"):
            response = client.post(f"{_BASE}/{context.agent.id}/stop", headers=_auth(context))

        with then("the recorded version is cleared because no pod is running"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            persisted = repository.get_by_id(context.agent.id)
            assert persisted is not None
            assert persisted.running_runtime_image is None
            assert persisted.running_runtime_manifest is None


def test_a_restart_under_a_members_name_is_not_a_requested_stop():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        actor = ActorIdentity(
            type=ActorIdentityType.MEMBERSHIP,
            id=str(context.organization_user.id),
            organization_id=context.organization.id,
        )

        with when("a change restarts the running Agent as the member who made it"):
            context.injector.get(AgentService).restart_to_apply(context.agent.id, actor)

        with then("its stop is recorded without being marked as asked for"):
            (stopped,) = [m for m in _outbox_messages(context) if m.event_name == AGENT_STOPPED]
            assert_that(stopped.payload.get("requested"), equal_to(None))


def test_stop_agent_emits_stopped_domain_event_and_delivery():
    with given(
        [
            *_GIVEN,
            there_is_an_agent(status=AgentStatus.RUNNING),
        ]
    ) as context:
        client: TestClient = context.client

        with when("I stop the agent"):
            response = client.post(f"{_BASE}/{context.agent.id}/stop", headers=_auth(context))

        with then("an Agent stopped Domain Event and pending email delivery are persisted"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            messages = _outbox_messages(context)
            stopped_events = [message for message in messages if message.event_name == AGENT_STOPPED]
            assert_that(len(stopped_events), equal_to(1))
            assert_that(stopped_events[0].payload["previous_status"], equal_to(AgentStatus.RUNNING.value))
            assert_that(stopped_events[0].payload["new_status"], equal_to(AgentStatus.STOPPED.value))
            assert_that(stopped_events[0].payload["requested"], equal_to(True))
            deliveries = context.injector.get(AgentRepository).outbox_repository.list_deliveries_for_event(
                stopped_events[0].event_id
            )
            assert_that(
                [delivery.handler_name for delivery in deliveries],
                contains_inanyorder(AGENT_LIFECYCLE_EMAIL_HANDLER, PRODUCT_ANALYTICS_HANDLER),
            )
            # Delivery is always persisted PENDING; the immediate enqueue attempt right
            # after is best-effort (falls back to background reconciliation on failure),
            # so whether it's already ENQUEUED here depends on Redis being reachable.
            for delivery in deliveries:
                assert_that(delivery.status, is_in([EventDeliveryStatus.PENDING, EventDeliveryStatus.ENQUEUED]))


def test_update_agent_emits_updated_domain_event_with_field_changes():
    with given([*_GIVEN, there_is_an_agent(name="Old Name")]) as context:
        client: TestClient = context.client

        with when("I rename the agent"):
            response = client.patch(
                f"{_BASE}/{context.agent.id}",
                json={"name": "New Name"},
                headers=_auth(context),
            )

        with then("an agent.updated Domain Event carries the before/after name"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            messages = _outbox_messages(context)
            updated_events = [message for message in messages if message.event_name == AGENT_UPDATED]
            assert_that(len(updated_events), equal_to(1))
            field_changes = updated_events[0].payload["field_changes"]
            assert_that(field_changes["name"]["previous"], equal_to("Old Name"))
            assert_that(field_changes["name"]["new"], equal_to("New Name"))
            # Regression: actor_display must be the acting user's name, not the
            # ActorIdentity type string ("MEMBERSHIP"/"USER").
            assert_that(updated_events[0].payload["actor_display"], equal_to("Test User"))


def test_update_agent_with_no_tracked_field_change_emits_no_updated_event():
    with given([*_GIVEN, there_is_an_agent(), providers_accept_credentials()]) as context:
        client: TestClient = context.client

        with when("I patch the agent with only a secret, no tracked scalar field"):
            response = client.patch(
                f"{_BASE}/{context.agent.id}",
                json={"secrets": [{"provider": "jira", "content": _JIRA_CONTENT}]},
                headers=_auth(context),
            )

        with then("no agent.updated Domain Event is staged"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            messages = _outbox_messages(context)
            updated_events = [message for message in messages if message.event_name == AGENT_UPDATED]
            assert_that(len(updated_events), equal_to(0))


def test_delete_agent_emits_deleted_domain_event():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client

        with when("I delete the agent"):
            response = client.delete(f"{_BASE}/{context.agent.id}", headers=_auth(context))

        with then("an agent.deleted Domain Event is persisted"):
            assert_that(response.status_code, equal_to(status.HTTP_204_NO_CONTENT))
            messages = _outbox_messages(context)
            deleted_events = [message for message in messages if message.event_name == AGENT_DELETED]
            assert_that(len(deleted_events), equal_to(1))
            assert_that(deleted_events[0].payload["agent_id"], equal_to(str(context.agent.id)))
            assert_that(deleted_events[0].payload["actor_display"], equal_to("Test User"))


def test_patch_agent_add_secret_emits_secret_added_domain_event():
    with given([*_GIVEN, there_is_an_agent(), providers_accept_credentials()]) as context:
        client: TestClient = context.client

        with when("I add a jira secret"):
            response = client.patch(
                f"{_BASE}/{context.agent.id}",
                json={"secrets": [{"provider": "jira", "content": _JIRA_CONTENT}]},
                headers=_auth(context),
            )

        with then("an agent.secret.added Domain Event is persisted without secret content"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            messages = _outbox_messages(context)
            added_events = [message for message in messages if message.event_name == AGENT_SECRET_ADDED]
            assert_that(len(added_events), equal_to(1))
            assert_that(added_events[0].payload["provider"], equal_to("jira"))
            assert_that(added_events[0].payload, is_not(has_key("content")))
            assert_that(added_events[0].payload["actor_display"], equal_to("Test User"))


def test_patch_agent_update_secret_emits_secret_updated_domain_event():
    with given([*_GIVEN, there_is_an_agent(), providers_accept_credentials()]) as context:
        client: TestClient = context.client

        with when("I patch the same provider twice with different content"):
            client.patch(
                f"{_BASE}/{context.agent.id}",
                json={"secrets": [{"provider": "jira", "content": _JIRA_CONTENT}]},
                headers=_auth(context),
            )
            response = client.patch(
                f"{_BASE}/{context.agent.id}",
                json={"secrets": [{"provider": "jira", "content": {**_JIRA_CONTENT, "api_token": "new-tok"}}]},
                headers=_auth(context),
            )

        with then("an agent.secret.updated Domain Event is persisted"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            messages = _outbox_messages(context)
            updated_events = [message for message in messages if message.event_name == AGENT_SECRET_UPDATED]
            assert_that(len(updated_events), equal_to(1))
            assert_that(updated_events[0].payload["provider"], equal_to("jira"))


def test_patch_agent_remove_secret_emits_secret_removed_domain_event():
    with given([*_GIVEN, there_is_an_agent(), providers_accept_credentials()]) as context:
        client: TestClient = context.client

        with when("I add then remove a jira secret"):
            client.patch(
                f"{_BASE}/{context.agent.id}",
                json={"secrets": [{"provider": "jira", "content": _JIRA_CONTENT}]},
                headers=_auth(context),
            )
            response = client.patch(
                f"{_BASE}/{context.agent.id}",
                json={"removed_secret_providers": ["jira"]},
                headers=_auth(context),
            )

        with then("an agent.secret.removed Domain Event is persisted"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            messages = _outbox_messages(context)
            removed_events = [message for message in messages if message.event_name == AGENT_SECRET_REMOVED]
            assert_that(len(removed_events), equal_to(1))
            assert_that(removed_events[0].payload["provider"], equal_to("jira"))


def test_agent_updated_event_projects_to_durable_security_audit_record():
    with given([*_GIVEN, there_is_an_agent(name="Old Name")]) as context:
        client: TestClient = context.client

        with when("I rename the agent and the delivery is processed"):
            response = client.patch(
                f"{_BASE}/{context.agent.id}",
                json={"name": "New Name"},
                headers=_auth(context),
            )
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            outbox_repository = context.injector.get(OutboxMessageRepository)
            messages = _outbox_messages(context)
            updated_event = next(m for m in messages if m.event_name == AGENT_UPDATED)
            delivery = next(
                delivery
                for delivery in outbox_repository.list_deliveries_for_event(updated_event.event_id)
                if delivery.handler_name == SECURITY_AUDIT_HANDLER
            )
            outbox_repository.mark_delivery_enqueued(delivery.id)
            processed = context.injector.get(EventDeliveryProcessor).process(delivery.id)

        with then("a durable Security Audit Record is projected"):
            assert_that(processed, equal_to(True))
            audit_record = context.injector.get(SecurityAuditRepository).get_by_event_id(updated_event.event_id)
            assert_that(audit_record, is_not(none()))
            assert audit_record is not None
            assert_that(audit_record.action, equal_to(AGENT_UPDATED))
            assert_that(audit_record.subject_id, equal_to(str(context.agent.id)))


def test_stop_non_running_agent_returns_409():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        client: TestClient = context.client

        with when("I stop a non-running agent"):
            response = client.post(f"{_BASE}/{context.agent.id}/stop", headers=_auth(context))

        with then("it returns 409"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))


def test_stop_agent_no_auth_returns_401():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        client: TestClient = context.client

        with when("I stop an agent without a token"):
            response = client.post(f"{_BASE}/{context.agent.id}/stop")

        with then("it returns 401"):
            assert_that(response.status_code, equal_to(status.HTTP_401_UNAUTHORIZED))


def test_delete_agent_soft_deletes():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client
        agent_id = context.agent.id

        with when("I delete the agent"):
            response = client.delete(f"{_BASE}/{agent_id}", headers=_auth(context))

        with then("it returns 204 and the agent has deleted_at set"):
            assert_that(response.status_code, equal_to(status.HTTP_204_NO_CONTENT))

            repository: AgentRepository = context.injector.get(AgentRepository)
            from sqlmodel import Session, col, select

            from api.domains.agents.models import Agent

            with Session(repository.delegate.engine) as session:
                agent = session.exec(select(Agent).where(col(Agent.id) == agent_id)).first()
            assert agent is not None
            assert_that(agent.deleted_at, is_not(none()))


def test_delete_agent_removes_all_k8s_resources():
    with given(
        [
            *_GIVEN,
            there_is_an_agent(status=AgentStatus.RUNNING),
        ]
    ) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I delete a running agent"):
            response = client.delete(f"{_BASE}/{context.agent.id}", headers=_auth(context))

        with then("it returns 204 and all k8s resources were deleted"):
            assert_that(response.status_code, equal_to(status.HTTP_204_NO_CONTENT))
            k8s.delete_deployment.assert_called_once()
            k8s.delete_service.assert_called_once()
            k8s.delete_pvc.assert_called_once()
            k8s.delete_secret.assert_called_once()
            k8s.delete_config_map.assert_called_once()


def test_delete_agent_removes_the_runtime_material_of_its_deleted_bots():
    with given([*_GIVEN, there_is_an_agent(name="Parent", agent_type=AgentType.HERMES)]) as context:
        parent = context.agent
        there_is_an_agent(name="Live bot", agent_type=AgentType.HERMES, parent_agent_id=parent.id, bot_slot=1)(context)
        live_bot = context.agent
        there_is_an_agent(
            name="Deleted bot", agent_type=AgentType.HERMES, parent_agent_id=parent.id, bot_slot=2, deleted=True
        )(context)
        deleted_bot = context.agent
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I delete a Parent Agent that has a live Bot and a deleted one"):
            response = context.client.delete(f"{_BASE}/{parent.id}", headers=_auth(context))

        with then("the ConfigMap and Secret of both Bots are removed with the Parent's"):
            assert_that(response.status_code, equal_to(status.HTTP_204_NO_CONTENT))
            names = [f"agent-{parent.id}", f"agent-{live_bot.id}", f"agent-{deleted_bot.id}"]
            assert_that(_names(k8s.delete_config_map), contains_inanyorder(*names))
            assert_that(_names(k8s.delete_secret), contains_inanyorder(*names))


def test_delete_stopped_agent_still_removes_deployment():
    with given(
        [
            *_GIVEN,
            there_is_an_agent(status=AgentStatus.STOPPED),
        ]
    ) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I delete a stopped agent"):
            response = client.delete(f"{_BASE}/{context.agent.id}", headers=_auth(context))

        with then("it returns 204 and delete_deployment was still called"):
            assert_that(response.status_code, equal_to(status.HTTP_204_NO_CONTENT))
            k8s.delete_deployment.assert_called_once()


def test_deleted_agent_not_in_list():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client

        with when("I delete the agent then list agents"):
            client.delete(f"{_BASE}/{context.agent.id}", headers=_auth(context))
            response = client.get(_BASE, headers=_auth(context))

        with then("the list is empty"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json()["items"], equal_to([]))


def test_delete_agent_no_auth_returns_401():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client

        with when("I delete an agent without a token"):
            response = client.delete(f"{_BASE}/{context.agent.id}")

        with then("it returns 401"):
            assert_that(response.status_code, equal_to(status.HTTP_401_UNAUTHORIZED))


def test_create_agent_calls_litellm_generate_key():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        litellm: MagicMock = context.injector.get(LiteLLMClient)

        with when("I create an agent"):
            response = client.post(_BASE, json=_VALID_CREATE, headers=_auth(context))

        with then("LiteLLM generate_key was called once"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            agent_id = response.json()["id"]
            # the test uses _VALID_CREATE where name is "Test Agent"
            # Capped from the first call at the default Agent limit, and a team created
            # here would carry the Organization's (conftest: 25 and 100 per 30d).
            litellm.generate_key.assert_called_once_with(
                agent_id,
                _VALID_CREATE["name"],
                str(context.organization.id),
                max_budget=25.0,
                budget_duration="30d",
                team_budget=100.0,
                models=sorted(["openrouter/gpt-5-mini", *_PLATFORM_KEY_MODELS]),
            )
            litellm.delete_key.assert_not_called()
            litellm.block_key.assert_not_called()


def test_create_agent_with_a_model_lists_that_model_on_its_key():
    with given(_GIVEN) as context:
        litellm: MagicMock = context.injector.get(LiteLLMClient)

        with when("I create an agent with a model"):
            response = context.client.post(
                _BASE, json={**_VALID_CREATE, "model": "litellm/openrouter/openai/gpt-5-nano"}, headers=_auth(context)
            )

        with then("its key lists that model and the platform's"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(
                litellm.generate_key.call_args.kwargs["models"],
                equal_to(sorted(["openrouter/openai/gpt-5-nano", *_PLATFORM_KEY_MODELS])),
            )


def test_create_agent_litellm_failure_returns_503():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        litellm: MagicMock = context.injector.get(LiteLLMClient)
        litellm.generate_key.side_effect = LiteLLMError("down")

        with when("I create an agent but LiteLLM is down"):
            response = client.post(_BASE, json=_VALID_CREATE, headers=_auth(context))

        with then("it returns 503 and no agent was saved"):
            assert_that(response.status_code, equal_to(status.HTTP_503_SERVICE_UNAVAILABLE))
            repository: AgentRepository = context.injector.get(AgentRepository)
            from api.domains.agents.models import AgentFilter
            from api.domains.rbac.policy import AuthorizationScope
            from api.infrastructure.shared.models import Pagination

            _, total = repository.find_all_active(
                AuthorizationScope(organization_id=context.organization.id),
                AgentFilter(),
                Pagination(page=1, size=10),
            )
            assert_that(total, equal_to(0))


def test_create_agent_releases_litellm_key_when_persistence_fails():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        repository: AgentRepository = context.injector.get(AgentRepository)
        litellm: MagicMock = context.injector.get(LiteLLMClient)

        with patch.object(
            repository,
            "create_with_creator_access",
            side_effect=HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="persistence failed"),
        ):
            response = client.post(_BASE, json=_VALID_CREATE, headers=_auth(context))

        with then("the unowned key is deleted exactly once"):
            assert_that(response.status_code, equal_to(status.HTTP_500_INTERNAL_SERVER_ERROR))
            litellm.delete_key.assert_called_once_with(FAKE_LITELLM_KEY)
            litellm.block_key.assert_not_called()


def test_create_agent_blocks_key_when_litellm_deletion_reports_failure(caplog):
    with given(_GIVEN) as context:
        client: TestClient = context.client
        repository: AgentRepository = context.injector.get(AgentRepository)
        litellm: MagicMock = context.injector.get(LiteLLMClient)
        litellm.delete_key.return_value = False

        with patch.object(
            repository,
            "create_with_creator_access",
            side_effect=HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="persistence failed"),
        ):
            with caplog.at_level("WARNING"):
                response = client.post(_BASE, json=_VALID_CREATE, headers=_auth(context))

        with then("blocking is attempted and the plaintext key is absent from logs"):
            assert_that(response.status_code, equal_to(status.HTTP_500_INTERNAL_SERVER_ERROR))
            litellm.delete_key.assert_called_once_with(FAKE_LITELLM_KEY)
            litellm.block_key.assert_called_once_with(FAKE_LITELLM_KEY)
            assert_that(caplog.text, is_not(contains_string(FAKE_LITELLM_KEY)))


def test_create_agent_blocks_key_when_litellm_deletion_raises(caplog):
    with given(_GIVEN) as context:
        client: TestClient = context.client
        repository: AgentRepository = context.injector.get(AgentRepository)
        litellm: MagicMock = context.injector.get(LiteLLMClient)
        litellm.delete_key.side_effect = RuntimeError("remote delete failed")

        with patch.object(
            repository,
            "create_with_creator_access",
            side_effect=HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="persistence failed"),
        ):
            with caplog.at_level("WARNING"):
                response = client.post(_BASE, json=_VALID_CREATE, headers=_auth(context))

        with then("blocking is attempted after a deletion exception"):
            assert_that(response.status_code, equal_to(status.HTTP_500_INTERNAL_SERVER_ERROR))
            litellm.delete_key.assert_called_once_with(FAKE_LITELLM_KEY)
            litellm.block_key.assert_called_once_with(FAKE_LITELLM_KEY)
            assert_that(caplog.text, is_not(contains_string(FAKE_LITELLM_KEY)))


def test_create_agent_rolls_back_initial_resources_before_releasing_key():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        outbox: OutboxMessageRepository = context.injector.get(OutboxMessageRepository)
        litellm: MagicMock = context.injector.get(LiteLLMClient)

        with (
            patch.dict(
                "api.domains.agents.service.PROVIDER_VALIDATORS",
                {SecretProvider.JIRA: lambda _content: IntegrationValidationResult(valid=True)},
            ),
            patch.object(
                outbox,
                "stage",
                side_effect=[
                    None,
                    HTTPException(
                        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                        detail="secret persistence failed",
                    ),
                ],
            ),
        ):
            response = client.post(
                _BASE,
                json={
                    **_VALID_CREATE,
                    "secrets": [
                        {
                            "provider": "jira",
                            "content": {
                                "site_url": "https://acme.atlassian.net",
                                "email": "a@b.com",
                                "api_token": "jira-token",
                            },
                        }
                    ],
                },
                headers=_auth(context),
            )

        with then("the failed transaction leaves no Agent before key compensation"):
            assert_that(response.status_code, equal_to(status.HTTP_500_INTERNAL_SERVER_ERROR))
            litellm.delete_key.assert_called_once_with(FAKE_LITELLM_KEY)
            litellm.block_key.assert_not_called()
            assert_that(client.get(_BASE, headers=_auth(context)).json()["items"], equal_to([]))


def test_start_agent_injects_per_agent_key():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I start the agent"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("the secret is created with the per-agent LiteLLM key"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            call_kwargs = k8s.create_secret.call_args
            secret = call_kwargs.args[1]
            assert_that(secret.string_data["LITELLM_API_KEY"], equal_to(FAKE_LITELLM_KEY))


def test_delete_agent_calls_litellm_block_key():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client
        litellm: MagicMock = context.injector.get(LiteLLMClient)

        with when("I delete the agent"):
            response = client.delete(f"{_BASE}/{context.agent.id}", headers=_auth(context))

        with then("LiteLLM block_key was called once"):
            assert_that(response.status_code, equal_to(status.HTTP_204_NO_CONTENT))
            litellm.block_key.assert_called_once_with(FAKE_LITELLM_KEY)
            litellm.delete_key.assert_not_called()


def test_delete_agent_litellm_failure_still_returns_204():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client
        litellm: MagicMock = context.injector.get(LiteLLMClient)
        litellm.block_key.side_effect = Exception("timeout")

        with when("I delete the agent but LiteLLM key revocation fails"):
            response = client.delete(f"{_BASE}/{context.agent.id}", headers=_auth(context))

        with then("it still returns 204"):
            assert_that(response.status_code, equal_to(status.HTTP_204_NO_CONTENT))
            litellm.delete_key.assert_not_called()


def test_create_agent_with_model():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        payload = {**_VALID_CREATE, "model": "litellm/openrouter/gpt-5"}

        with when("I create an agent with a model"):
            response = client.post(_BASE, json=payload, headers=_auth(context))

        with then("it returns 201 with the model set"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(response.json()["model"], equal_to("litellm/openrouter/gpt-5"))


def test_create_agent_without_model_defaults_to_empty():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create an agent without specifying model"):
            response = client.post(_BASE, json=_VALID_CREATE, headers=_auth(context))

        with then("it returns 201 with model as empty string"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(response.json()["model"], equal_to(""))


def test_patch_agent_updates_model():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client

        with when("I patch the agent model"):
            response = client.patch(
                f"{_BASE}/{context.agent.id}",
                json={"model": "litellm/openrouter/gpt-5"},
                headers=_auth(context),
            )

        with then("it returns 200 with the updated model"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json()["model"], equal_to("litellm/openrouter/gpt-5"))


def test_start_agent_configmap_has_overlay():
    with given([*_GIVEN, there_is_an_agent(model="litellm/openrouter/gpt-5")]) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I start the agent"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("the ConfigMap contains the overlay with the correct model"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            import json

            config_map = k8s.create_config_map.call_args.args[1]
            overlay = json.loads(config_map.data["openclaw-config-overlay.json"])
            assert_that(
                overlay["agents"]["defaults"]["model"]["primary"],
                equal_to("litellm/openrouter/gpt-5"),
            )
            assert_that(
                overlay["models"]["providers"]["litellm"]["baseUrl"],
                equal_to("http://localhost:8090"),
            )


def _started_model_entry(context) -> dict:
    response = context.client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))
    assert_that(response.status_code, equal_to(status.HTTP_200_OK))
    config_map = context.injector.get(KubernetesClient).create_config_map.call_args.args[1]
    overlay = json.loads(config_map.data["openclaw-config-overlay.json"])
    [model] = overlay["models"]["providers"]["litellm"]["models"]
    return model


@pytest.mark.parametrize(
    ("catalogue", "declared"),
    [
        ([{"id": "openai/gpt-4o", "input_modalities": ["text", "image"]}], ["text", "image"]),
        ([{"id": "openai/gpt-4o", "input_modalities": ["text"]}], ["text"]),
        (OpenRouterError("down"), ["text"]),
    ],
)
def test_an_openclaw_agent_starts_with_image_input_only_when_its_model_is_known_to_accept_it(catalogue, declared):
    with given([*_GIVEN, there_is_an_agent(model="litellm/openrouter/openai/gpt-4o")]) as context:
        openrouter = context.injector.get(OpenRouterClient)
        reply = {"side_effect": catalogue} if isinstance(catalogue, Exception) else {"return_value": catalogue}

        with patch.object(openrouter, "list_models", **reply), when("I start the agent"):
            model = _started_model_entry(context)

        with then("the model entry declares what OpenRouter says the model takes"):
            assert_that(model["input"], equal_to(declared))


def test_start_agent_configmap_has_init_script():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I start the agent"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("the ConfigMap contains the init script"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            config_map = k8s.create_config_map.call_args.args[1]
            assert_that(config_map.data, has_key("init-openclaw.js"))


def test_start_agent_init_script_scrubs_legacy_provider_configuration():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I start a headless agent"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("the init script replaces channels and bindings wholesale"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            config_map = k8s.create_config_map.call_args.args[1]
            init_js = config_map.data["init-openclaw.js"]
            assert_that(init_js, contains_string("['channels']"))
            assert_that(init_js, contains_string("['bindings']"))
            assert_that(init_js, is_not(contains_string("PREINSTALLED_MSTEAMS")))


def test_start_agent_deployment_runs_init_script():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I start the agent"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("the Deployment command runs start.sh under tini"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            deployment = k8s.create_deployment.call_args.args[1]
            command = deployment.spec.template.spec.containers[0].command
            assert_that(command, equal_to(["/usr/bin/tini", "--", "sh", "/app/config/start.sh"]))


def test_start_agent_uses_default_model_when_empty():
    with given([*_GIVEN, there_is_an_agent(model="")]) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I start an agent with no model set"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("the overlay uses the default model from config"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            import json

            config_map = k8s.create_config_map.call_args.args[1]
            overlay = json.loads(config_map.data["openclaw-config-overlay.json"])
            assert_that(
                overlay["agents"]["defaults"]["model"]["primary"],
                equal_to("litellm/openrouter/gpt-5-mini"),
            )


def test_get_agent_template_returns_template():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client

        with when("I get the agent's template"):
            response = client.get(
                f"{_BASE}/{context.agent.id}/template/1",
                headers=_auth(context),
            )

        with then("it returns 200 with the full template"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            body = response.json()
            assert_that(body["version"], equal_to(1))
            assert_that(body["soul_md"], equal_to("# Soul\n\nTest soul."))
            assert_that(body["identity_md"], equal_to("# Identity\n\nTest identity."))
            assert_that(body["organization_id"], equal_to(str(context.organization.id)))
            assert_that(body, has_key("created_at"))
            assert_that(body, has_key("updated_at"))


def test_get_template_missing_version_returns_404():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client

        with when("I request a non-existent template version"):
            response = client.get(
                f"{_BASE}/{context.agent.id}/template/99",
                headers=_auth(context),
            )

        with then("it returns 404"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_get_template_for_deleted_agent_returns_404():
    with given([*_GIVEN, there_is_an_agent(deleted=True)]) as context:
        client: TestClient = context.client

        with when("I get the template of a deleted agent"):
            response = client.get(
                f"{_BASE}/{context.agent.id}/template/1",
                headers=_auth(context),
            )

        with then("it returns 404"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_get_agent_template_no_auth_returns_401():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client

        with when("I get a template without a token"):
            response = client.get(f"{_BASE}/{context.agent.id}/template/1")

        with then("it returns 401"):
            assert_that(response.status_code, equal_to(status.HTTP_401_UNAUTHORIZED))


def test_start_agent_configmap_and_headless_gateway_overlay_are_correct():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I start the agent"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        import json

        config_map = k8s.create_config_map.call_args.args[1]
        overlay = json.loads(config_map.data["openclaw-config-overlay.json"])

        with then("the runtime has no provider transport configuration"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(overlay["channels"], equal_to({}))
            assert_that(overlay["bindings"], equal_to([]))

        with then("the ConfigMap contains the runtime-neutral communications adapter"):
            assert_that("communications-runtime-adapter.py" in config_map.data, equal_to(True))

        with then("tools, memory, and the core/active-memory plugins are enabled"):
            assert_that(overlay["tools"]["profile"], equal_to("full"))
            assert_that(overlay["memory"], equal_to({"search": {"provider": "none"}}))
            assert_that(overlay["plugins"]["slots"]["memory"], equal_to("memory-core"))
            assert_that(overlay["plugins"]["entries"]["memory-core"]["enabled"], equal_to(True))
            assert_that(
                overlay["plugins"]["entries"]["active-memory"]["enabled"],
                equal_to(True),
            )

        with then("the ConfigMap contains all 8 template markdown files"):
            for key in (
                "SOUL.md",
                "IDENTITY.md",
                "USER.md",
                "TOOLS.md",
                "AGENTS.md",
                "BOOT.md",
                "BOOTSTRAP.md",
                "HEARTBEAT.md",
            ):
                assert_that(config_map.data, has_key(key))

        with then("soul_md and identity_md in the ConfigMap match the template"):
            assert_that(config_map.data["SOUL.md"], equal_to("# Soul\n\nTest soul."))
            assert_that(config_map.data["IDENTITY.md"], equal_to("# Identity\n\nTest identity."))


def test_start_agent_renders_template_placeholders():
    with given(
        [
            *_GIVEN,
            there_is_an_agent(
                name="Maya Bot",
                soul_md="# Soul of {{ agent_display_name }} ({{agent_name}})",
                tools_md="# Tools for {{ unknown_placeholder }}",
            ),
        ]
    ) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I start the agent"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        config_map = k8s.create_config_map.call_args.args[1]

        with then("known placeholders are rendered from the agent"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(
                config_map.data["SOUL.md"],
                equal_to("# Soul of Maya Bot (maya-bot)"),
            )

        with then("unknown placeholders pass through"):
            tools = config_map.data["TOOLS.md"]
            assert_that(tools, contains_string("{{ unknown_placeholder }}"))

        with then("the stored template keeps its raw placeholders"):
            template_repository: TemplateRepository = context.injector.get(TemplateRepository)
            stored = template_repository.get_pinned_template(context.agent)
            assert stored is not None
            assert_that(
                stored.soul_md,
                equal_to("# Soul of {{ agent_display_name }} ({{agent_name}})"),
            )


def test_get_agent_healthz_returns_ok_when_healthy():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        client: TestClient = context.client
        agent_id = context.agent.id

        with (
            when("the pod /healthz returns healthy"),
            patch.object(
                context.injector.get(KubernetesClient),
                "get_pod_readiness",
                return_value=("ready", None),
            ),
            patch.object(
                context.injector.get(KubernetesClient),
                "fetch_agent_healthz",
                return_value={"status": "ok"},
            ),
        ):
            response = client.get(f"{_BASE}/{agent_id}/healthz", headers=_auth(context))

        with then("the API returns 200 with status ok"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json()["status"], equal_to("ok"))


def test_get_agent_healthz_returns_503_when_pod_unreachable():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        client: TestClient = context.client
        agent_id = context.agent.id

        with (
            when("the pod is unreachable"),
            patch.object(
                context.injector.get(KubernetesClient),
                "get_pod_readiness",
                return_value=("ready", None),
            ),
            patch.object(
                context.injector.get(KubernetesClient),
                "fetch_agent_healthz",
                side_effect=RuntimeError("connection refused"),
            ),
        ):
            response = client.get(f"{_BASE}/{agent_id}/healthz", headers=_auth(context))

        with then("the API returns 503"):
            assert_that(response.status_code, equal_to(status.HTTP_503_SERVICE_UNAVAILABLE))


def test_get_agent_healthz_returns_initializing_when_pod_not_ready():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        client: TestClient = context.client
        agent_id = context.agent.id

        with (
            when("the pod is running but not yet ready"),
            patch.object(
                context.injector.get(KubernetesClient),
                "get_pod_readiness",
                return_value=("initializing", None),
            ),
        ):
            response = client.get(f"{_BASE}/{agent_id}/healthz", headers=_auth(context))

        with then("the API returns 200 with status initializing"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json()["status"], equal_to("initializing"))


def test_get_agent_healthz_returns_crashed_when_pod_has_crashed():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        client: TestClient = context.client
        agent_id = context.agent.id

        with (
            when("the pod is in CrashLoopBackOff"),
            patch.object(
                context.injector.get(KubernetesClient),
                "get_pod_readiness",
                return_value=("crashed", "CrashLoopBackOff"),
            ),
        ):
            response = client.get(f"{_BASE}/{agent_id}/healthz", headers=_auth(context))

        with then("the API returns 200 with status crashed"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json()["status"], equal_to("crashed"))


def test_get_agent_healthz_returns_409_when_agent_not_running():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.STOPPED)]) as context:
        client: TestClient = context.client
        agent_id = context.agent.id

        with when("the agent is stopped"):
            response = client.get(f"{_BASE}/{agent_id}/healthz", headers=_auth(context))

        with then("the API returns 409"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))


def _remember_agent(as_name: str):
    def step(context):
        setattr(context, as_name, context.agent)

    return step


def test_agents_health_reads_every_listed_agent_in_one_request():
    with given(
        [
            *_GIVEN,
            there_is_an_agent(name="Ready", status=AgentStatus.RUNNING),
            _remember_agent("ready"),
            there_is_an_agent(name="Booting", status=AgentStatus.RUNNING),
            _remember_agent("booting"),
            there_is_an_agent(name="Asleep", status=AgentStatus.STOPPED),
            _remember_agent("asleep"),
        ]
    ) as context:
        k8s = context.injector.get(KubernetesClient)
        ready_pod, booting_pod = f"agent-{context.ready.id}", f"agent-{context.booting.id}"

        with (
            when("I ask for the health of a page of Agents, one of them stopped and one unknown"),
            patch.object(
                k8s,
                "get_pods_readiness",
                return_value={ready_pod: ("ready", None), booting_pod: ("initializing", None)},
            ) as readiness,
            patch.object(k8s, "get_pod_readiness") as single_readiness,
            patch.object(k8s, "fetch_agent_healthz", return_value={"status": "ok"}) as healthz,
        ):
            response = context.client.get(
                f"{_BASE}/health",
                params={
                    "agent_ids": [str(a.id) for a in (context.ready, context.booting, context.asleep)] + [str(uuid7())]
                },
                headers=_auth(context),
            )

        with then("each running Agent gets its health, and the stopped and unknown ones are left out"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            by_id = {item["agent_id"]: item for item in response.json()}
            assert_that(sorted(by_id), equal_to(sorted([str(context.ready.id), str(context.booting.id)])))
            assert_that(by_id[str(context.ready.id)]["status"], equal_to("ok"))
            assert_that(by_id[str(context.booting.id)]["status"], equal_to("initializing"))

        with then("the pods' readiness comes from one cluster read, and only the ready pod is asked for its healthz"):
            assert_that(readiness.call_count, equal_to(1))
            assert_that(set(readiness.call_args.args[0]), equal_to({ready_pod, booting_pod}))
            assert_that(single_readiness.call_count, equal_to(0))
            assert_that([c.args[0] for c in healthz.call_args_list], equal_to([ready_pod]))


def test_agents_health_reports_an_unreachable_pod_without_failing_the_rest():
    with given(
        [
            *_GIVEN,
            there_is_an_agent(name="Reachable", status=AgentStatus.RUNNING),
            _remember_agent("reachable"),
            there_is_an_agent(name="Refused", status=AgentStatus.RUNNING),
            _remember_agent("refused"),
            there_is_an_agent(name="Timed out", status=AgentStatus.RUNNING),
            _remember_agent("timed_out"),
        ]
    ) as context:
        k8s = context.injector.get(KubernetesClient)
        pods = {a: f"agent-{getattr(context, a).id}" for a in ("reachable", "refused", "timed_out")}

        def healthz(pod, _namespace):
            if pod == pods["refused"]:
                raise RuntimeError("connection refused")
            if pod == pods["timed_out"]:
                raise TimeoutError("the cluster did not answer the port-forward lookup")
            return {"status": "ok"}

        with (
            when("one pod refuses its healthz and another fails in an unexpected way"),
            patch.object(k8s, "get_pods_readiness", return_value={pod: ("ready", None) for pod in pods.values()}),
            patch.object(k8s, "fetch_agent_healthz", side_effect=healthz),
        ):
            response = context.client.get(
                f"{_BASE}/health",
                params={"agent_ids": [str(getattr(context, a).id) for a in pods]},
                headers=_auth(context),
            )

        with then("those two read as error, with no reason to show, and the healthy one still reads ok"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            by_id = {item["agent_id"]: (item["status"], item["reason"]) for item in response.json()}
            assert_that(by_id[str(context.reachable.id)], equal_to(("ok", None)))
            assert_that(by_id[str(context.refused.id)], equal_to(("error", None)))
            assert_that(by_id[str(context.timed_out.id)], equal_to(("error", None)))


def test_a_read_only_api_key_can_read_agents_health():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        context.access_token = context.client.post(
            "/api/v1/auth/me/api-keys", headers=_auth(context), json={"name": "Read API", "access_mode": "READ_ONLY"}
        ).json()["token"]
        k8s = context.injector.get(KubernetesClient)
        pod = f"agent-{context.agent.id}"

        with (
            when("I read a list of Agents' health with a read-only API key"),
            patch.object(k8s, "get_pods_readiness", return_value={pod: ("ready", None)}),
            patch.object(k8s, "fetch_agent_healthz", return_value={"status": "ok"}),
        ):
            response = context.client.get(
                f"{_BASE}/health", params={"agent_ids": [str(context.agent.id)]}, headers=_auth(context)
            )

        with then("it is a read, so the key may make it"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json()[0]["status"], equal_to("ok"))


def _signed_in_as_a_member():
    """A plain Member: Owners and Admins hold implicit authority over every Agent, so access
    can only be withheld from someone whose authority comes from Agent Access."""

    def step(context):
        member_id = uuid7()
        there_is_a_user(
            id=member_id,
            email=f"member-health-{member_id}@example.com",
            role=OrganizationRole.MEMBER,
            organization_id=context.organization.id,
        )(context)
        there_is_an_access_token_for_user(member_id)(context)

    return step


def _a_role_with(context, permissions: set[PermissionKey]):
    repository: AgentRepository = context.injector.get(AgentRepository)
    role = AgentAccessRole(organization_id=context.organization.id, name=f"CUSTOM-{uuid7()}", is_system=False)
    repository.delegate.save(role)
    for permission in permissions:
        repository.delegate.save(
            AgentAccessRolePermission(role_id=role.id, permission_id=PERMISSION_ID_BY_KEY[permission])
        )
    return role.id


def test_agents_health_answers_only_for_agents_whose_activity_the_member_may_read():
    with given(
        [
            *_GIVEN,
            there_is_an_agent(name="Shared", status=AgentStatus.RUNNING),
            _remember_agent("shared"),
            there_is_an_agent(name="Seen, not read", status=AgentStatus.RUNNING),
            _remember_agent("seen_only"),
            there_is_an_agent(name="Private", status=AgentStatus.RUNNING),
            _remember_agent("private"),
            _signed_in_as_a_member(),
        ]
    ) as context:
        there_is_agent_access(agent_id=context.shared.id, access_role_id=AGENT_VIEWER_ROLE_ID)(context)
        there_is_agent_access(
            agent_id=context.seen_only.id, access_role_id=_a_role_with(context, {PermissionKey.AGENT_READ})
        )(context)
        k8s = context.injector.get(KubernetesClient)
        agents = (context.shared, context.seen_only, context.private)

        with (
            when("a Member asks about an Agent they view, one they only see, and one they have no access to"),
            patch.object(
                k8s, "get_pods_readiness", return_value={f"agent-{a.id}": ("ready", None) for a in agents}
            ) as readiness,
            patch.object(k8s, "fetch_agent_healthz", return_value={"status": "ok"}) as healthz,
        ):
            response = context.client.get(
                f"{_BASE}/health", params={"agent_ids": [str(a.id) for a in agents]}, headers=_auth(context)
            )

        with then("only the Agent whose activity they may read is answered, and only its pod is asked"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that([item["agent_id"] for item in response.json()], equal_to([str(context.shared.id)]))
            assert_that(set(readiness.call_args.args[0]), equal_to({f"agent-{context.shared.id}"}))
            assert_that([c.args[0] for c in healthz.call_args_list], equal_to([f"agent-{context.shared.id}"]))


def test_agents_health_does_not_wait_past_its_deadline_for_a_stuck_pod():
    with given(
        [
            *_GIVEN,
            there_is_an_agent(name="Quick", status=AgentStatus.RUNNING),
            _remember_agent("quick"),
            there_is_an_agent(name="Stuck", status=AgentStatus.RUNNING),
            _remember_agent("stuck"),
        ]
    ) as context:
        k8s = context.injector.get(KubernetesClient)
        quick_pod, stuck_pod = f"agent-{context.quick.id}", f"agent-{context.stuck.id}"
        release = threading.Event()

        def healthz(pod, _namespace):
            if pod == stuck_pod:
                release.wait(timeout=10)  # answers only once the test is done with it
            return {"status": "ok"}

        try:
            with (
                when("one pod takes far longer than the batch's deadline to answer"),
                patch("api.domains.agents.service._HEALTHZ_BATCH_DEADLINE_SECONDS", 0.5),
                patch.object(
                    k8s, "get_pods_readiness", return_value={quick_pod: ("ready", None), stuck_pod: ("ready", None)}
                ),
                patch.object(k8s, "fetch_agent_healthz", side_effect=healthz),
            ):
                started = time.monotonic()
                response = context.client.get(
                    f"{_BASE}/health",
                    params={"agent_ids": [str(context.quick.id), str(context.stuck.id)]},
                    headers=_auth(context),
                )
                elapsed = time.monotonic() - started
        finally:
            release.set()

        with then("the list answers at the deadline, the stuck pod as error and the quick one as ok"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(elapsed < 5, equal_to(True))
            by_id = {item["agent_id"]: (item["status"], item["reason"]) for item in response.json()}
            assert_that(by_id[str(context.quick.id)], equal_to(("ok", None)))
            assert_that(by_id[str(context.stuck.id)], equal_to(("error", None)))


def test_agents_health_needs_at_least_one_agent():
    with given(_GIVEN) as context:
        with when("I ask for the health of no Agents"):
            response = context.client.get(f"{_BASE}/health", headers=_auth(context))

        with then("the request is refused"):
            assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT))


def test_create_hermes_agent_returns_201_stopped_without_a_bundled_platform():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create a headless Hermes agent"):
            response = client.post(_BASE, json=_VALID_CREATE_HERMES, headers=_auth(context))

        with then("it returns 201 with agent_type hermes and status stopped"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            body = response.json()
            assert_that(body["agent_type"], equal_to("hermes"))
            assert_that(body, is_not(has_key("platform")))
            assert_that(body["status"], equal_to(AgentStatus.STOPPED.value))


def test_create_agent_defaults_to_openclaw_type():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create a Slack agent without specifying agent_type"):
            response = client.post(_BASE, json=_VALID_CREATE, headers=_auth(context))

        with then("agent_type defaults to openclaw"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(response.json()["agent_type"], equal_to("openclaw"))


def test_start_hermes_agent_uses_hermes_image_and_config():
    with given(
        [
            *_GIVEN_WITH_HERMES_IMAGE,
            there_is_an_agent(agent_type=AgentType.HERMES),
        ]
    ) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I start a Hermes agent"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("it returns 200 with status RUNNING"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json()["status"], equal_to(AgentStatus.RUNNING.value))
        with then("the deployment uses the Hermes image"):
            deployment = k8s.create_deployment.call_args.args[1]
            assert_that(
                deployment.spec.template.spec.containers[0].image,
                equal_to("nousresearch/hermes-agent:v1.0"),
            )
        with then("all k8s resources were created"):
            k8s.create_config_map.assert_called_once()
            k8s.create_secret.assert_called_once()
            k8s.create_pvc.assert_called_once()
            k8s.create_service.assert_called_once()
            k8s.create_deployment.assert_called_once()


def test_start_hermes_agent_configmap_has_hermes_config():
    import yaml as _yaml

    with given([*_GIVEN_WITH_HERMES_IMAGE, there_is_an_agent(agent_type=AgentType.HERMES)]) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I start a Hermes agent"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("the ConfigMap contains hermes-config.yaml with correct model"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            config_map = k8s.create_config_map.call_args.args[1]
            assert_that(config_map.data, has_key("hermes-config.yaml"))
            cfg = _yaml.safe_load(config_map.data["hermes-config.yaml"])
            assert_that(cfg["model"]["base_url"], equal_to("http://localhost:8090"))
            assert_that(cfg["display"]["platforms"], equal_to({}))
            assert_that(
                cfg["plugins"]["enabled"],
                equal_to(["telemetry-push", "agentbarn-tasks", "agentbarn-workflows", "agentbarn-notices"]),
            )
            assert_that(cfg, is_not(has_key("slack")))

        with then("the ConfigMap has the headless runtime adapter"):
            assert_that(config_map.data, has_key("start.sh"))
            assert_that(config_map.data, has_key("healthz-server.py"))
            assert_that(config_map.data, has_key("communications-runtime-adapter.py"))
            assert_that(
                any("allowlist" in key or "deny-dms" in key for key in config_map.data),
                equal_to(False),
            )

        with then("SOUL.md has the bootloader footer appended"):
            soul = config_map.data["SOUL.md"]
            assert_that(soul, contains_string("# Soul\n\nTest soul."))
            assert_that(soul, contains_string("/workspace/IDENTITY.md"))

        with then("BOOTSTRAP.md is absent from the ConfigMap"):
            assert_that(config_map.data, is_not(has_key("BOOTSTRAP.md")))


def _native_discord_connection(context) -> None:
    delegate: PostgresRepositoryDelegate = context.injector.get(PostgresRepositoryDelegate)
    delegate.save(
        CommunicationConnection(
            organization_id=context.agent.organization_id,
            agent_id=context.agent.id,
            platform_key="discord",
            display_name="Native Discord",
            settings={
                "allowed_channel_ids": ["channel-1"],
                "allowed_user_ids": ["user-1"],
                "allowed_role_ids": ["role-1"],
                "allow_all_users": False,
                "require_mention": False,
                "home_channel_id": "channel-home",
            },
            credentials_encrypted=encrypt_token(json.dumps({"bot_token": "discord-token"}), TEST_ENCRYPTION_KEY),
        )
    )


def test_start_hermes_agent_listens_in_chosen_rooms() -> None:
    import yaml as _yaml

    def _connections(context) -> None:
        delegate: PostgresRepositoryDelegate = context.injector.get(PostgresRepositoryDelegate)
        for platform_key, settings, credentials in (
            (
                "discord",
                {"allowed_channel_ids": ["channel-1"], "listen_in_channel_ids": ["channel-1"]},
                {"bot_token": "discord-token"},
            ),
            (
                "slack",
                {"group_policy": "allowlist", "channel_ids": ["C1"], "listen_in_channel_ids": ["C1"]},
                {"bot_token": "xoxb-token", "app_token": "xapp-token"},
            ),
            (
                "telegram",
                {"allowed_chat_ids": ["-1001"], "listen_in_chat_ids": ["-1001"]},
                {"bot_token": "123:telegram-token"},
            ),
        ):
            delegate.save(
                CommunicationConnection(
                    organization_id=context.agent.organization_id,
                    agent_id=context.agent.id,
                    platform_key=platform_key,
                    display_name=f"Native {platform_key}",
                    settings=settings,
                    credentials_encrypted=encrypt_token(json.dumps(credentials), TEST_ENCRYPTION_KEY),
                )
            )

    with given([*_GIVEN_WITH_HERMES_IMAGE, there_is_an_agent(agent_type=AgentType.HERMES), _connections]) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I start a Hermes Agent whose Connections list listen-in rooms"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("each platform listens in its rooms and the guard is enabled"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            cfg = _yaml.safe_load(k8s.create_config_map.call_args.args[1].data["hermes-config.yaml"])
            assert_that(cfg["discord"]["free_response_channels"], equal_to(["channel-1"]))
            assert_that(cfg["slack"]["free_response_channels"], equal_to(["C1"]))
            assert_that(cfg["telegram"]["free_response_chats"], equal_to(["-1001"]))
            assert_that(cfg["plugins"]["enabled"], has_item("agentbarn-listen-in"))


def test_start_hermes_agent_lets_allowed_slack_bots_mention_it() -> None:
    def _connection(context) -> None:
        credentials = {"bot_token": "xoxb-token", "app_token": "xapp-token"}
        context.injector.get(PostgresRepositoryDelegate).save(
            CommunicationConnection(
                organization_id=context.agent.organization_id,
                agent_id=context.agent.id,
                platform_key="slack",
                display_name="Native slack",
                settings={"group_policy": "open", "bot_policy": "allowlist", "allowed_bot_ids": ["U0BOT1"]},
                credentials_encrypted=encrypt_token(json.dumps(credentials), TEST_ENCRYPTION_KEY),
            )
        )

    with given([*_GIVEN_WITH_HERMES_IMAGE, there_is_an_agent(agent_type=AgentType.HERMES), _connection]) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I start a Hermes Agent whose Slack Connection allows a bot"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("Hermes accepts mentions from bots and the plugin gets the list"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            cfg = yaml.safe_load(k8s.create_config_map.call_args.args[1].data["hermes-config.yaml"])
            assert_that(cfg["platforms"]["slack"]["extra"]["allow_bots"], equal_to("mentions"))
            secrets = [call.args[1].string_data or {} for call in k8s.create_secret.call_args_list]
            assert_that(
                [s["AGENTBARN_SLACK_ALLOWED_BOTS"] for s in secrets if "SLACK_BOT_TOKEN" in s], equal_to(["U0BOT1"])
            )


def test_start_hermes_agent_with_require_mention_off_still_listens_in() -> None:
    import yaml as _yaml

    def _connection(context) -> None:
        context.injector.get(PostgresRepositoryDelegate).save(
            CommunicationConnection(
                organization_id=context.agent.organization_id,
                agent_id=context.agent.id,
                platform_key="discord",
                display_name="Native Discord",
                settings={"allow_all_users": True, "require_mention": False, "listen_in_channel_ids": ["channel-1"]},
                credentials_encrypted=encrypt_token(json.dumps({"bot_token": "discord-token"}), TEST_ENCRYPTION_KEY),
            )
        )

    with given([*_GIVEN_WITH_HERMES_IMAGE, there_is_an_agent(agent_type=AgentType.HERMES), _connection]) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I start a Hermes Agent with Require @mention off and a listen-in channel"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("other channels answer without a mention and the listen-in channel stays guarded"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            cfg = _yaml.safe_load(k8s.create_config_map.call_args.args[1].data["hermes-config.yaml"])
            assert_that(cfg["discord"]["require_mention"], equal_to(False))
            assert_that(cfg["discord"]["thread_require_mention"], equal_to(False))
            assert_that(cfg["discord"]["free_response_channels"], equal_to(["channel-1"]))
            assert_that(cfg["plugins"]["enabled"], has_item("agentbarn-listen-in"))


def test_start_hermes_agent_runs_discord_in_the_native_gateway() -> None:
    import yaml as _yaml

    with given(
        [
            *_GIVEN_WITH_HERMES_IMAGE,
            there_is_an_agent(agent_type=AgentType.HERMES),
            _native_discord_connection,
        ]
    ) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I start a Hermes Agent with a native Discord Connection"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("Hermes owns Discord transport and receives its native authorization gates"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            config_map = k8s.create_config_map.call_args.args[1]
            cfg = _yaml.safe_load(config_map.data["hermes-config.yaml"])
            assert_that(cfg["discord"], equal_to({"require_mention": False, "thread_require_mention": False}))
            assert_that(cfg["plugins"]["enabled"], has_item("agentbarn-observer"))

            secret = k8s.create_secret.call_args.args[1].string_data
            assert_that(secret["DISCORD_BOT_TOKEN"], equal_to("discord-token"))
            assert_that(secret["DISCORD_ALLOW_ALL_USERS"], equal_to("false"))
            assert_that(secret["DISCORD_ALLOWED_CHANNELS"], equal_to("channel-1"))
            assert_that(secret["DISCORD_ALLOWED_USERS"], equal_to("user-1"))
            assert_that(secret["DISCORD_ALLOWED_ROLES"], equal_to("role-1"))
            assert_that(secret["DISCORD_HOME_CHANNEL"], equal_to("channel-home"))
            assert_that("AGENTBARN_DISCORD_POLICY" in secret, equal_to(False))


def _native_telegram_connection(context) -> None:
    delegate: PostgresRepositoryDelegate = context.injector.get(PostgresRepositoryDelegate)
    delegate.save(
        CommunicationConnection(
            organization_id=context.agent.organization_id,
            agent_id=context.agent.id,
            platform_key="telegram",
            display_name="Native Telegram",
            settings={
                "allowed_chat_ids": ["-1001"],
                "dm_policy": "allowlist",
                "allowed_user_ids": ["111"],
                "home_channel_id": "-1009",
            },
            credentials_encrypted=encrypt_token(json.dumps({"bot_token": "123:telegram-token"}), TEST_ENCRYPTION_KEY),
        )
    )


def test_start_hermes_agent_runs_telegram_in_the_native_gateway() -> None:
    import yaml as _yaml

    with given(
        [
            *_GIVEN_WITH_HERMES_IMAGE,
            there_is_an_agent(agent_type=AgentType.HERMES),
            _native_telegram_connection,
        ]
    ) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I start a Hermes Agent with a native Telegram Connection"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("Hermes owns Telegram transport, requires group mentions, and keeps the Connection's gates"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            config_map = k8s.create_config_map.call_args.args[1]
            cfg = _yaml.safe_load(config_map.data["hermes-config.yaml"])
            assert_that(cfg["telegram"], equal_to({"unauthorized_dm_behavior": "ignore"}))
            assert_that(cfg["plugins"]["enabled"], has_item("agentbarn-observer"))

            secret = k8s.create_secret.call_args.args[1].string_data
            assert_that(secret["TELEGRAM_BOT_TOKEN"], equal_to("123:telegram-token"))
            assert_that(secret["TELEGRAM_REQUIRE_MENTION"], equal_to("true"))
            assert_that(secret["TELEGRAM_ALLOWED_CHATS"], equal_to("-1001"))
            assert_that(secret["TELEGRAM_ALLOWED_USERS"], equal_to("111"))
            assert_that(secret["TELEGRAM_HOME_CHANNEL"], equal_to("-1009"))


def _runtime_teams_connection(context) -> None:
    delegate: PostgresRepositoryDelegate = context.injector.get(PostgresRepositoryDelegate)
    delegate.save(
        CommunicationConnection(
            organization_id=context.agent.organization_id,
            agent_id=context.agent.id,
            platform_key="teams",
            display_name="Runtime Teams",
            settings={"dm_policy": "allowlist", "dm_user_ids": ["aad-user"], "home_channel_id": "19:home"},
            credentials_encrypted=encrypt_token(
                json.dumps({"app_id": "teams-app", "app_password": "teams-secret", "tenant_id": "teams-tenant"}),
                TEST_ENCRYPTION_KEY,
            ),
        )
    )


def test_start_hermes_agent_runs_teams_in_the_runtime_transport() -> None:
    import yaml as _yaml

    with given(
        [
            *_GIVEN_WITH_HERMES_IMAGE,
            there_is_an_agent(agent_type=AgentType.HERMES),
            _runtime_teams_connection,
        ]
    ) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I start a Hermes Agent with a runtime-owned Teams Connection"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("Hermes owns Teams while the public relay remains on Agent Barn"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            config_map = k8s.create_config_map.call_args.args[1]
            cfg = _yaml.safe_load(config_map.data["hermes-config.yaml"])
            assert_that(cfg["plugins"]["enabled"], has_item("agentbarn-observer"))
            assert_that(cfg["display"]["platforms"]["teams"]["tool_progress"], equal_to("off"))

            secret = k8s.create_secret.call_args.args[1].string_data
            assert_that(secret["TEAMS_CLIENT_ID"], equal_to("teams-app"))
            assert_that(secret["TEAMS_CLIENT_SECRET"], equal_to("teams-secret"))
            assert_that(secret["TEAMS_TENANT_ID"], equal_to("teams-tenant"))
            assert_that(secret["TEAMS_HOME_CHANNEL"], equal_to("19:home"))
            service = k8s.create_service.call_args.args[1]
            assert_that([port.name for port in service.spec.ports], has_item("webhook"))


def _native_slack_connection(context) -> None:
    delegate: PostgresRepositoryDelegate = context.injector.get(PostgresRepositoryDelegate)
    delegate.save(
        CommunicationConnection(
            organization_id=context.agent.organization_id,
            agent_id=context.agent.id,
            platform_key="slack",
            display_name="Native Slack",
            settings={
                "channel_ids": ["C1"],
                "group_policy": "allowlist",
                "dm_policy": "off",
                "bot_policy": "allowlist",
                "allowed_bot_ids": ["U0BOT1"],
            },
            credentials_encrypted=encrypt_token(
                json.dumps({"bot_token": "xoxb-token", "app_token": "xapp-token"}), TEST_ENCRYPTION_KEY
            ),
        )
    )


def test_start_openclaw_agent_runs_chat_platforms_in_the_native_gateway() -> None:
    with given(
        [
            *_GIVEN_WITH_HERMES_IMAGE,
            there_is_an_agent(),
            _native_slack_connection,
            _native_discord_connection,
            _native_telegram_connection,
            _runtime_teams_connection,
        ]
    ) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I start an OpenClaw Agent with native chat platform Connections"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("OpenClaw owns every transport with the Connections' gates and tokens"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            config_map = k8s.create_config_map.call_args.args[1]
            overlay = json.loads(config_map.data["openclaw-config-overlay.json"])
            assert_that(overlay["channels"]["slack"]["channels"], equal_to({"C1": {"enabled": True}}))
            assert_that(overlay["channels"]["slack"]["dmPolicy"], equal_to("disabled"))
            assert_that(overlay["channels"]["slack"]["allowBots"], equal_to("mentions"))
            assert_that(
                overlay["plugins"]["entries"]["agentbarn-slack-access"]["config"],
                equal_to({"agents": {"main": {"policy": "allowlist", "allowed": ["U0BOT1"]}}}),
            )
            assert_that(overlay["channels"]["discord"]["guilds"]["*"]["users"], equal_to(["user-1"]))
            assert_that(overlay["channels"]["telegram"]["groups"], equal_to({"-1001": {"requireMention": True}}))
            assert_that(overlay["channels"]["telegram"]["defaultTo"], equal_to("-1009"))
            assert_that(overlay["channels"]["msteams"].get("appPassword"), equal_to(None))
            assert_that(overlay["channels"]["msteams"]["webhook"], equal_to({"port": 3978, "path": "/api/messages"}))
            assert_that(overlay["plugins"]["allow"], has_item("agentbarn-observer"))
            assert_that(config_map.data, has_key("agentbarn-observer-index.js"))
            assert_that("xoxb-token" in config_map.data["openclaw-config-overlay.json"], equal_to(False))

            secret = k8s.create_secret.call_args.args[1].string_data
            assert_that(secret["SLACK_BOT_TOKEN"], equal_to("xoxb-token"))
            assert_that(secret["SLACK_APP_TOKEN"], equal_to("xapp-token"))
            assert_that(secret["DISCORD_BOT_TOKEN"], equal_to("discord-token"))
            assert_that(secret["TELEGRAM_BOT_TOKEN"], equal_to("123:telegram-token"))
            assert_that(secret["MSTEAMS_APP_PASSWORD"], equal_to("teams-secret"))
            assert_that(secret["AGENTBARN_NATIVE_CHANNELS"], equal_to("slack,discord,telegram,msteams"))
            service = k8s.create_service.call_args.args[1]
            assert_that([port.name for port in service.spec.ports], has_item("webhook"))


def _whatsapp_connection(mode: str):
    def step(context) -> None:
        delegate: PostgresRepositoryDelegate = context.injector.get(PostgresRepositoryDelegate)
        delegate.save(
            CommunicationConnection(
                organization_id=context.agent.organization_id,
                agent_id=context.agent.id,
                platform_key="whatsapp",
                display_name="WhatsApp",
                settings={"mode": mode, "dm_policy": "allowlist", "allowed_numbers": ["15551234567"]},
                credentials_encrypted=encrypt_token(json.dumps({}), TEST_ENCRYPTION_KEY),
            )
        )

    return step


def test_start_openclaw_agent_installs_whatsapp_and_maps_the_connection() -> None:
    with given([*_GIVEN_WITH_HERMES_IMAGE, there_is_an_agent(), _whatsapp_connection("bot")]) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I start an OpenClaw Agent with a WhatsApp Connection"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("the gateway installs the WhatsApp plugin and answers only the allowed number"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            overlay = json.loads(k8s.create_config_map.call_args.args[1].data["openclaw-config-overlay.json"])
            assert_that(overlay["channels"]["whatsapp"]["dmPolicy"], equal_to("allowlist"))
            assert_that(overlay["channels"]["whatsapp"]["allowFrom"], equal_to(["+15551234567"]))
            assert_that(overlay["channels"]["whatsapp"]["selfChatMode"], equal_to(False))
            secret = k8s.create_secret.call_args.args[1].string_data
            assert_that(secret["AGENTBARN_NATIVE_CHANNELS"].split(","), has_item("whatsapp"))


def test_start_hermes_agent_runs_whatsapp_in_self_chat_mode() -> None:
    with given(
        [*_GIVEN_WITH_HERMES_IMAGE, there_is_an_agent(agent_type=AgentType.HERMES), _whatsapp_connection("self_chat")]
    ) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I start a Hermes Agent with a Self Chat WhatsApp Connection"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("the bridge runs in self-chat mode and replies carry the robot marker"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            import yaml

            cfg = yaml.safe_load(k8s.create_config_map.call_args.args[1].data["hermes-config.yaml"])
            assert_that(cfg["platforms"]["whatsapp"]["extra"]["reply_prefix"], equal_to("🤖 "))
            secret = k8s.create_secret.call_args.args[1].string_data
            assert_that(secret["WHATSAPP_MODE"], equal_to("self-chat"))
            assert_that(secret["WHATSAPP_ENABLED"], equal_to("true"))


@pytest.mark.parametrize(
    "agent_type,workspace",
    [(AgentType.OPENCLAW, "/home/node/.openclaw/workspace"), (AgentType.HERMES, "/workspace")],
)
def test_start_agent_with_native_chat_connection_tells_it_how_to_send_files(agent_type, workspace) -> None:
    with given([*_GIVEN_WITH_HERMES_IMAGE, there_is_an_agent(agent_type=agent_type), _native_slack_connection]) as (
        context
    ):
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("an Agent with a native Slack Connection and no file-producing skill starts"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("AGENTS.md explains how to attach a file, since any reply can carry one"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            agents_md = k8s.create_config_map.call_args.args[1].data["AGENTS.md"]
            assert_that(agents_md, contains_string("MEDIA:<absolute path>"))

        with then("the example path is inside that runtime's workspace, where it can read files"):
            assert_that(agents_md, contains_string(f"\nMEDIA:{workspace}/q1-report.xlsx\n"))


def test_start_agent_without_native_chat_connection_does_not_promise_file_delivery() -> None:
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("an Agent reachable only through gateway-owned Connections starts"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("AGENTS.md does not tell it to attach files the gateway would drop"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            agents_md = k8s.create_config_map.call_args.args[1].data["AGENTS.md"]
            assert_that(agents_md, is_not(contains_string("MEDIA:")))


_WITH_ARTIFACT_STORAGE = set_env_variable({"ARTIFACT_S3_ENDPOINT_URL": "http://garage.invalid"})


@pytest.mark.parametrize("agent_type", [AgentType.OPENCLAW, AgentType.HERMES])
def test_start_agent_with_native_chat_connection_attaches_files_before_offering_links(agent_type) -> None:
    with given(
        [
            _WITH_ARTIFACT_STORAGE,
            *_GIVEN_WITH_HERMES_IMAGE,
            there_is_an_agent(agent_type=agent_type),
            _native_slack_connection,
        ]
    ) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("an Agent with artifact storage and a native Slack Connection starts"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("its file section attaches the file and keeps download links for when they are asked for"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            agents_md = k8s.create_config_map.call_args.args[1].data["AGENTS.md"]
            assert_that(agents_md, contains_string("MEDIA:<absolute path>"))
            assert_that(agents_md, contains_string('attach it to your reply as "Sending Files" says'))
            assert_that(agents_md, contains_string("only when someone asks for a download link"))


def test_start_agent_without_native_chat_connection_delivers_files_as_links() -> None:
    with given([_WITH_ARTIFACT_STORAGE, *_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("an Agent with artifact storage, reachable only through gateway-owned Connections, starts"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("its file section publishes the file and replies with a download link"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            agents_md = k8s.create_config_map.call_args.args[1].data["AGENTS.md"]
            assert_that(
                agents_md, contains_string("publish it with `/usr/local/bin/agentbarn-artifacts upload <file>`.")
            )
            assert_that(agents_md, is_not(contains_string('"Sending Files"')))


@pytest.mark.parametrize(
    "approval_mode,runtime_mode",
    [
        (CommandApprovalMode.MANUAL, "manual"),
        (CommandApprovalMode.AUTO, "smart"),
        (CommandApprovalMode.OFF, "off"),
    ],
)
def test_start_hermes_agent_carries_the_chosen_approval_mode_to_the_runtime(approval_mode, runtime_mode):
    import yaml as _yaml

    with given(
        [*_GIVEN_WITH_HERMES_IMAGE, there_is_an_agent(agent_type=AgentType.HERMES, approval_mode=approval_mode)]
    ) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I start the Hermes agent"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("the runtime config and the adapter both receive the chosen mode"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            config_map = k8s.create_config_map.call_args.args[1]
            cfg = _yaml.safe_load(config_map.data["hermes-config.yaml"])
            assert_that(cfg["approvals"]["mode"], equal_to(runtime_mode))
            _, secret = k8s.create_secret.call_args.args
            assert_that(secret.string_data["APPROVAL_MODE"], equal_to(approval_mode.value))


def test_start_openclaw_agent_gives_the_approvals_plugin_the_chosen_mode():
    with given([*_GIVEN, there_is_an_agent(approval_mode=CommandApprovalMode.MANUAL)]) as context:
        k8s: MagicMock = context.injector.get(KubernetesClient)

        response = context.client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
        overlay = json.loads(k8s.create_config_map.call_args.args[1].data["openclaw-config-overlay.json"])
        assert_that(
            overlay["plugins"]["entries"]["agentbarn-approvals"]["config"], equal_to({"modes": {"main": "manual"}})
        )


def test_start_hermes_agent_deployment_has_workspace_volume():
    with given([*_GIVEN_WITH_HERMES_IMAGE, there_is_an_agent(agent_type=AgentType.HERMES)]) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I start a Hermes agent"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("the deployment mounts /opt/data and /workspace"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            deployment = k8s.create_deployment.call_args.args[1]
            mounts = {m.mount_path: m for m in deployment.spec.template.spec.containers[0].volume_mounts}
            assert_that("/opt/data" in mounts, equal_to(True))
            assert_that("/workspace" in mounts, equal_to(True))

        with then("the workspace persists on the agent PVC, not an emptyDir"):
            # AF-215: /workspace is a subPath of the per-agent PVC so files the
            # agent writes to its cwd survive restarts.
            assert_that(mounts["/workspace"].name, equal_to("data"))
            assert_that(mounts["/workspace"].sub_path, equal_to("workspace"))
            volumes = deployment.spec.template.spec.volumes
            empty_dirs = [v for v in volumes if v.empty_dir is not None]
            assert_that(len(empty_dirs), equal_to(0))


def test_existing_agent_rows_backfill_to_openclaw():
    with given([*_GIVEN, there_is_an_agent(name="Legacy Agent")]) as context:
        repository: AgentRepository = context.injector.get(AgentRepository)

        with when("I read an agent created without an explicit agent_type"):
            agent = repository.get_by_id(context.agent.id)

        with then("agent_type is openclaw (server_default applied)"):
            assert agent is not None
            assert_that(agent.agent_type, equal_to(AgentType.OPENCLAW))


# ---------------------------------------------------------------------------
# Slack token validation — unhappy paths
# ---------------------------------------------------------------------------


def test_create_agent_with_valid_skill_assigns_it():
    with given([*_GIVEN, there_is_a_skill(name="My Skill")]) as context:
        client: TestClient = context.client
        payload = {**_VALID_CREATE, "skill_ids": [str(context.skill.id)]}

        with when("I create an agent with a valid skill"):
            response = client.post(_BASE, json=payload, headers=_auth(context))

        with then("it returns 201, the skill is persisted and present in the response"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            body = response.json()
            repository: AgentRepository = context.injector.get(AgentRepository)
            from uuid import UUID

            agent_skills = repository.get_skills_for_agent(UUID(body["id"]))
            assert_that(len(agent_skills), equal_to(1))
            assert_that(agent_skills[0].skill_id, equal_to(context.skill.id))
            assert_that(len(body["skills"]), equal_to(1))
            assert_that(body["skills"][0]["id"], equal_to(str(context.skill.id)))
            assert_that(body["skills"][0]["name"], equal_to("My Skill"))


def _publish_skill_version(client: TestClient, context, content: str) -> None:
    """Draft -> update -> publish a new skill version through the public API."""
    skill_base = f"/api/v1/organizations/{context.organization.id}/skills/{context.skill.id}"
    client.post(f"{skill_base}/draft", headers=_auth(context))
    client.patch(
        f"{skill_base}/draft",
        json={"files": [{"path": "SKILL.md", "content": content}]},
        headers=_auth(context),
    )
    client.post(f"{skill_base}/draft/publish", headers=_auth(context))


def test_create_agent_pins_skill_to_latest_by_default():
    with given([*_GIVEN, there_is_a_skill(name="My Skill")]) as context:
        client: TestClient = context.client
        payload = {**_VALID_CREATE, "skill_ids": [str(context.skill.id)]}

        with when("I create an agent with a skill and no explicit version"):
            response = client.post(_BASE, json=payload, headers=_auth(context))

        with then("the skill is pinned to its latest version and the read exposes it"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            body = response.json()
            assert_that(body["skills"][0]["version"], equal_to(1))
            repository: AgentRepository = context.injector.get(AgentRepository)
            from uuid import UUID

            agent_skills = repository.get_skills_for_agent(UUID(body["id"]))
            assert_that(agent_skills[0].pinned_version, equal_to(1))


def test_create_agent_pins_skill_to_explicit_version():
    with given([*_GIVEN, there_is_a_skill(name="My Skill")]) as context:
        client: TestClient = context.client
        _publish_skill_version(client, context, "# v2")

        with when("I create an agent pinning the skill to version 1"):
            payload = {
                **_VALID_CREATE,
                "skill_ids": [str(context.skill.id)],
                "skill_versions": [{"skill_id": str(context.skill.id), "version": 1}],
            }
            response = client.post(_BASE, json=payload, headers=_auth(context))

        with then("the skill is pinned to version 1 even though v2 is latest"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(response.json()["skills"][0]["version"], equal_to(1))


def test_create_agent_with_invalid_skill_version_returns_404_and_leaves_no_partial_state():
    with given([*_GIVEN, there_is_a_skill(name="My Skill"), providers_accept_credentials()]) as context:
        client: TestClient = context.client
        litellm: MagicMock = context.injector.get(LiteLLMClient)
        payload = {
            **_VALID_CREATE,
            "skill_ids": [str(context.skill.id)],
            "skill_versions": [{"skill_id": str(context.skill.id), "version": 99}],
        }

        with when("I create an agent pinning a version that was never published"):
            response = client.post(_BASE, json=payload, headers=_auth(context))

        with then("it returns 404 and no agent is persisted"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))
            litellm.generate_key.assert_not_called()
            agents = client.get(_BASE, headers=_auth(context)).json()["items"]
            assert_that(len(agents), equal_to(0))


def test_create_agent_with_skill_pin_for_unassigned_skill_returns_400():
    with given([*_GIVEN, there_is_a_skill(name="My Skill")]) as context:
        client: TestClient = context.client
        payload = {
            **_VALID_CREATE,
            "skill_ids": [],
            "skill_versions": [{"skill_id": str(context.skill.id), "version": 1}],
        }

        with when("I create an agent pinning a skill it doesn't assign"):
            response = client.post(_BASE, json=payload, headers=_auth(context))

        with then("it returns 400"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))


def test_update_agent_rejects_a_skill_that_is_added_and_removed_together():
    with given([*_GIVEN, there_is_an_agent(), there_is_a_skill(name="Contradictory Skill")]) as context:
        response = context.client.patch(
            f"{_BASE}/{context.agent.id}",
            json={
                "skill_ids": [str(context.skill.id)],
                "removed_skill_ids": [str(context.skill.id)],
            },
            headers=_auth(context),
        )

        assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_ENTITY))


def test_update_agent_re_pins_existing_skill_to_newer_version():
    with given(
        [
            *_GIVEN,
            there_is_an_agent(),
            there_is_a_skill(name="My Skill"),
            skill_is_assigned_to_agent(),
        ]
    ) as context:
        client: TestClient = context.client
        _publish_skill_version(client, context, "# v2")

        with when("I re-pin the skill to version 2"):
            response = client.patch(
                f"{_BASE}/{context.agent.id}",
                json={"skill_versions": [{"skill_id": str(context.skill.id), "version": 2}]},
                headers=_auth(context),
            )

        with then("the agent's read reflects the new pin"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json()["skills"][0]["version"], equal_to(2))


def test_update_agent_with_invalid_skill_pin_leaves_config_intact():
    with given(
        [
            *_GIVEN,
            there_is_an_agent(),
            there_is_a_skill(name="My Skill"),
            skill_is_assigned_to_agent(),
        ]
    ) as context:
        client: TestClient = context.client
        original_name = client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()["name"]

        with when("I update the agent name and pin a nonexistent version"):
            response = client.patch(
                f"{_BASE}/{context.agent.id}",
                json={
                    "name": "Renamed Agent",
                    "skill_versions": [{"skill_id": str(context.skill.id), "version": 99}],
                },
                headers=_auth(context),
            )

        with then("it returns 404 and the name change was not applied"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))
            current_name = client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()["name"]
            assert_that(current_name, equal_to(original_name))


def test_create_agent_with_skill_from_other_org_returns_404():
    with given([*_GIVEN, there_is_a_skill_for_another_org()]) as context:
        client: TestClient = context.client
        payload = {**_VALID_CREATE, "skill_ids": [str(context.other_org_skill.id)]}

        with when("I create an agent using a skill that belongs to another org"):
            response = client.post(_BASE, json=payload, headers=_auth(context))

        with then("it returns 404"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_create_agent_skill_pin_from_other_org_does_not_reveal_version_existence():
    with given([*_GIVEN, there_is_a_skill_for_another_org()]) as context:
        client: TestClient = context.client
        payload = {
            **_VALID_CREATE,
            "skill_ids": [str(context.other_org_skill.id)],
            "skill_versions": [{"skill_id": str(context.other_org_skill.id), "version": 99}],
        }

        response = client.post(_BASE, json=payload, headers=_auth(context))

        assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))
        assert_that(response.json()["detail"], contains_string("Skill"))
        assert_that(response.json()["detail"], is_not(contains_string("Version")))


def test_create_agent_with_unknown_skill_id_returns_404():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        from uuid import uuid4

        payload = {**_VALID_CREATE, "skill_ids": [str(uuid4())]}

        with when("I create an agent with a non-existent skill"):
            response = client.post(_BASE, json=payload, headers=_auth(context))

        with then("it returns 404"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_create_agent_skill_missing_provider_returns_400():
    with given(
        [
            *_GIVEN,
            there_is_a_skill(
                name="GitHub Skill",
                required_providers=[SecretProvider.GITHUB],
            ),
        ]
    ) as context:
        client: TestClient = context.client
        litellm: MagicMock = context.injector.get(LiteLLMClient)
        payload = {**_VALID_CREATE, "skill_ids": [str(context.skill.id)]}

        with when("I create an agent without providing the required GitHub secret"):
            response = client.post(_BASE, json=payload, headers=_auth(context))

        with then("it returns 400 naming the skill and the missing provider"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(response.json()["detail"], contains_string("GitHub Skill"))
            assert_that(response.json()["detail"], contains_string("github"))
            litellm.generate_key.assert_not_called()


def test_create_agent_rejects_live_invalid_secret_before_persistence():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        litellm: MagicMock = context.injector.get(LiteLLMClient)
        invalid = IntegrationValidationResult(valid=False, error="Token is invalid or expired")
        seen_tokens: list[str] = []

        def reject_tampered_token(content) -> IntegrationValidationResult:
            seen_tokens.append(content.token)
            return invalid

        payload = {
            **_VALID_CREATE,
            "secrets": [
                {
                    "provider": "github",
                    "content": {
                        "token": "tampered-token",
                        "owner": "my-org",
                        "org": "my-org",
                    },
                }
            ],
        }

        with when("I create an agent with a syntactically valid but invalid credential"):
            with patch.dict(
                "api.domains.agents.service.PROVIDER_VALIDATORS",
                {SecretProvider.GITHUB: reject_tampered_token},
            ):
                response = client.post(_BASE, json=payload, headers=_auth(context))

        with then("the final payload is live-validated and nothing is persisted"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(response.json()["detail"], equal_to("Token is invalid or expired"))
            assert_that(seen_tokens, equal_to(["tampered-token"]))
            litellm.generate_key.assert_not_called()
            assert_that(client.get(_BASE, headers=_auth(context)).json()["items"], equal_to([]))


def test_create_agent_skill_with_covered_provider_assigns_skill():
    with given(
        [
            *_GIVEN,
            there_is_a_skill(
                name="GitHub Skill",
                required_providers=[SecretProvider.GITHUB],
            ),
        ]
    ) as context:
        client: TestClient = context.client
        payload = {
            **_VALID_CREATE,
            "skill_ids": [str(context.skill.id)],
            "secrets": [
                {
                    "provider": "github",
                    "content": {
                        "token": "ghp_token",
                        "owner": "my-org",
                        "repo": "my-repo",
                        "org": "my-org",
                    },
                }
            ],
        }

        with when("I create an agent with the required GitHub secret"):
            with patch.dict(
                "api.domains.agents.service.PROVIDER_VALIDATORS",
                {SecretProvider.GITHUB: lambda _content: IntegrationValidationResult(valid=True)},
            ):
                response = client.post(_BASE, json=payload, headers=_auth(context))

        with then("it returns 201 and the skill is assigned"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            repository: AgentRepository = context.injector.get(AgentRepository)
            from uuid import UUID

            agent_skills = repository.get_skills_for_agent(UUID(response.json()["id"]))
            assert_that(len(agent_skills), equal_to(1))


def test_create_agent_duplicate_skill_ids_assigns_skill_once():
    with given([*_GIVEN, there_is_a_skill(name="Dedup Skill")]) as context:
        client: TestClient = context.client
        skill_id = str(context.skill.id)
        payload = {**_VALID_CREATE, "skill_ids": [skill_id, skill_id]}

        with when("I create an agent with the same skill_id twice"):
            response = client.post(_BASE, json=payload, headers=_auth(context))

        with then("it returns 201 and the skill is assigned only once"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            repository: AgentRepository = context.injector.get(AgentRepository)
            from uuid import UUID

            agent_skills = repository.get_skills_for_agent(UUID(response.json()["id"]))
            assert_that(len(agent_skills), equal_to(1))


# --- aai-cli Slack secret mirrors the gateway bot token ---


def test_patch_agent_adds_skill():
    with given([*_GIVEN, there_is_an_agent(), there_is_a_skill(name="New Skill")]) as context:
        client: TestClient = context.client

        with when("I add a skill via PATCH"):
            response = client.patch(
                f"{_BASE}/{context.agent.id}",
                json={"skill_ids": [str(context.skill.id)]},
                headers=_auth(context),
            )

        with then("it returns 200 and the skill is assigned"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            body = response.json()
            repository: AgentRepository = context.injector.get(AgentRepository)
            from uuid import UUID

            agent_skills = repository.get_skills_for_agent(UUID(body["id"]))
            assert_that(len(agent_skills), equal_to(1))
            assert_that(agent_skills[0].skill_id, equal_to(context.skill.id))
            assert_that(len(body["skills"]), equal_to(1))
            assert_that(body["skills"][0]["id"], equal_to(str(context.skill.id)))


def test_patch_agent_removes_skill():
    with given(
        [
            *_GIVEN,
            there_is_an_agent(),
            there_is_a_skill(name="Removable Skill"),
            skill_is_assigned_to_agent(),
        ]
    ) as context:
        client: TestClient = context.client

        with when("I remove the skill via PATCH"):
            response = client.patch(
                f"{_BASE}/{context.agent.id}",
                json={"removed_skill_ids": [str(context.skill.id)]},
                headers=_auth(context),
            )

        with then("it returns 200 and the skill is no longer assigned"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            body = response.json()
            repository: AgentRepository = context.injector.get(AgentRepository)
            from uuid import UUID

            agent_skills = repository.get_skills_for_agent(UUID(body["id"]))
            assert_that(len(agent_skills), equal_to(0))
            assert_that(len(body["skills"]), equal_to(0))


def test_patch_agent_add_skill_from_other_org_returns_404():
    with given([*_GIVEN, there_is_an_agent(), there_is_a_skill_for_another_org()]) as context:
        client: TestClient = context.client

        with when("I add a skill from another org via PATCH"):
            response = client.patch(
                f"{_BASE}/{context.agent.id}",
                json={"skill_ids": [str(context.other_org_skill.id)]},
                headers=_auth(context),
            )

        with then("it returns 404"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_patch_agent_add_unknown_skill_returns_404():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client
        from uuid import uuid4

        with when("I add a non-existent skill via PATCH"):
            response = client.patch(
                f"{_BASE}/{context.agent.id}",
                json={"skill_ids": [str(uuid4())]},
                headers=_auth(context),
            )

        with then("it returns 404"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_patch_agent_add_skill_missing_provider_returns_400():
    with given(
        [
            *_GIVEN,
            there_is_an_agent(),
            there_is_a_skill(
                name="GitHub Skill",
                required_providers=[SecretProvider.GITHUB],
            ),
        ]
    ) as context:
        client: TestClient = context.client

        with when("I add a skill that requires GitHub without providing the secret"):
            response = client.patch(
                f"{_BASE}/{context.agent.id}",
                json={"skill_ids": [str(context.skill.id)]},
                headers=_auth(context),
            )

        with then("it returns 400 naming the skill and the missing provider"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(response.json()["detail"], contains_string("GitHub Skill"))
            assert_that(response.json()["detail"], contains_string("github"))


def test_start_agent_with_skill_includes_skills_json_in_configmap():
    import json as _json

    with given(
        [
            *_GIVEN,
            there_is_an_agent(),
            there_is_a_skill(name="Mounted Skill"),
            skill_is_assigned_to_agent(),
        ]
    ) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I start an agent that has an assigned skill"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("the ConfigMap contains skills.json with the skill's files"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            config_map = k8s.create_config_map.call_args.args[1]
            assert_that(config_map.data, has_key("skills.json"))
            entries = _json.loads(config_map.data["skills.json"])
            assert_that(len(entries), equal_to(1))
            # Files are stored relative to the skill root; root_dir is applied at mount
            # time, so the workspace path carries the skill's own directory.
            assert_that(entries[0]["path"], equal_to("mounted-skill/SKILL.md"))


def test_start_agent_without_skills_has_no_skills_json_in_configmap():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I start an agent with no assigned skills"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("the ConfigMap does not contain skills.json"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            config_map = k8s.create_config_map.call_args.args[1]
            assert_that(config_map.data, is_not(has_key("skills.json")))


def test_start_agent_with_skill_pointer_injects_pointer_into_tools_md():
    with given(
        [
            *_GIVEN,
            there_is_an_agent(),
            there_is_a_skill(name="Pointed Skill"),
            skill_is_assigned_to_agent(),
        ]
    ) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I start the agent"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("the ConfigMap TOOLS.md contains the derived skill pointer"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            config_map = k8s.create_config_map.call_args.args[1]
            # Custom skills store no pointer: it is derived from the skill's name and
            # entry path, so a rename can never leave a stale pointer behind.
            assert_that(
                config_map.data["TOOLS.md"],
                contains_string("For Pointed Skill: See ./skills/pointed-skill/SKILL.md"),
            )


def test_start_agent_mounts_pinned_skill_version():
    with given(
        [
            *_GIVEN,
            there_is_an_agent(),
            there_is_a_skill(name="Pinned Skill"),
            skill_is_assigned_to_agent(),
        ]
    ) as context:
        client: TestClient = context.client
        # Agent is pinned to v1 (assigned before v2 existed); publish v2 so a
        # newer version exists that the pin must ignore.
        _publish_skill_version(client, context, "# v2 content")
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I start the agent while a newer skill version exists"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("the mounted skills.json carries the pinned v1 content, not v2"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            config_map = k8s.create_config_map.call_args.args[1]
            assert_that(config_map.data["skills.json"], contains_string("# Pinned Skill"))
            assert_that(config_map.data["skills.json"], is_not(contains_string("# v2 content")))


# --- aai-cli skills auto-attach from configured providers ---

_JIRA_POINTER = "\nFor Jira, use the aai-cli tool. See ./skills/jira/SKILL.md\n"


def test_start_agent_auto_attaches_aai_cli_skill_for_configured_provider():
    import json as _json

    with given(
        [
            *_GIVEN,
            there_is_an_agent(),
            there_is_a_skill(
                name="Jira",
                required_providers=[SecretProvider.JIRA],
                global_skill=True,
                tools_pointer=_JIRA_POINTER,
            ),
            providers_accept_credentials(),
        ]
    ) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("a jira secret is configured but the skill is not explicitly assigned"):
            client.patch(
                f"{_BASE}/{context.agent.id}",
                json={"secrets": [{"provider": "jira", "content": _JIRA_CONTENT}]},
                headers=_auth(context),
            )
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("the aai-cli Jira skill is mounted and its pointer injected"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            config_map = k8s.create_config_map.call_args.args[1]
            assert_that(config_map.data, has_key("skills.json"))
            entries = _json.loads(config_map.data["skills.json"])
            assert_that(len(entries), equal_to(1))
            # Built-ins use the same isolated <slug>/SKILL.md mount contract as
            # organization and Agent-owned Skills.
            assert_that(entries[0]["path"], equal_to("jira/SKILL.md"))
            assert_that(config_map.data["TOOLS.md"], contains_string(_JIRA_POINTER))


def test_start_agent_does_not_auto_attach_credential_free_skill():
    """A skill with no required providers (Excel works on local files) must stay opt-in.

    Auto-mount keys off provider coverage, and an empty requirement list is trivially
    satisfied — so without an explicit guard every agent would silently get this skill.
    """
    with given(
        [
            *_GIVEN,
            there_is_an_agent(),
            there_is_a_skill(
                name="Excel",
                required_providers=[],
                global_skill=True,
                tools_pointer="\nFor Excel (.xlsx) files, use the aai-cli tool.\n",
            ),
            providers_accept_credentials(),
        ]
    ) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("a jira secret is configured and the excel skill is not assigned"):
            saved = client.patch(
                f"{_BASE}/{context.agent.id}",
                json={"secrets": [{"provider": "jira", "content": _JIRA_CONTENT}]},
                headers=_auth(context),
            )
            assert_that(saved.status_code, equal_to(status.HTTP_200_OK), saved.text)
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("the excel skill is not mounted"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            config_map = k8s.create_config_map.call_args.args[1]
            assert_that("For Excel" in config_map.data.get("TOOLS.md", ""), equal_to(False))


def test_start_agent_does_not_auto_attach_skill_for_unconfigured_provider():
    with given(
        [
            *_GIVEN,
            there_is_an_agent(),
            there_is_a_skill(
                name="GitHub",
                required_providers=[SecretProvider.GITHUB],
                global_skill=True,
                tools_pointer="\nFor GitHub, use the aai-cli tool.\n",
            ),
            providers_accept_credentials(),
        ]
    ) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("a jira secret is configured but no github secret"):
            saved = client.patch(
                f"{_BASE}/{context.agent.id}",
                json={"secrets": [{"provider": "jira", "content": _JIRA_CONTENT}]},
                headers=_auth(context),
            )
            assert_that(saved.status_code, equal_to(status.HTTP_200_OK), saved.text)
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("the GitHub skill is not mounted (its provider is not configured)"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            config_map = k8s.create_config_map.call_args.args[1]
            assert_that(config_map.data, is_not(has_key("skills.json")))
            assert_that(
                config_map.data["TOOLS.md"],
                is_not(contains_string("For GitHub, use the aai-cli tool")),
            )


def test_start_agent_auto_attach_does_not_duplicate_explicitly_assigned_skill():
    import json as _json

    with given(
        [
            *_GIVEN,
            there_is_an_agent(),
            there_is_a_skill(
                name="Jira",
                required_providers=[SecretProvider.JIRA],
                global_skill=True,
                tools_pointer=_JIRA_POINTER,
            ),
            skill_is_assigned_to_agent(),
            providers_accept_credentials(),
        ]
    ) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("the jira skill is both explicitly assigned and provider-configured"):
            saved = client.patch(
                f"{_BASE}/{context.agent.id}",
                json={"secrets": [{"provider": "jira", "content": _JIRA_CONTENT}]},
                headers=_auth(context),
            )
            assert_that(saved.status_code, equal_to(status.HTTP_200_OK), saved.text)
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("the skill is mounted exactly once and the pointer appears once"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            config_map = k8s.create_config_map.call_args.args[1]
            entries = _json.loads(config_map.data["skills.json"])
            assert_that(len(entries), equal_to(1))
            assert_that(config_map.data["TOOLS.md"].count(_JIRA_POINTER), equal_to(1))


def test_start_agent_injects_profile_mapping_into_agents_md_openclaw():
    with given([*_GIVEN, there_is_an_agent(), providers_accept_credentials()]) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("a jira secret is configured and the OpenClaw agent starts"):
            client.patch(
                f"{_BASE}/{context.agent.id}",
                json={"secrets": [{"provider": "jira", "content": _JIRA_CONTENT}]},
                headers=_auth(context),
            )
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("AGENTS.md carries the --profile mapping and no-fallback policy"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            config_map = k8s.create_config_map.call_args.args[1]
            agents_md = config_map.data["AGENTS.md"]
            assert_that(agents_md, contains_string("--profile jira-work"))
            assert_that(agents_md, contains_string("./skills/aai-<integration>/SKILL.md"))


def test_start_agent_injects_profile_mapping_into_agents_md_hermes():
    with given(
        [*_GIVEN_WITH_HERMES_IMAGE, there_is_an_agent(agent_type=AgentType.HERMES), providers_accept_credentials()]
    ) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("a jira secret is configured and the Hermes agent starts"):
            client.patch(
                f"{_BASE}/{context.agent.id}",
                json={"secrets": [{"provider": "jira", "content": _JIRA_CONTENT}]},
                headers=_auth(context),
            )
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("AGENTS.md carries the --profile mapping and no-fallback policy"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            config_map = k8s.create_config_map.call_args.args[1]
            agents_md = config_map.data["AGENTS.md"]
            assert_that(agents_md, contains_string("--profile jira-work"))
            assert_that(agents_md, contains_string("./skills/aai-<integration>/SKILL.md"))


def test_start_agent_injects_chat_commands_policy_into_agents_md_openclaw():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("the OpenClaw agent starts"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("AGENTS.md tells the agent not to advertise chat commands"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            config_map = k8s.create_config_map.call_args.args[1]
            agents_md = config_map.data["AGENTS.md"]
            assert_that(agents_md, contains_string("## Chat Commands"))
            assert_that(agents_md, contains_string("/help"))


def test_start_agent_injects_chat_commands_policy_into_agents_md_hermes():
    with given([*_GIVEN_WITH_HERMES_IMAGE, there_is_an_agent(agent_type=AgentType.HERMES)]) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("the Hermes agent starts"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("AGENTS.md tells the agent not to advertise chat commands"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            config_map = k8s.create_config_map.call_args.args[1]
            agents_md = config_map.data["AGENTS.md"]
            assert_that(agents_md, contains_string("## Chat Commands"))
            assert_that(agents_md, contains_string("/help"))


def test_start_agent_injects_role_scope_policy_into_agents_md_openclaw():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("the OpenClaw agent starts"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("AGENTS.md tells the agent to stay inside its defined role"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            config_map = k8s.create_config_map.call_args.args[1]
            agents_md = config_map.data["AGENTS.md"]
            assert_that(agents_md, contains_string("## Role Scope"))
            assert_that(agents_md, contains_string("Decline an out-of-scope request"))


def test_start_agent_injects_role_scope_policy_into_agents_md_hermes():
    with given([*_GIVEN_WITH_HERMES_IMAGE, there_is_an_agent(agent_type=AgentType.HERMES)]) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("the Hermes agent starts"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("AGENTS.md tells the agent to stay inside its defined role"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            config_map = k8s.create_config_map.call_args.args[1]
            agents_md = config_map.data["AGENTS.md"]
            assert_that(agents_md, contains_string("## Role Scope"))
            assert_that(agents_md, contains_string("Decline an out-of-scope request"))


@pytest.mark.parametrize("agent_type", [AgentType.OPENCLAW, AgentType.HERMES])
def test_start_agent_gives_coworker_rules_and_its_integrations_settings_link(agent_type) -> None:
    preconditions = _GIVEN_WITH_HERMES_IMAGE if agent_type == AgentType.HERMES else _GIVEN
    with given([*preconditions, there_is_an_agent(agent_type=agent_type)]) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("the agent starts"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("AGENTS.md carries the coworker rules and links to the agent's own Integrations settings"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            agents_md = k8s.create_config_map.call_args.args[1].data["AGENTS.md"]
            assert_that(agents_md, contains_string("## Working with people"))
            assert_that(
                agents_md,
                contains_string(
                    f"/dashboard/{context.agent.organization_id}/agents/{context.agent.id}/configuration?section=keys"
                ),
            )


_OVERSIZED_AGENTS_MD = "# Rules\n\n" + "x" * OPENCLAW_BOOTSTRAP_MAX_CHARS


def test_an_agents_md_over_openclaws_bootstrap_limit_is_logged_and_reported_until_stop(caplog):
    with given([*_GIVEN, there_is_an_agent(agents_md=_OVERSIZED_AGENTS_MD)]) as context:
        with when("the OpenClaw agent starts"), caplog.at_level("WARNING"):
            response = context.client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))
            running = context.client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()

        with then("it starts, and the oversized AGENTS.md is logged and reported with both sizes"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
            config_map = context.injector.get(KubernetesClient).create_config_map.call_args.args[1]
            chars = len(config_map.data["AGENTS.md"])
            assert_that(
                caplog.text,
                contains_string(
                    f"Agent {context.agent.id} AGENTS.md is {chars} characters, "
                    f"over OpenClaw's {OPENCLAW_BOOTSTRAP_MAX_CHARS}-character bootstrap limit"
                ),
            )
            assert_that(
                running["agents_md_over_limit"],
                equal_to({"characters": chars, "limit": OPENCLAW_BOOTSTRAP_MAX_CHARS}),
            )

        with when("the agent stops"):
            context.client.post(f"{_BASE}/{context.agent.id}/stop", headers=_auth(context))
            stopped = context.client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()

        with then("nothing is reported, since no pod runs that AGENTS.md"):
            assert_that(stopped["agents_md_over_limit"], equal_to(None))


def test_an_agents_md_within_openclaws_bootstrap_limit_is_neither_logged_nor_reported(caplog):
    with given([*_GIVEN, there_is_an_agent()]) as context:
        with when("the OpenClaw agent starts"), caplog.at_level("WARNING"):
            response = context.client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))
            running = context.client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()

        with then("nothing about the bootstrap limit is logged or reported"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
            assert_that(caplog.text, is_not(contains_string("bootstrap limit")))
            assert_that(running["agents_md_over_limit"], equal_to(None))


def test_openclaws_bootstrap_limit_is_not_reported_for_a_hermes_agent(caplog):
    with given(
        [*_GIVEN_WITH_HERMES_IMAGE, there_is_an_agent(agent_type=AgentType.HERMES, agents_md=_OVERSIZED_AGENTS_MD)]
    ) as context:
        with when("the Hermes agent starts"), caplog.at_level("WARNING"):
            response = context.client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))
            running = context.client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()

        with then("Hermes sizes its own limit, so neither the log nor the Agent names OpenClaw's"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
            assert_that(caplog.text, is_not(contains_string("bootstrap limit")))
            assert_that(running["agents_md_over_limit"], equal_to(None))


def test_start_agent_no_integrations_omits_integrations_block():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("the agent starts with no configured secrets"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("AGENTS.md has no integrations block appended"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            config_map = k8s.create_config_map.call_args.args[1]
            assert_that(
                config_map.data["AGENTS.md"],
                is_not(contains_string("--profile")),
            )


# --- template required skills ---


def test_create_agent_with_required_skill_marks_it_required():
    with given(
        [
            *_GIVEN,
            there_is_a_skill(name="Jira"),
            there_is_a_template_skill(),
        ]
    ) as context:
        client: TestClient = context.client
        skill_id = str(context.skill.id)
        payload = {**_VALID_CREATE, "skill_ids": [skill_id]}

        with when("I create an agent including the required skill in skill_ids"):
            response = client.post(_BASE, json=payload, headers=_auth(context))

        with then("it returns 201 and the skill is marked required=true"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            skills = response.json()["skills"]
            assert_that(len(skills), equal_to(1))
            assert_that(skills[0]["id"], equal_to(skill_id))
            assert_that(skills[0]["required"], equal_to(True))


def test_create_agent_rejects_a_required_skill_pinned_to_a_different_version():
    with given([*_GIVEN, there_is_a_skill(name="Jira"), there_is_a_template_skill()]) as context:
        from api.domains.skills.repository import SkillRepository

        context.injector.get(SkillRepository).publish_version(context.skill.id, [("SKILL.md", "# Jira v2")])
        skill_id = str(context.skill.id)

        with when("I assign version 2 when the Template requires version 1"):
            response = context.client.post(
                _BASE,
                json={
                    **_VALID_CREATE,
                    "skill_ids": [skill_id],
                    "skill_versions": [{"skill_id": skill_id, "version": 2}],
                },
                headers=_auth(context),
            )

        with then("the Agent creation is rejected rather than treating the lineage as sufficient"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(response.json()["detail"], contains_string("must be pinned to version 1"))


def test_create_agent_missing_required_skill_returns_400():
    with given(
        [
            *_GIVEN,
            there_is_a_skill(name="Jira"),
            there_is_a_template_skill(),
        ]
    ) as context:
        client: TestClient = context.client
        litellm: MagicMock = context.injector.get(LiteLLMClient)

        with when("I create an agent without including the required skill"):
            response = client.post(_BASE, json=_VALID_CREATE, headers=_auth(context))

        with then("it returns 400"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            litellm.generate_key.assert_not_called()


def test_update_agent_cannot_remove_required_skill_returns_409():
    with given(
        [
            *_GIVEN,
            there_is_a_skill(name="Jira"),
            there_is_a_template_skill(),
        ]
    ) as context:
        client: TestClient = context.client
        skill_id = str(context.skill.id)

        with when("I create an agent with the required skill"):
            agent = client.post(
                _BASE,
                json={**_VALID_CREATE, "skill_ids": [skill_id]},
                headers=_auth(context),
            ).json()

        with when("I try to remove the required skill via PATCH"):
            response = client.patch(
                f"{_BASE}/{agent['id']}",
                json={"removed_skill_ids": [skill_id]},
                headers=_auth(context),
            )

        with then("it returns 409"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))


def test_update_agent_repin_missing_required_skill_returns_400():
    with given(
        [
            *_GIVEN,
            there_is_a_skill(name="Jira"),
            there_is_a_template(template_key="with-skill", name="With Skill"),
            there_is_a_template_skill(),
        ]
    ) as context:
        client: TestClient = context.client

        with when("I create an agent using a template with no required skills"):
            agent = client.post(
                _BASE,
                json={**_VALID_CREATE, "template_key": "test-template"},
                headers=_auth(context),
            ).json()

        with when("I repin to a template that requires a skill I haven't provided"):
            response = client.patch(
                f"{_BASE}/{agent['id']}",
                json={"template_key": "with-skill", "template_version": 1},
                headers=_auth(context),
            )

        with then("it returns 400"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))


def test_update_agent_repin_with_required_skill_marks_it_required():
    with given(
        [
            *_GIVEN,
            there_is_a_skill(name="Jira"),
            there_is_a_template(template_key="with-skill", name="With Skill"),
            there_is_a_template_skill(),
        ]
    ) as context:
        client: TestClient = context.client
        skill_id = str(context.skill.id)

        with when("I create an agent using a template with no required skills"):
            agent = client.post(
                _BASE,
                json={**_VALID_CREATE, "template_key": "test-template"},
                headers=_auth(context),
            ).json()

        with when("I repin providing the required skill in skill_ids"):
            response = client.patch(
                f"{_BASE}/{agent['id']}",
                json={
                    "template_key": "with-skill",
                    "template_version": 1,
                    "skill_ids": [skill_id],
                },
                headers=_auth(context),
            )

        with then("it returns 200 and the skill is marked required=true"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            skills = response.json()["skills"]
            jira = next(s for s in skills if s["id"] == skill_id)
            assert_that(jira["required"], equal_to(True))


def test_list_agents_marks_required_skills():
    with given(
        [
            *_GIVEN,
            there_is_a_skill(name="Jira"),
            there_is_a_template_skill(),
        ]
    ) as context:
        client: TestClient = context.client
        skill_id = str(context.skill.id)

        with when("I create an agent with the required skill"):
            client.post(
                _BASE,
                json={**_VALID_CREATE, "skill_ids": [skill_id]},
                headers=_auth(context),
            )

        with when("I list agents"):
            response = client.get(_BASE, headers=_auth(context))

        with then("the skill appears with required=true in the list response"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            agents = response.json()["items"]
            assert_that(len(agents), equal_to(1))
            jira = next(s for s in agents[0]["skills"] if s["id"] == skill_id)
            assert_that(jira["required"], equal_to(True))


# --- template required skill groups ("at least one of") ---


def _group_skill_ids(context) -> dict[str, str]:
    return {s.name: str(s.id) for s in context.template_skill_group["skills"]}


def test_create_agent_with_no_group_member_returns_400():
    with given(
        [
            *_GIVEN,
            there_is_a_template_skill_group(("GitHub", "Bitbucket")),
        ]
    ) as context:
        client: TestClient = context.client
        litellm: MagicMock = context.injector.get(LiteLLMClient)

        with when("I create an agent without any group member in skill_ids"):
            response = client.post(_BASE, json=_VALID_CREATE, headers=_auth(context))

        with then("it returns 400"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            litellm.generate_key.assert_not_called()


def test_create_agent_with_one_group_member_succeeds_and_marks_it_required():
    with given(
        [
            *_GIVEN,
            there_is_a_template_skill_group(("GitHub", "Bitbucket")),
        ]
    ) as context:
        client: TestClient = context.client
        github_id = _group_skill_ids(context)["GitHub"]

        with when("I create an agent including one group member"):
            response = client.post(
                _BASE,
                json={**_VALID_CREATE, "skill_ids": [github_id]},
                headers=_auth(context),
            )

        with then("it returns 201 and that skill is marked required=true"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            skills = response.json()["skills"]
            github = next(s for s in skills if s["id"] == github_id)
            assert_that(github["required"], equal_to(True))


def test_create_agent_with_both_group_members_marks_neither_required():
    with given(
        [
            *_GIVEN,
            there_is_a_template_skill_group(("GitHub", "Bitbucket")),
        ]
    ) as context:
        client: TestClient = context.client
        ids = _group_skill_ids(context)

        with when("I create an agent including both group members"):
            response = client.post(
                _BASE,
                json={**_VALID_CREATE, "skill_ids": [ids["GitHub"], ids["Bitbucket"]]},
                headers=_auth(context),
            )

        with then("it returns 201 and neither is marked required, since either is removable"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            skills = response.json()["skills"]
            assert_that(all(not s["required"] for s in skills), equal_to(True))


def test_update_agent_can_remove_one_group_member_while_other_remains():
    with given(
        [
            *_GIVEN,
            there_is_a_template_skill_group(("GitHub", "Bitbucket")),
        ]
    ) as context:
        client: TestClient = context.client
        ids = _group_skill_ids(context)

        with when("I create an agent with both group members"):
            agent = client.post(
                _BASE,
                json={**_VALID_CREATE, "skill_ids": [ids["GitHub"], ids["Bitbucket"]]},
                headers=_auth(context),
            ).json()

        with when("I remove one member via PATCH"):
            response = client.patch(
                f"{_BASE}/{agent['id']}",
                json={"removed_skill_ids": [ids["GitHub"]]},
                headers=_auth(context),
            )

        with then("it returns 200 and the survivor becomes required=true"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            bitbucket = next(s for s in response.json()["skills"] if s["id"] == ids["Bitbucket"])
            assert_that(bitbucket["required"], equal_to(True))


def test_update_agent_cannot_remove_last_group_member():
    with given(
        [
            *_GIVEN,
            there_is_a_template_skill_group(("GitHub", "Bitbucket")),
        ]
    ) as context:
        client: TestClient = context.client
        ids = _group_skill_ids(context)

        with when("I create an agent with a single group member"):
            agent = client.post(
                _BASE,
                json={**_VALID_CREATE, "skill_ids": [ids["GitHub"]]},
                headers=_auth(context),
            ).json()

        with when("I try to remove that sole group member via PATCH"):
            response = client.patch(
                f"{_BASE}/{agent['id']}",
                json={"removed_skill_ids": [ids["GitHub"]]},
                headers=_auth(context),
            )

        with then("it returns 409"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))


def test_update_agent_can_swap_group_members_in_one_call():
    with given(
        [
            *_GIVEN,
            there_is_a_template_skill_group(("GitHub", "Bitbucket")),
        ]
    ) as context:
        client: TestClient = context.client
        ids = _group_skill_ids(context)

        with when("I create an agent with the GitHub member"):
            agent = client.post(
                _BASE,
                json={**_VALID_CREATE, "skill_ids": [ids["GitHub"]]},
                headers=_auth(context),
            ).json()

        with when("I swap GitHub for Bitbucket in the same PATCH"):
            response = client.patch(
                f"{_BASE}/{agent['id']}",
                json={"skill_ids": [ids["Bitbucket"]], "removed_skill_ids": [ids["GitHub"]]},
                headers=_auth(context),
            )

        with then("it returns 200 and Bitbucket is now required=true"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            bitbucket = next(s for s in response.json()["skills"] if s["id"] == ids["Bitbucket"])
            assert_that(bitbucket["required"], equal_to(True))


def test_update_agent_repin_to_grouped_template_without_member_returns_400():
    with given(
        [
            *_GIVEN,
            there_is_a_template(template_key="with-group", name="With Group"),
            there_is_a_template_skill_group(("GitHub", "Bitbucket")),
        ]
    ) as context:
        client: TestClient = context.client

        with when("I create an agent using a template with no required skills"):
            agent = client.post(
                _BASE,
                json={**_VALID_CREATE, "template_key": "test-template"},
                headers=_auth(context),
            ).json()

        with when("I repin to the grouped template without a member"):
            response = client.patch(
                f"{_BASE}/{agent['id']}",
                json={"template_key": "with-group", "template_version": 1},
                headers=_auth(context),
            )

        with then("it returns 400"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))


def test_update_agent_repin_to_grouped_template_with_member_succeeds_and_marks_required():
    with given(
        [
            *_GIVEN,
            there_is_a_template(template_key="with-group", name="With Group"),
            there_is_a_template_skill_group(("GitHub", "Bitbucket")),
        ]
    ) as context:
        client: TestClient = context.client
        ids = _group_skill_ids(context)

        with when("I create an agent using a template with no required skills"):
            agent = client.post(
                _BASE,
                json={**_VALID_CREATE, "template_key": "test-template"},
                headers=_auth(context),
            ).json()

        with when("I repin providing a group member in skill_ids"):
            response = client.patch(
                f"{_BASE}/{agent['id']}",
                json={
                    "template_key": "with-group",
                    "template_version": 1,
                    "skill_ids": [ids["Bitbucket"]],
                },
                headers=_auth(context),
            )

        with then("it returns 200 and the provided member is marked required=true"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            bitbucket = next(s for s in response.json()["skills"] if s["id"] == ids["Bitbucket"])
            assert_that(bitbucket["required"], equal_to(True))


def test_list_agents_marks_sole_group_member_required():
    with given(
        [
            *_GIVEN,
            there_is_a_template_skill_group(("GitHub", "Bitbucket")),
            providers_accept_credentials(),
        ]
    ) as context:
        client: TestClient = context.client
        github_id = _group_skill_ids(context)["GitHub"]

        with when("I create an agent with a single group member"):
            client.post(
                _BASE,
                json={**_VALID_CREATE, "skill_ids": [github_id]},
                headers=_auth(context),
            )

        with when("I list agents"):
            response = client.get(_BASE, headers=_auth(context))

        with then("the sole group member appears with required=true in the list response"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            agents = response.json()["items"]
            github = next(s for s in agents[0]["skills"] if s["id"] == github_id)
            assert_that(github["required"], equal_to(True))


def test_update_agent_grandfathered_without_group_member_can_still_be_updated():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        repository: TemplateRepository = context.injector.get(TemplateRepository)

        with when("I create an agent on a template with no required skills yet"):
            agent = client.post(_BASE, json=_VALID_CREATE, headers=_auth(context)).json()

        with when("the template is later given a GitHub-or-Bitbucket group (e.g. via reseed)"):
            there_is_a_template_skill_group(("GitHub", "Bitbucket"))(context)
            # there_is_a_template_skill_group attaches to context.template, which
            # is the same "test-template" row the agent above is pinned to.
            assert repository.get_org_required_skill_map(context.template.id)

        with when("I make an unrelated update (rename) without touching skills"):
            response = client.patch(
                f"{_BASE}/{agent['id']}",
                json={"name": "Renamed Agent"},
                headers=_auth(context),
            )

        with then("it succeeds — the agent is grandfathered in without a group member"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json()["name"], equal_to("Renamed Agent"))


_GIVEN_WITH_FIRECRAWL = [
    set_env_variable(
        {
            "AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY,
            "LITELLM_BASE_URL": "http://litellm:4000",
            "LITELLM_SECRET_NAME": "litellm",
            "AGENT_DEFAULT_MODEL": "litellm/openrouter/gpt-5-mini",
            "AGENT_LITELLM_BASE_URL": "http://litellm:4000",
            "API_EXTERNAL_URL": "https://api.test.com",
            "SKIP_SLACK_TOKEN_VALIDATION": "true",
            "AGENT_FIRECRAWL_BASE_URL": "http://firecrawl:3002",
            "AGENT_FIRECRAWL_API_KEY": "fc-platform-key",
        }
    ),
    prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
    prepare_api_server(),
    create_test_client(),
    database_repo_is_ready(),
    database_is_clean(),
    there_is_an_organization_with_user_and_access_token(),
    use_org_for_auth(),
    there_is_a_template(),
]

_GIVEN_HERMES_WITH_FIRECRAWL = [
    set_env_variable(
        {
            "AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY,
            "LITELLM_BASE_URL": "http://litellm:4000",
            "LITELLM_SECRET_NAME": "litellm",
            "AGENT_DEFAULT_MODEL": "litellm/openrouter/gpt-5-mini",
            "AGENT_LITELLM_BASE_URL": "http://litellm:4000",
            "API_EXTERNAL_URL": "https://api.test.com",
            "HERMES_IMAGE": "nousresearch/hermes-agent:v1.0",
            "AGENT_FIRECRAWL_BASE_URL": "http://firecrawl:3002",
            "AGENT_FIRECRAWL_API_KEY": "fc-platform-key",
        }
    ),
    prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
    prepare_api_server(),
    create_test_client(),
    database_repo_is_ready(),
    database_is_clean(),
    there_is_an_organization_with_user_and_access_token(),
    use_org_for_auth(),
    there_is_a_template(),
]


def test_start_openclaw_agent_with_platform_firecrawl():
    with given([*_GIVEN_WITH_FIRECRAWL, there_is_an_agent()]) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I start an OpenClaw agent with platform firecrawl configured"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("the overlay has firecrawl plugin and the secret has the key"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            config_map = k8s.create_config_map.call_args.args[1]
            overlay = json.loads(config_map.data["openclaw-config-overlay.json"])
            assert_that("firecrawl" in overlay["plugins"]["allow"], equal_to(True))
            assert_that(overlay["plugins"]["entries"], has_key("firecrawl"))
            assert_that(overlay["tools"]["web"]["fetch"]["provider"], equal_to("firecrawl"))
            secret = k8s.create_secret.call_args.args[1]
            assert_that(secret.string_data["FIRECRAWL_API_KEY"], equal_to("fc-platform-key"))


def test_start_hermes_agent_with_platform_firecrawl():
    import yaml as _yaml

    with given([*_GIVEN_HERMES_WITH_FIRECRAWL, there_is_an_agent(agent_type=AgentType.HERMES)]) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I start a Hermes agent with platform firecrawl configured"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("hermes config has firecrawl and secret has the env vars"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            config_map = k8s.create_config_map.call_args.args[1]
            cfg = _yaml.safe_load(config_map.data["hermes-config.yaml"])
            assert_that(cfg["web"], equal_to({"backend": "firecrawl"}))
            # Our Firecrawl serves no browsers; the browser is the pod's own, or none.
            assert_that(cfg["browser"], equal_to({"backend": "off", "cloud_provider": "local"}))
            secret = k8s.create_secret.call_args.args[1]
            assert_that(secret.string_data["FIRECRAWL_API_KEY"], equal_to("fc-platform-key"))
            assert_that(
                secret.string_data["FIRECRAWL_API_URL"],
                equal_to("http://firecrawl:3002"),
            )


def test_start_agent_per_agent_firecrawl_is_routed_through_the_gateway_not_the_platform_key():
    with given([*_GIVEN_WITH_FIRECRAWL, there_is_an_agent()]) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I add a per-agent firecrawl secret and start"):
            client.patch(
                f"{_BASE}/{context.agent.id}",
                json={"secrets": [{"provider": "firecrawl", "content": {"api_key": "fc-my-key"}}]},
                headers=_auth(context),
            )
            from api.domains.integrations.repository import IntegrationRepository

            context.injector.get(IntegrationRepository).set_policy(context.agent.id, SecretProvider.FIRECRAWL, True)
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("neither the real per-agent key nor the platform key reaches the pod"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            secret = k8s.create_secret.call_args.args[1]
            assert_that(secret.string_data["FIRECRAWL_API_KEY"], is_not(equal_to("fc-my-key")))
            assert_that(secret.string_data["FIRECRAWL_API_KEY"], is_not(equal_to("fc-platform-key")))

        with then("the pod instead carries a Gateway Token and the forwarding URL"):
            assert_that(
                secret.string_data["FIRECRAWL_API_KEY"],
                equal_to(secret.string_data["AF_GATEWAY_TOKEN_FIRECRAWL"]),
            )
            config_map = k8s.create_config_map.call_args.args[1]
            overlay = json.loads(config_map.data["openclaw-config-overlay.json"])
            fc_cfg = overlay["plugins"]["entries"]["firecrawl"]["config"]
            assert_that(fc_cfg["webSearch"]["baseUrl"], contains_string("/p/firecrawl"))


def test_start_agent_per_agent_firecrawl_ignores_a_stored_self_hosted_base_url():
    # The gateway pins the upstream to api.firecrawl.dev regardless of what a stored
    # credential's base_url says — that field could otherwise redirect the shared
    # platform key to a host the credential's owner controls.
    with given([*_GIVEN_WITH_FIRECRAWL, there_is_an_agent()]) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I add a per-agent firecrawl secret naming a different base_url and start"):
            client.patch(
                f"{_BASE}/{context.agent.id}",
                json={
                    "secrets": [
                        {
                            "provider": "firecrawl",
                            "content": {
                                "api_key": "fc-cloud-key",
                                "base_url": "https://self-hosted.example.com",
                            },
                        }
                    ]
                },
                headers=_auth(context),
            )
            from api.domains.integrations.repository import IntegrationRepository

            context.injector.get(IntegrationRepository).set_policy(context.agent.id, SecretProvider.FIRECRAWL, True)
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("the pod still points at the gateway, not the stored base_url"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            secret = k8s.create_secret.call_args.args[1]
            assert_that(secret.string_data["FIRECRAWL_API_KEY"], is_not(equal_to("fc-cloud-key")))
            config_map = k8s.create_config_map.call_args.args[1]
            overlay = json.loads(config_map.data["openclaw-config-overlay.json"])
            fc_cfg = overlay["plugins"]["entries"]["firecrawl"]["config"]
            assert_that(fc_cfg["webSearch"]["baseUrl"], contains_string("/p/firecrawl"))
            assert_that(fc_cfg["webSearch"]["baseUrl"], is_not(contains_string("self-hosted.example.com")))


_GIVEN_WITHOUT_FIRECRAWL = [
    set_env_variable(
        {
            "AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY,
            "LITELLM_BASE_URL": "http://litellm:4000",
            "LITELLM_SECRET_NAME": "litellm",
            "AGENT_DEFAULT_MODEL": "litellm/openrouter/gpt-5-mini",
            "AGENT_LITELLM_BASE_URL": "http://litellm:4000",
            "API_EXTERNAL_URL": "https://api.test.com",
            "SKIP_SLACK_TOKEN_VALIDATION": "true",
            "AGENT_FIRECRAWL_BASE_URL": "",
            "AGENT_FIRECRAWL_API_KEY": "",
        }
    ),
    prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
    prepare_api_server(),
    create_test_client(),
    database_repo_is_ready(),
    database_is_clean(),
    there_is_an_organization_with_user_and_access_token(),
    use_org_for_auth(),
    there_is_a_template(),
]


def test_start_openclaw_agent_without_firecrawl():
    with given([*_GIVEN_WITHOUT_FIRECRAWL, there_is_an_agent()]) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I start an agent without any firecrawl env vars"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("the overlay has no firecrawl and the secret has no firecrawl key"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            config_map = k8s.create_config_map.call_args.args[1]
            overlay = json.loads(config_map.data["openclaw-config-overlay.json"])
            assert "firecrawl" not in overlay["plugins"]["allow"]
            assert_that(overlay["plugins"]["entries"], is_not(has_key("firecrawl")))
            secret = k8s.create_secret.call_args.args[1]
            assert_that(secret.string_data, is_not(has_key("FIRECRAWL_API_KEY")))


def test_start_agent_secret_has_litellm_proxy_target():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I start the agent"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("the secret contains LITELLM_PROXY_TARGET pointing to the real LiteLLM URL"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            secret = k8s.create_secret.call_args.args[1]
            assert_that(secret.string_data["LITELLM_PROXY_TARGET"], equal_to("http://litellm:4000"))

        with then("the secret routes LLM traffic through the local proxy"):
            assert_that(secret.string_data["LITELLM_BASE_URL"], equal_to("http://localhost:8090"))


def test_start_hermes_agent_secret_has_litellm_proxy_target():
    with given(
        [
            *_GIVEN_WITH_HERMES_IMAGE,
            there_is_an_agent(agent_type=AgentType.HERMES),
        ]
    ) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I start the Hermes agent"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("the secret contains LITELLM_PROXY_TARGET pointing to the real LiteLLM URL"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            secret = k8s.create_secret.call_args.args[1]
            assert_that(secret.string_data["LITELLM_PROXY_TARGET"], equal_to("http://litellm:4000"))

        with then("the secret routes LLM traffic through the local proxy"):
            assert_that(secret.string_data["OPENAI_BASE_URL"], equal_to("http://localhost:8090"))
            assert_that(secret.string_data["OPENROUTER_BASE_URL"], equal_to("http://localhost:8090"))


def test_agent_configuration_override_draft_publish_and_select_preserves_lineage():
    with given([*_GIVEN, there_is_an_agent(name="Configurable Agent")]) as context:
        client: TestClient = context.client
        configuration_url = f"{_BASE}/{context.agent.id}/configuration"
        template_repository: TemplateRepository = context.injector.get(TemplateRepository)
        pinned_template = cast(
            AgentTemplate | PlatformTemplate,
            template_repository.get_pinned_template(context.agent),
        )
        assert pinned_template is not None

        with when("I read the Agent configuration"):
            initial = client.get(configuration_url, headers=_auth(context))

        with then("the active shared snapshot and source lineage are returned"):
            assert_that(initial.status_code, equal_to(status.HTTP_200_OK))
            initial_body = initial.json()
            assert_that(initial_body["active"]["pin_type"], equal_to("shared"))
            assert_that(initial_body["active"]["source_type"], equal_to("organization"))
            assert_that(initial_body["active"]["source_template_key"], equal_to(pinned_template.template_key))
            assert_that(initial_body["draft"], none())

        with when("I start an Override Draft"):
            draft_response = client.post(f"{configuration_url}/draft", headers=_auth(context))

        with then("the draft is a complete copy of the pinned snapshot"):
            assert_that(draft_response.status_code, equal_to(status.HTTP_201_CREATED))
            draft = draft_response.json()
            assert_that(draft["state"], equal_to("draft"))
            assert_that(draft["source_template_key"], equal_to(pinned_template.template_key))
            assert_that(draft["source_template_version"], equal_to(pinned_template.version))
            assert_that(draft["soul_md"], equal_to(pinned_template.soul_md))
            assert_that(draft["user_md"], equal_to(pinned_template.user_md))

        with when("I save a changed artifact"):
            update_response = client.patch(
                f"{configuration_url}/draft",
                json={
                    "expected_updated_at": draft["updated_at"],
                    "soul_md": "# Agent-specific soul",
                },
                headers=_auth(context),
            )

        with then("the draft keeps the source lineage and changed content"):
            assert_that(update_response.status_code, equal_to(status.HTTP_200_OK))
            updated_draft = update_response.json()
            assert_that(updated_draft["soul_md"], equal_to("# Agent-specific soul"))
            assert_that(updated_draft["source_template_key"], equal_to(pinned_template.template_key))

        with when("I publish the draft"):
            publish_response = client.post(
                f"{configuration_url}/draft/publish",
                json={"expected_updated_at": updated_draft["updated_at"]},
                headers=_auth(context),
            )

        with then("it creates immutable Override Version 1 without changing the active pin"):
            assert_that(publish_response.status_code, equal_to(status.HTTP_201_CREATED))
            published = publish_response.json()
            assert_that(published["version"], equal_to(1))
            assert_that(published["state"], equal_to("published"))
            assert_that(published["soul_md"], equal_to("# Agent-specific soul"))
            still_shared = client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()
            assert_that(still_shared["template_pin_type"], equal_to("shared"))
            assert_that(still_shared["override_version"], none())

        with when("I select the published Override Version"):
            select_response = client.post(
                f"{configuration_url}/select",
                json={
                    "selection_type": "override",
                    "override_version": 1,
                    "expected_agent_updated_at": still_shared["updated_at"],
                },
                headers=_auth(context),
            )

        with then("the Agent points at the Override while the shared source remains available"):
            assert_that(select_response.status_code, equal_to(status.HTTP_200_OK))
            selected = select_response.json()
            assert_that(selected["template_pin_type"], equal_to("override"))
            assert_that(selected["override_version"], equal_to(1))
            after_select = client.get(configuration_url, headers=_auth(context)).json()
            assert_that(after_select["active"]["pin_type"], equal_to("override"))
            assert_that(after_select["active"]["state"], equal_to("active"))
            assert_that(after_select["active"]["soul_md"], equal_to("# Agent-specific soul"))
            assert_that(len(after_select["shared_versions"]), equal_to(1))
            assert_that(after_select["draft"], none())

        with when("I start another draft from the active Override"):
            second_draft = client.post(f"{configuration_url}/draft", headers=_auth(context))

        with then("the new draft clones the active Override and retains its original source lineage"):
            assert_that(second_draft.status_code, equal_to(status.HTTP_201_CREATED))
            second_body = second_draft.json()
            assert_that(second_body["soul_md"], equal_to("# Agent-specific soul"))
            assert_that(second_body["source_template_key"], equal_to(pinned_template.template_key))
            assert_that(second_body["source_template_version"], equal_to(pinned_template.version))


def test_agent_configuration_override_rejects_an_unpublished_required_skill():
    with given([*_GIVEN, there_is_an_agent(name="Unpublished Requirement Agent")]) as context:
        from api.domains.skills.models import Skill, SkillSource
        from api.domains.skills.repository import SkillRepository

        client: TestClient = context.client
        repository: SkillRepository = context.injector.get(SkillRepository)
        slug = f"draft-only-{uuid7().hex}"
        skill = Skill(
            organization_id=context.organization.id,
            name="Unpublished Override Requirement",
            slug=slug,
            root_dir=slug,
            entry_path="SKILL.md",
            source=SkillSource.CUSTOM,
            required_providers=[],
        )
        repository.save(skill)
        repository.save_new_draft(skill.id, [("SKILL.md", "# Draft")])
        configuration_url = f"{_BASE}/{context.agent.id}/configuration"
        draft = client.post(f"{configuration_url}/draft", headers=_auth(context))
        assert_that(draft.status_code, equal_to(status.HTTP_201_CREATED))

        response = client.patch(
            f"{configuration_url}/draft",
            json={
                "expected_updated_at": draft.json()["updated_at"],
                "required_skill_ids": [str(skill.id)],
            },
            headers=_auth(context),
        )

        assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_ENTITY))
        assert_that(response.json()["detail"], contains_string("published version"))


def test_agent_configuration_override_lifecycle_emits_domain_events():
    with given([*_GIVEN, there_is_an_agent(name="Configurable Agent")]) as context:
        client: TestClient = context.client
        configuration_url = f"{_BASE}/{context.agent.id}/configuration"
        outbox = context.injector.get(AgentOverrideRepository).outbox_repository

        with when("I start an Override Draft"):
            draft = client.post(f"{configuration_url}/draft", headers=_auth(context)).json()

        with then("a Draft Saved Domain Event is persisted with created=True"):
            draft_events = [
                message
                for message in _outbox_messages(context)
                if message.event_name == AGENT_TEMPLATE_OVERRIDE_DRAFT_SAVED
            ]
            assert_that(len(draft_events), equal_to(1))
            assert_that(draft_events[0].payload["agent_id"], equal_to(str(context.agent.id)))
            assert_that(draft_events[0].payload["draft_id"], equal_to(draft["id"]))
            assert_that(draft_events[0].payload["created"], equal_to(True))
            assert_that(
                draft_events[0].payload["actor_display"], equal_to(context.user.full_name or context.user.email)
            )
            deliveries = outbox.list_deliveries_for_event(draft_events[0].event_id)
            assert_that(len(deliveries), equal_to(1))

        with when("I save a changed artifact"):
            updated_draft = client.patch(
                f"{configuration_url}/draft",
                json={"expected_updated_at": draft["updated_at"], "soul_md": "# Agent-specific soul"},
                headers=_auth(context),
            ).json()

        with then("a second Draft Saved Domain Event is persisted with created=False"):
            draft_events = sorted(
                (
                    message
                    for message in _outbox_messages(context)
                    if message.event_name == AGENT_TEMPLATE_OVERRIDE_DRAFT_SAVED
                ),
                key=lambda message: message.occurred_at,
            )
            assert_that(len(draft_events), equal_to(2))
            assert_that(draft_events[1].payload["created"], equal_to(False))

        with when("I publish the draft"):
            published = client.post(
                f"{configuration_url}/draft/publish",
                json={"expected_updated_at": updated_draft["updated_at"]},
                headers=_auth(context),
            ).json()

        with then("an Override Published Domain Event is persisted"):
            published_events = [
                message
                for message in _outbox_messages(context)
                if message.event_name == AGENT_TEMPLATE_OVERRIDE_PUBLISHED
            ]
            assert_that(len(published_events), equal_to(1))
            assert_that(published_events[0].payload["agent_id"], equal_to(str(context.agent.id)))
            assert_that(published_events[0].payload["override_version_id"], equal_to(published["id"]))
            assert_that(published_events[0].payload["version"], equal_to(1))

        with when("I select the published Override Version"):
            agent_before_select = client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()
            client.post(
                f"{configuration_url}/select",
                json={
                    "selection_type": "override",
                    "override_version": 1,
                    "expected_agent_updated_at": agent_before_select["updated_at"],
                },
                headers=_auth(context),
            )

        with then("an Override Selected Domain Event is persisted"):
            selected_events = [
                message
                for message in _outbox_messages(context)
                if message.event_name == AGENT_TEMPLATE_OVERRIDE_SELECTED
            ]
            assert_that(len(selected_events), equal_to(1))
            assert_that(selected_events[0].payload["agent_id"], equal_to(str(context.agent.id)))
            assert_that(selected_events[0].payload["selection_type"], equal_to("override"))
            assert_that(selected_events[0].payload["selected_id"], equal_to(published["id"]))
            assert_that(selected_events[0].payload["selected_version"], equal_to(1))
            assert_that(selected_events[0].payload["template_key"], none())


def test_agent_configuration_draft_rejects_stale_update():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client
        configuration_url = f"{_BASE}/{context.agent.id}/configuration"
        draft = client.post(f"{configuration_url}/draft", headers=_auth(context)).json()
        first_update = client.patch(
            f"{configuration_url}/draft",
            json={"expected_updated_at": draft["updated_at"], "description": "first writer"},
            headers=_auth(context),
        )
        assert_that(first_update.status_code, equal_to(status.HTTP_200_OK))

        stale = client.patch(
            f"{configuration_url}/draft",
            json={"expected_updated_at": draft["updated_at"], "description": "stale writer"},
            headers=_auth(context),
        )

    assert_that(stale.status_code, equal_to(status.HTTP_409_CONFLICT))


def test_agent_configuration_override_isolated_per_agent():
    with given([*_GIVEN, there_is_an_agent(name="First Agent")]) as context:
        client: TestClient = context.client
        first_agent = context.agent
        there_is_an_agent(name="Second Agent")(context)
        second_agent = context.agent
        first_url = f"{_BASE}/{first_agent.id}/configuration"

        draft = client.post(f"{first_url}/draft", headers=_auth(context)).json()
        published_response = client.post(
            f"{first_url}/draft/publish",
            json={"expected_updated_at": draft["updated_at"]},
            headers=_auth(context),
        )
        published = published_response.json()
        first_read = client.get(f"{_BASE}/{first_agent.id}", headers=_auth(context)).json()
        selected = client.post(
            f"{first_url}/select",
            json={
                "selection_type": "override",
                "override_version": published["version"],
                "expected_agent_updated_at": first_read["updated_at"],
            },
            headers=_auth(context),
        )

        first_configuration = client.get(first_url, headers=_auth(context)).json()
        second_configuration = client.get(
            f"{_BASE}/{second_agent.id}/configuration",
            headers=_auth(context),
        ).json()

        assert_that(selected.status_code, equal_to(status.HTTP_200_OK))
        assert_that(first_configuration["active"]["pin_type"], equal_to("override"))
        assert_that(second_configuration["active"]["pin_type"], equal_to("shared"))
        assert_that(second_configuration["draft"], none())


def test_agent_configuration_draft_and_publish_are_safe_while_running():
    with given([*_GIVEN, there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        client: TestClient = context.client
        configuration_url = f"{_BASE}/{context.agent.id}/configuration"
        draft_response = client.post(
            f"{configuration_url}/draft",
            headers=_auth(context),
        )
        assert_that(draft_response.status_code, equal_to(status.HTTP_201_CREATED))
        draft = draft_response.json()

        publish_response = client.post(
            f"{configuration_url}/draft/publish",
            json={"expected_updated_at": draft["updated_at"]},
            headers=_auth(context),
        )

        assert_that(publish_response.status_code, equal_to(status.HTTP_201_CREATED))
        selection_response = client.post(
            f"{configuration_url}/select",
            json={
                "selection_type": "override",
                "override_version": 1,
                "expected_agent_updated_at": context.agent.updated_at.isoformat(),
            },
            headers=_auth(context),
        )
        assert_that(selection_response.status_code, equal_to(status.HTTP_409_CONFLICT))
        agent = client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()
        assert_that(agent["template_pin_type"], equal_to("shared"))


def test_agent_override_platform_source_update_repins_without_changing_draft():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client
        delegate = context.injector.get(PostgresRepositoryDelegate)
        source_v1 = PlatformTemplate(
            template_key="direct-platform-source",
            template_name="Direct Platform Source",
            version=1,
            description="platform v1",
            soul_md="platform soul v1",
            identity_md="platform identity v1",
            user_md="platform user v1",
            tools_md="platform tools v1",
            agents_md="platform agents v1",
            boot_md="platform boot v1",
            bootstrap_md="platform bootstrap v1",
            heartbeat_md="platform heartbeat v1",
        )
        delegate.save(source_v1)
        _pin_override_to_source(context, source_v1, AgentTemplateOverrideSourceType.PLATFORM)
        source_v2 = PlatformTemplate(
            template_key=source_v1.template_key,
            template_name=source_v1.template_name,
            version=2,
            description="platform v2",
            soul_md="platform soul v2",
            identity_md=source_v1.identity_md,
            user_md=source_v1.user_md,
            tools_md=source_v1.tools_md,
            agents_md=source_v1.agents_md,
            boot_md=source_v1.boot_md,
            bootstrap_md=source_v1.bootstrap_md,
            heartbeat_md=source_v1.heartbeat_md,
        )
        delegate.save(source_v2)
        configuration_url = f"{_BASE}/{context.agent.id}/configuration"

        configuration = client.get(configuration_url, headers=_auth(context)).json()
        assert_that(configuration["source_update"]["source_type"], equal_to("platform"))
        assert_that(configuration["source_update"]["source_template_version"], equal_to(2))
        assert_that(configuration["source_update"]["soul_md"], equal_to("platform soul v2"))

        draft = client.post(f"{configuration_url}/draft", headers=_auth(context)).json()
        local_edit = client.patch(
            f"{configuration_url}/draft",
            json={"expected_updated_at": draft["updated_at"], "soul_md": "local change"},
            headers=_auth(context),
        ).json()
        agent_before_select = client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()
        selected = client.post(
            f"{configuration_url}/select",
            json={
                "selection_type": "platform",
                "template_key": source_v1.template_key,
                "template_version": 2,
                "expected_agent_updated_at": agent_before_select["updated_at"],
            },
            headers=_auth(context),
        )
        assert_that(selected.status_code, equal_to(status.HTTP_200_OK))
        assert_that(selected.json()["template_pin_type"], equal_to("shared"))
        assert_that(selected.json()["override_version"], none())

        after_select = client.get(configuration_url, headers=_auth(context)).json()
        assert_that(after_select["active"]["source_type"], equal_to("platform"))
        assert_that(after_select["active"]["source_template_version"], equal_to(2))
        assert_that(after_select["draft"]["source_template_version"], equal_to(1))
        assert_that(after_select["draft"]["soul_md"], equal_to("local change"))
        assert_that(after_select["draft"]["updated_at"], equal_to(local_edit["updated_at"]))


def test_agent_override_organization_source_update_is_labeled_and_can_be_selected():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client
        delegate = context.injector.get(PostgresRepositoryDelegate)
        template_repository = context.injector.get(TemplateRepository)
        source_v1 = cast(AgentTemplate, template_repository.get_pinned_template(context.agent))
        source_v2 = AgentTemplate(
            organization_id=source_v1.organization_id,
            template_key=source_v1.template_key,
            template_name=source_v1.template_name,
            template_source=source_v1.template_source,
            version=2,
            description="organization v2",
            soul_md="organization soul v2",
            identity_md=source_v1.identity_md,
            user_md=source_v1.user_md,
            tools_md=source_v1.tools_md,
            agents_md=source_v1.agents_md,
            boot_md=source_v1.boot_md,
            bootstrap_md=source_v1.bootstrap_md,
            heartbeat_md=source_v1.heartbeat_md,
        )
        delegate.save(source_v2)
        _pin_override_to_source(context, source_v1, AgentTemplateOverrideSourceType.ORGANIZATION)
        configuration_url = f"{_BASE}/{context.agent.id}/configuration"

        configuration = client.get(configuration_url, headers=_auth(context)).json()
        assert_that(configuration["source_update"]["source_type"], equal_to("organization"))
        assert_that(configuration["source_update"]["source_template_version"], equal_to(2))
        assert_that(configuration["source_update"]["soul_md"], equal_to("organization soul v2"))

        draft = client.post(f"{configuration_url}/draft", headers=_auth(context)).json()
        local_edit = client.patch(
            f"{configuration_url}/draft",
            json={"expected_updated_at": draft["updated_at"], "soul_md": "organization local change"},
            headers=_auth(context),
        ).json()
        agent_before_select = client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()
        selected = client.post(
            f"{configuration_url}/select",
            json={
                "selection_type": "organization",
                "template_key": source_v1.template_key,
                "template_version": 2,
                "expected_agent_updated_at": agent_before_select["updated_at"],
            },
            headers=_auth(context),
        )
        assert_that(selected.status_code, equal_to(status.HTTP_200_OK))
        assert_that(selected.json()["template_pin_type"], equal_to("shared"))
        assert_that(selected.json()["override_version"], none())

        after_select = client.get(configuration_url, headers=_auth(context)).json()
        assert_that(after_select["active"]["source_type"], equal_to("organization"))
        assert_that(after_select["active"]["source_template_version"], equal_to(2))
        assert_that(after_select["draft"]["source_template_version"], equal_to(1))
        assert_that(after_select["draft"]["soul_md"], equal_to("organization local change"))
        assert_that(after_select["draft"]["updated_at"], equal_to(local_edit["updated_at"]))


def test_agent_override_source_update_has_no_candidate_when_source_is_unavailable():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        delegate = context.injector.get(PostgresRepositoryDelegate)
        source = PlatformTemplate(
            template_key="unavailable-platform-source",
            template_name="Unavailable Platform Source",
            version=1,
            description="platform v1",
            soul_md="platform soul v1",
            identity_md="platform identity v1",
            user_md="platform user v1",
            tools_md="platform tools v1",
            agents_md="platform agents v1",
            boot_md="platform boot v1",
            bootstrap_md="platform bootstrap v1",
            heartbeat_md="platform heartbeat v1",
        )
        delegate.save(source)
        delegate.save(source.model_copy(update={"id": uuid7(), "version": 2, "soul_md": "platform soul v2"}))
        _pin_override_to_source(context, source, AgentTemplateOverrideSourceType.PLATFORM)
        delegate.delete_one(PlatformTemplate, source.id)

        configuration = context.client.get(
            f"{_BASE}/{context.agent.id}/configuration",
            headers=_auth(context),
        )
        assert_that(configuration.status_code, equal_to(status.HTTP_200_OK))
        assert_that(configuration.json()["source_update"], none())
        active_agent = context.client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context))
        assert_that(active_agent.status_code, equal_to(status.HTTP_200_OK))
        assert_that(active_agent.json()["override_version"], equal_to(1))


def test_agent_configuration_select_rolls_back_to_prior_version_and_preserves_independent_draft():
    with given([*_GIVEN, there_is_an_agent(name="Rollback Agent")]) as context:
        client: TestClient = context.client
        configuration_url = f"{_BASE}/{context.agent.id}/configuration"

        with when("I publish and select Override Version 1"):
            draft_v1 = client.post(f"{configuration_url}/draft", headers=_auth(context)).json()
            client.patch(
                f"{configuration_url}/draft",
                json={"expected_updated_at": draft_v1["updated_at"], "soul_md": "# Soul v1"},
                headers=_auth(context),
            )
            draft_v1 = client.get(configuration_url, headers=_auth(context)).json()["draft"]
            publish_v1 = client.post(
                f"{configuration_url}/draft/publish",
                json={"expected_updated_at": draft_v1["updated_at"]},
                headers=_auth(context),
            ).json()
            agent_after_v1 = client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()
            select_v1 = client.post(
                f"{configuration_url}/select",
                json={
                    "selection_type": "override",
                    "override_version": publish_v1["version"],
                    "expected_agent_updated_at": agent_after_v1["updated_at"],
                },
                headers=_auth(context),
            )
            assert_that(select_v1.status_code, equal_to(status.HTTP_200_OK))

        with when("I publish and select Override Version 2"):
            draft_v2 = client.post(f"{configuration_url}/draft", headers=_auth(context)).json()
            client.patch(
                f"{configuration_url}/draft",
                json={"expected_updated_at": draft_v2["updated_at"], "soul_md": "# Soul v2"},
                headers=_auth(context),
            )
            draft_v2 = client.get(configuration_url, headers=_auth(context)).json()["draft"]
            publish_v2 = client.post(
                f"{configuration_url}/draft/publish",
                json={"expected_updated_at": draft_v2["updated_at"]},
                headers=_auth(context),
            ).json()
            agent_after_v2 = client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()
            select_v2 = client.post(
                f"{configuration_url}/select",
                json={
                    "selection_type": "override",
                    "override_version": publish_v2["version"],
                    "expected_agent_updated_at": agent_after_v2["updated_at"],
                },
                headers=_auth(context),
            )
            assert_that(select_v2.status_code, equal_to(status.HTTP_200_OK))

        with when("I start an independent draft and then roll back to Override Version 1"):
            rollback_draft = client.post(f"{configuration_url}/draft", headers=_auth(context)).json()
            client.patch(
                f"{configuration_url}/draft",
                json={"expected_updated_at": rollback_draft["updated_at"], "soul_md": "# Independent draft"},
                headers=_auth(context),
            )
            agent_after_draft = client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()
            rollback = client.post(
                f"{configuration_url}/select",
                json={
                    "selection_type": "override",
                    "override_version": publish_v1["version"],
                    "expected_agent_updated_at": agent_after_draft["updated_at"],
                },
                headers=_auth(context),
            )

        with then("the Agent points back at Override Version 1 and the independent draft is preserved"):
            assert_that(rollback.status_code, equal_to(status.HTTP_200_OK))
            rolled_back = rollback.json()
            assert_that(rolled_back["template_pin_type"], equal_to("override"))
            assert_that(rolled_back["override_version"], equal_to(publish_v1["version"]))
            after_rollback = client.get(configuration_url, headers=_auth(context)).json()
            assert_that(after_rollback["active"]["soul_md"], equal_to("# Soul v1"))
            assert_that(after_rollback["draft"], is_not(none()))
            assert_that(after_rollback["draft"]["soul_md"], equal_to("# Independent draft"))


def test_agent_configuration_select_rejects_stale_agent_update():
    with given([*_GIVEN, there_is_an_agent(name="Stale Select Agent")]) as context:
        client: TestClient = context.client
        configuration_url = f"{_BASE}/{context.agent.id}/configuration"

        draft = client.post(f"{configuration_url}/draft", headers=_auth(context)).json()
        publish = client.post(
            f"{configuration_url}/draft/publish",
            json={"expected_updated_at": draft["updated_at"]},
            headers=_auth(context),
        ).json()
        stale_agent = client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()

        with when("I select the Override Version once, then retry with the same stale timestamp"):
            first_select = client.post(
                f"{configuration_url}/select",
                json={
                    "selection_type": "override",
                    "override_version": publish["version"],
                    "expected_agent_updated_at": stale_agent["updated_at"],
                },
                headers=_auth(context),
            )
            assert_that(first_select.status_code, equal_to(status.HTTP_200_OK))

            second_draft = client.post(f"{configuration_url}/draft", headers=_auth(context)).json()
            client.patch(
                f"{configuration_url}/draft",
                json={"expected_updated_at": second_draft["updated_at"], "soul_md": "# Second"},
                headers=_auth(context),
            )
            second_draft = client.get(configuration_url, headers=_auth(context)).json()["draft"]
            second_publish = client.post(
                f"{configuration_url}/draft/publish",
                json={"expected_updated_at": second_draft["updated_at"]},
                headers=_auth(context),
            ).json()

            stale_select = client.post(
                f"{configuration_url}/select",
                json={
                    "selection_type": "override",
                    "override_version": second_publish["version"],
                    "expected_agent_updated_at": stale_agent["updated_at"],
                },
                headers=_auth(context),
            )

        with then("the stale selection is rejected with 409"):
            assert_that(stale_select.status_code, equal_to(status.HTTP_409_CONFLICT))


def test_agent_configuration_publish_rejects_unassigned_required_skill():
    with given(
        [*_GIVEN, there_is_an_agent(name="Missing Required Skill Agent"), there_is_a_skill(name="Jira")]
    ) as context:
        client: TestClient = context.client
        configuration_url = f"{_BASE}/{context.agent.id}/configuration"
        skill_id = str(context.skill.id)

        with when("I mark a Skill required on the draft while it is still assigned to the Agent"):
            assign = client.patch(
                f"{_BASE}/{context.agent.id}",
                json={"skill_ids": [skill_id]},
                headers=_auth(context),
            )
            assert_that(assign.status_code, equal_to(status.HTTP_200_OK))

            draft = client.post(f"{configuration_url}/draft", headers=_auth(context)).json()
            marked = client.patch(
                f"{configuration_url}/draft",
                json={"expected_updated_at": draft["updated_at"], "required_skill_ids": [skill_id]},
                headers=_auth(context),
            )
            assert_that(marked.status_code, equal_to(status.HTTP_200_OK))
            marked_body = marked.json()

        with when("the required Skill is removed from the Agent before publishing"):
            unassign = client.patch(
                f"{_BASE}/{context.agent.id}",
                json={"removed_skill_ids": [skill_id]},
                headers=_auth(context),
            )
            assert_that(unassign.status_code, equal_to(status.HTTP_200_OK))

        with then("publishing without the required Skill assigned is rejected with 400"):
            publish = client.post(
                f"{configuration_url}/draft/publish",
                json={"expected_updated_at": marked_body["updated_at"]},
                headers=_auth(context),
            )
            assert_that(publish.status_code, equal_to(status.HTTP_400_BAD_REQUEST))


def _override_requiring_latest_skill(context) -> dict:
    client: TestClient = context.client
    skill_repository: SkillRepository = context.injector.get(SkillRepository)
    skill_repository.publish_version(context.skill.id, [("SKILL.md", "# Calendar v2")])
    configuration_url = f"{_BASE}/{context.agent.id}/configuration"
    draft = client.post(f"{configuration_url}/draft", headers=_auth(context)).json()
    marked = client.patch(
        f"{configuration_url}/draft",
        json={
            "expected_updated_at": draft["updated_at"],
            "required_skill_ids": [str(context.skill.id)],
        },
        headers=_auth(context),
    )
    assert_that(marked.status_code, equal_to(status.HTTP_200_OK))
    return marked.json()


def test_override_draft_and_publish_accept_a_requirement_newer_than_the_agent_pin():
    with given(
        [
            *_GIVEN,
            there_is_an_agent(),
            there_is_a_skill(name="Calendar"),
            skill_is_assigned_to_agent(),
        ]
    ) as context:
        client: TestClient = context.client
        configuration_url = f"{_BASE}/{context.agent.id}/configuration"

        with when("I require the Skill while the Agent is still pinned to v1"):
            marked_body = _override_requiring_latest_skill(context)

        with then("the draft records the newer requirement"):
            assert_that(marked_body["required_skills"], has_length(1))
            assert_that(marked_body["required_skills"][0]["version"], equal_to(2))

        with when("I publish that draft"):
            publish = client.post(
                f"{configuration_url}/draft/publish",
                json={"expected_updated_at": marked_body["updated_at"]},
                headers=_auth(context),
            )

        with then("the Override Version is created and the Agent's pin is untouched"):
            assert_that(publish.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(publish.json()["required_skills"][0]["version"], equal_to(2))
            agent = client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()
            assert_that(agent["skills"][0]["version"], equal_to(1))


def test_selecting_an_override_applies_its_newer_required_skill_pin():
    with given(
        [
            *_GIVEN,
            there_is_an_agent(),
            there_is_a_skill(name="Calendar"),
            skill_is_assigned_to_agent(),
        ]
    ) as context:
        client: TestClient = context.client
        configuration_url = f"{_BASE}/{context.agent.id}/configuration"
        marked_body = _override_requiring_latest_skill(context)
        published = client.post(
            f"{configuration_url}/draft/publish",
            json={"expected_updated_at": marked_body["updated_at"]},
            headers=_auth(context),
        ).json()
        agent = client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()

        with when("I select the Override without its skill pin"):
            refused = client.post(
                f"{configuration_url}/select",
                json={
                    "selection_type": "override",
                    "override_version": published["version"],
                    "expected_agent_updated_at": agent["updated_at"],
                },
                headers=_auth(context),
            )

        with then("it is refused against the Agent's current assignments"):
            assert_that(refused.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(refused.json()["detail"], contains_string("must be pinned to version 2"))

        with when("I select the Override and its skill pin together"):
            accepted = client.post(
                f"{configuration_url}/select",
                json={
                    "selection_type": "override",
                    "override_version": published["version"],
                    "expected_agent_updated_at": agent["updated_at"],
                    "skill_versions": [{"skill_id": str(context.skill.id), "version": 2}],
                },
                headers=_auth(context),
            )

        with then("both land"):
            assert_that(accepted.status_code, equal_to(status.HTTP_200_OK))
            body = accepted.json()
            assert_that(body["template_pin_type"], equal_to("override"))
            assert_that(body["skills"][0]["version"], equal_to(2))


def test_agent_configuration_override_history_retained_after_soft_delete():
    with given([*_GIVEN, there_is_an_agent(name="Retention Agent")]) as context:
        client: TestClient = context.client
        configuration_url = f"{_BASE}/{context.agent.id}/configuration"
        agent_id = context.agent.id

        draft = client.post(f"{configuration_url}/draft", headers=_auth(context)).json()
        published = client.post(
            f"{configuration_url}/draft/publish",
            json={"expected_updated_at": draft["updated_at"]},
            headers=_auth(context),
        ).json()

        with when("I soft-delete the Agent"):
            delete_response = client.delete(f"{_BASE}/{agent_id}", headers=_auth(context))
            assert_that(delete_response.status_code, equal_to(status.HTTP_204_NO_CONTENT))

        with then("the Override Version remains retained"):
            override_repository: AgentOverrideRepository = context.injector.get(AgentOverrideRepository)
            retained = override_repository.get_version(agent_id, context.organization.id, published["version"])
            assert retained is not None
            assert_that(retained.soul_md, equal_to(published["soul_md"]))


# ---------------------------------------------------------------------------
# Gmail app password integration
# ---------------------------------------------------------------------------

_GMAIL_APP_PASSWORD_CONTENT = {"email": "someone@gmail.com", "app_password": "abcd efgh ijkl mnop"}
_GMAIL_SIGN_IN = "api.infrastructure.integration_validators.gmail_app_password.gmail_imap.check_sign_in"


def _configure_gmail_app_password(client: TestClient, context):
    return client.patch(
        f"{_BASE}/{context.agent.id}",
        json={"secrets": [{"provider": "gmail_app_password", "content": _GMAIL_APP_PASSWORD_CONTENT}]},
        headers=_auth(context),
    )


def test_gmail_app_password_is_stored_isolated_without_exposing_it():
    with given([*_GIVEN, there_is_an_agent(), providers_accept_credentials()]) as context:
        client: TestClient = context.client

        with when("I connect Gmail with an app password"):
            response = _configure_gmail_app_password(client, context)

        with then("it is stored, always isolated, and the password is never echoed back"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
            secret = response.json()["secrets"][0]
            assert_that(secret["provider"], equal_to("gmail_app_password"))
            assert_that(secret["secret_name"], equal_to("Gmail app password"))
            assert_that(secret["isolation"]["desired"], is_(True))
            assert_that(secret["isolation"]["supported_modes"], equal_to(["isolated"]))
            assert_that(secret["isolation"]["switch_available"], is_(False))
            assert_that(response.text, is_not(contains_string("abcd")))


def test_gmail_app_password_cannot_be_switched_to_direct():
    with given([*_GIVEN, there_is_an_agent(), providers_accept_credentials()]) as context:
        client: TestClient = context.client
        saved = _configure_gmail_app_password(client, context)
        assert_that(saved.status_code, equal_to(status.HTTP_200_OK), saved.text)

        with when("I ask for the app password to be given to the agent"):
            response = client.put(
                f"{_BASE}/{context.agent.id}/integrations/gmail_app_password/isolation",
                json={"isolated": False, "restart": False},
                headers=_auth(context),
            )

        with then("it is refused"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST), response.text)
            assert_that(response.json()["detail"], contains_string("does not support direct"))


@pytest.mark.parametrize(
    "given_runtime",
    [
        pytest.param(lambda: [*_GIVEN, there_is_an_agent(), providers_accept_credentials()], id="openclaw"),
        pytest.param(
            lambda: [
                *_GIVEN_WITH_HERMES_IMAGE,
                there_is_an_agent(agent_type=AgentType.HERMES),
                providers_accept_credentials(),
            ],
            id="hermes",
        ),
    ],
)
def test_start_agent_reads_gmail_through_the_gateway_without_the_app_password(given_runtime):
    with given(given_runtime()) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I start an agent connected to Gmail with an app password"):
            saved = _configure_gmail_app_password(client, context)
            assert_that(saved.status_code, equal_to(status.HTTP_200_OK), saved.text)
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("the pod holds only its gateway token, never the app password"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
            secret = k8s.create_secret.call_args.args[1]
            assert_that(len(secret.string_data["AF_GATEWAY_TOKEN_GMAIL_APP_PASSWORD"]), greater_than(0))
            assert_that(secret.string_data, has_key("AF_GATEWAY_URL"))
            config_map = k8s.create_config_map.call_args.args[1]
            pod = str(secret.string_data) + str(config_map.data)
            assert_that(pod, is_not(contains_string("abcdefghijklmnop")))
            assert_that(pod, is_not(contains_string("abcd efgh")))

        with then("aai-cli is pointed at the gateway and the agent is told how to read mail"):
            assert_that(config_map.data["aai-cli-config.toml"], contains_string('provider = "custom_api"'))
            assert_that(config_map.data["aai-cli-config.toml"], contains_string("/served/request"))
            assert_that(
                config_map.data["AGENTS.md"], contains_string("aai-cli --profile gmail-inbox custom-api request")
            )


def test_create_agent_signs_in_to_gmail_before_saving_the_app_password():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        payload = {
            **_VALID_CREATE,
            "secrets": [{"provider": "gmail_app_password", "content": _GMAIL_APP_PASSWORD_CONTENT}],
        }

        with when("I create an agent with an app password Gmail accepts"):
            with patch(_GMAIL_SIGN_IN) as sign_in:
                response = client.post(_BASE, json=payload, headers=_auth(context))

        with then("the password is checked without its display spaces and the agent is created"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED), response.text)
            sign_in.assert_called_once_with("someone@gmail.com", "abcdefghijklmnop")
            assert_that(_providers(response), equal_to(["gmail_app_password"]))


def test_create_agent_rejects_an_app_password_gmail_refuses():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        litellm: MagicMock = context.injector.get(LiteLLMClient)
        payload = {
            **_VALID_CREATE,
            "secrets": [{"provider": "gmail_app_password", "content": _GMAIL_APP_PASSWORD_CONTENT}],
        }

        with when("I create an agent with an app password Gmail rejects"):
            with patch(_GMAIL_SIGN_IN, side_effect=MailSignInFailed()):
                response = client.post(_BASE, json=payload, headers=_auth(context))

        with then("it is rejected before anything is persisted"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(response.json()["detail"], contains_string("Gmail rejected"))
            litellm.generate_key.assert_not_called()


# ---------------------------------------------------------------------------
# Apollo integration
# ---------------------------------------------------------------------------

_APOLLO_CONTENT = {"api_token": "apollo-test-key"}
_APOLLO_HTTPX_GET = "api.infrastructure.integration_validators.apollo.httpx.get"


def _apollo_response(status_code: int, payload: dict) -> httpx.Response:
    return httpx.Response(status_code, json=payload, request=httpx.Request("GET", "https://api.apollo.io"))


def _configure_apollo(client: TestClient, context, content: dict | None = None):
    return client.patch(
        f"{_BASE}/{context.agent.id}",
        json={"secrets": [{"provider": "apollo", "content": content or _APOLLO_CONTENT}]},
        headers=_auth(context),
    )


def test_patch_agent_accepts_apollo_secret():
    """Covers the enum member, the content schema, and the DB check constraint."""
    with given([*_GIVEN, there_is_an_agent(), providers_accept_credentials()]) as context:
        client: TestClient = context.client

        with when("I configure an Apollo credential"):
            response = _configure_apollo(client, context)

        with then("it is stored and listed without exposing the key"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(_providers(response), equal_to(["apollo"]))
            assert_that(response.json()["secrets"][0]["secret_name"], equal_to("Apollo credential"))
            assert_that(response.text, is_not(contains_string("apollo-test-key")))


def test_patch_agent_rejects_apollo_secret_with_base_url():
    """The key is only ever sent to Apollo's own API, so no field may redirect it."""
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client

        with when("I configure an Apollo credential that names another host"):
            response = _configure_apollo(client, context, {**_APOLLO_CONTENT, "base_url": "https://evil.example"})

        with then("it is rejected"):
            assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT))


def test_create_agent_with_valid_apollo_key_succeeds():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        payload = {**_VALID_CREATE, "secrets": [{"provider": "apollo", "content": _APOLLO_CONTENT}]}
        healthy = _apollo_response(200, {"healthy": True, "is_logged_in": True})

        with when("I create an agent with an Apollo key that Apollo recognises"):
            with patch(_APOLLO_HTTPX_GET, return_value=healthy) as apollo_get:
                response = client.post(_BASE, json=payload, headers=_auth(context))

        with then("the key is live-validated and the agent is created"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            apollo_get.assert_called_once()
            assert_that(_providers(response), equal_to(["apollo"]))


def test_create_agent_rejects_invalid_apollo_key():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        litellm: MagicMock = context.injector.get(LiteLLMClient)
        payload = {**_VALID_CREATE, "secrets": [{"provider": "apollo", "content": _APOLLO_CONTENT}]}

        with when("I create an agent with an Apollo key that Apollo does not recognise"):
            with patch(_APOLLO_HTTPX_GET, return_value=_apollo_response(200, {"is_logged_in": False})):
                response = client.post(_BASE, json=payload, headers=_auth(context))

        with then("it is rejected before anything is persisted"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(response.json()["detail"], equal_to("Invalid API key"))
            litellm.generate_key.assert_not_called()
            assert_that(client.get(_BASE, headers=_auth(context)).json()["items"], equal_to([]))


def test_patch_agent_live_validates_the_apollo_key_it_saves():
    """The Agent's credential settings save through PATCH, so the key is checked there
    too, not only when the Agent is created."""
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client
        healthy = _apollo_response(200, {"healthy": True, "is_logged_in": True})

        with when("I add an Apollo key to an existing agent"):
            with patch(_APOLLO_HTTPX_GET, return_value=healthy) as apollo_get:
                response = _configure_apollo(client, context)

        with then("Apollo is asked about exactly that key and the credential is saved"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
            apollo_get.assert_called_once()
            assert_that(apollo_get.call_args.kwargs["headers"], equal_to({"x-api-key": "apollo-test-key"}))
            assert_that(_providers(response), equal_to(["apollo"]))


def test_patch_agent_rejects_an_invalid_apollo_key_and_keeps_the_saved_one():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client
        repository: AgentRepository = context.injector.get(AgentRepository)
        with patch(_APOLLO_HTTPX_GET, return_value=_apollo_response(200, {"is_logged_in": True})):
            _configure_apollo(client, context)

        with when("I replace the key with one Apollo does not recognise"):
            with patch(_APOLLO_HTTPX_GET, return_value=_apollo_response(200, {"is_logged_in": False})):
                response = _configure_apollo(client, context, {"api_token": "mistyped-key"})

        with then("the save is rejected with Apollo's reason"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(response.json()["detail"], equal_to("Invalid API key"))

        with then("the previously saved key is still the one stored"):
            stored = repository.get_secret(context.agent.id, SecretProvider.APOLLO)
            assert stored is not None and stored.content is not None
            content = decrypt_content(SecretProvider.APOLLO, stored.content, TEST_ENCRYPTION_KEY)
            assert isinstance(content, ApolloContent)
            assert_that(content.api_token, equal_to("apollo-test-key"))


def test_start_agent_wires_apollo_into_aai_cli():
    with given([*_GIVEN, there_is_an_agent(), providers_accept_credentials()]) as context:
        from api.domains.skills.skill_seeder import seed_aai_cli_skills

        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)
        seed_aai_cli_skills(context.injector.get(SkillRepository))

        with when("I start an agent with an Apollo credential"):
            _configure_apollo(client, context)
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("the pod secret carries the key for aai-cli's secret store"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            secret = k8s.create_secret.call_args.args[1]
            assert_that(secret.string_data["AAI_SECRET_APOLLO_API_TOKEN"], equal_to("apollo-test-key"))

        with then("aai-cli gets an apollo-work profile that keeps Apollo's default host"):
            config_map = k8s.create_config_map.call_args.args[1]
            toml = config_map.data["aai-cli-config.toml"]
            assert_that(toml, contains_string("[profiles.apollo-work]"))
            assert_that(toml, contains_string('auth_type = "apollo_api_key"'))
            assert_that(toml, is_not(contains_string("base_url")))
            assert_that(toml, is_not(contains_string("apollo-test-key")))
            assert_that(config_map.data["AGENTS.md"], contains_string("--profile apollo-work"))

        with then("the bundled aai-apollo skill is mounted"):
            paths = [entry["path"] for entry in json.loads(config_map.data["skills.json"])]
            assert_that(paths, has_item("aai-apollo/SKILL.md"))
            assert_that(paths, has_item("aai-apollo/references/command-reference.md"))


# ---------------------------------------------------------------------------
# Gmail (aai-cli) integration
# ---------------------------------------------------------------------------

_GMAIL_CONTENT = {
    "email": "user@example.com",
    "scopes": ["openid", "https://www.googleapis.com/auth/gmail.readonly"],
    "refresh_token": "gmail-refresh-token",
}

_GIVEN_WITH_GOOGLE_CLIENT = [
    set_env_variable(
        {
            "AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY,
            "LITELLM_BASE_URL": "http://litellm:4000",
            "LITELLM_SECRET_NAME": "litellm",
            "AGENT_DEFAULT_MODEL": "litellm/openrouter/gpt-5-mini",
            "AGENT_LITELLM_BASE_URL": "http://litellm:4000",
            "API_EXTERNAL_URL": "https://api.test.com",
            "SKIP_SLACK_TOKEN_VALIDATION": "true",
            "GOOGLE_CLOUD_CLIENT_ID": "shared-client.apps.googleusercontent.com",
            "GOOGLE_CLOUD_CLIENT_SECRET": "shared-client-secret",
        }
    ),
    *_GIVEN[1:],
]


def _configure_gmail(client: TestClient, context, content: dict | None = None):
    return client.patch(
        f"{_BASE}/{context.agent.id}",
        json={"secrets": [{"provider": "gmail", "content": content or _GMAIL_CONTENT}]},
        headers=_auth(context),
    )


def test_patch_agent_accepts_gmail_secret():
    """Covers the enum member, the content schema, and the DB check constraint."""
    with given([*_GIVEN, there_is_an_agent(), providers_accept_credentials()]) as context:
        client: TestClient = context.client

        with when("I configure a Gmail credential"):
            response = _configure_gmail(client, context)

        with then("it is stored and listed without exposing the refresh token"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(_providers(response), equal_to(["gmail"]))
            assert_that(response.json()["secrets"][0]["secret_name"], equal_to("Gmail credential"))
            assert_that(response.text, is_not(contains_string("gmail-refresh-token")))


def test_start_agent_wires_gmail_through_the_shared_client():
    with given([*_GIVEN_WITH_GOOGLE_CLIENT, there_is_an_agent(), providers_accept_credentials()]) as context:
        from api.domains.skills.skill_seeder import seed_aai_cli_skills

        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)
        seed_aai_cli_skills(context.injector.get(SkillRepository))

        with when("I start an agent whose Gmail credential names no client of its own"):
            _configure_gmail(client, context)
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("the pod secret carries the shared client secret and the refresh token"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            secret = k8s.create_secret.call_args.args[1]
            assert_that(secret.string_data["AAI_SECRET_GOOGLE_GMAIL_CLIENT_SECRET"], equal_to("shared-client-secret"))
            assert_that(secret.string_data["AAI_SECRET_GOOGLE_GMAIL_REFRESH_TOKEN"], equal_to("gmail-refresh-token"))

        with then("aai-cli gets a gmail-work profile on the shared client"):
            config_map = k8s.create_config_map.call_args.args[1]
            toml = config_map.data["aai-cli-config.toml"]
            assert_that(toml, contains_string("[profiles.gmail-work]"))
            assert_that(toml, contains_string('client_id = "shared-client.apps.googleusercontent.com"'))
            assert_that(toml, is_not(contains_string("gmail-refresh-token")))
            assert_that(config_map.data["AGENTS.md"], contains_string("--profile gmail-work"))

        with then("the bundled aai-gmail skill is mounted"):
            paths = [entry["path"] for entry in json.loads(config_map.data["skills.json"])]
            assert_that(paths, has_item("aai-gmail/SKILL.md"))


def test_start_agent_keeps_a_user_supplied_gmail_client():
    with given([*_GIVEN_WITH_GOOGLE_CLIENT, there_is_an_agent(), providers_accept_credentials()]) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I start an agent whose Gmail credential carries its own client"):
            _configure_gmail(
                client,
                context,
                {**_GMAIL_CONTENT, "client_id": "own.apps.googleusercontent.com", "client_secret": "own-secret"},
            )
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("the refresh token stays paired with the client that issued it"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            secret = k8s.create_secret.call_args.args[1]
            assert_that(secret.string_data["AAI_SECRET_GOOGLE_GMAIL_CLIENT_SECRET"], equal_to("own-secret"))
            toml = k8s.create_config_map.call_args.args[1].data["aai-cli-config.toml"]
            assert_that(toml, contains_string('client_id = "own.apps.googleusercontent.com"'))


def test_start_agent_rejects_gmail_without_a_client():
    with given([*_GIVEN_WITHOUT_GOOGLE_CLIENT, there_is_an_agent(), providers_accept_credentials()]) as context:
        client: TestClient = context.client

        with when("neither the credential nor the server has a Google client"):
            _configure_gmail(client, context)
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("the start is rejected with a reconnect hint"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(response.json()["detail"], contains_string("Gmail credential"))


# ---------------------------------------------------------------------------
# Merkys integration
# ---------------------------------------------------------------------------

_MERKYS_CONTENT = {"base_url": "https://merkys.customer.example", "api_key": "cb_merkys-test-key"}
_MERKYS_HTTPX_GET = "api.infrastructure.integration_validators.merkys.httpx.get"


def _merkys_response(status_code: int, payload: dict) -> httpx.Response:
    return httpx.Response(status_code, json=payload, request=httpx.Request("GET", "https://merkys.customer.example"))


def _configure_merkys(client: TestClient, context, content: dict | None = None):
    return client.patch(
        f"{_BASE}/{context.agent.id}",
        json={"secrets": [{"provider": "merkys", "content": content or _MERKYS_CONTENT}]},
        headers=_auth(context),
    )


def test_patch_agent_accepts_merkys_secret():
    """Covers the enum member, the content schema, and the DB check constraint."""
    with given([*_GIVEN, there_is_an_agent(), providers_accept_credentials()]) as context:
        client: TestClient = context.client

        with when("I configure a Merkys credential"):
            response = _configure_merkys(client, context)

        with then("it is stored and listed without exposing the key"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(_providers(response), equal_to(["merkys"]))
            assert_that(response.json()["secrets"][0]["secret_name"], equal_to("Merkys credential"))
            assert_that(response.text, is_not(contains_string("cb_merkys-test-key")))


def test_patch_agent_rejects_merkys_secret_with_an_unsafe_url():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client

        with when("I configure a Merkys credential whose URL is not a plain https origin"):
            response = _configure_merkys(client, context, {**_MERKYS_CONTENT, "base_url": "http://127.0.0.1/x"})

        with then("it is rejected"):
            assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT))


def test_create_agent_with_valid_merkys_key_succeeds():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        payload = {**_VALID_CREATE, "secrets": [{"provider": "merkys", "content": _MERKYS_CONTENT}]}
        healthy = _merkys_response(200, {"status": "success", "items": []})

        with when("I create an agent with a Merkys key that Merkys recognises"):
            with patch(_MERKYS_HTTPX_GET, return_value=healthy) as merkys_get:
                response = client.post(_BASE, json=payload, headers=_auth(context))

        with then("the key is live-validated against the saved URL and the agent is created"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            merkys_get.assert_called_once()
            assert_that(merkys_get.call_args.args[0], contains_string("https://merkys.customer.example/api/"))
            assert_that(_providers(response), equal_to(["merkys"]))


def test_create_agent_rejects_invalid_merkys_key():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        litellm: MagicMock = context.injector.get(LiteLLMClient)
        payload = {**_VALID_CREATE, "secrets": [{"provider": "merkys", "content": _MERKYS_CONTENT}]}

        with when("I create an agent with a Merkys key that Merkys rejects"):
            with patch(_MERKYS_HTTPX_GET, return_value=_merkys_response(401, {"detail": "Invalid API key"})):
                response = client.post(_BASE, json=payload, headers=_auth(context))

        with then("it is rejected before anything is persisted"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(response.json()["detail"], equal_to("Invalid API key"))
            litellm.generate_key.assert_not_called()
            assert_that(client.get(_BASE, headers=_auth(context)).json()["items"], equal_to([]))


def test_start_agent_wires_merkys_into_aai_cli():
    with given([*_GIVEN, there_is_an_agent(), providers_accept_credentials()]) as context:
        from api.domains.skills.skill_seeder import seed_aai_cli_skills

        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)
        seed_aai_cli_skills(context.injector.get(SkillRepository))

        with when("I start an agent with an on-prem Merkys credential"):
            saved = _configure_merkys(client, context)
            assert_that(saved.status_code, equal_to(status.HTTP_200_OK), saved.text)
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("the pod secret carries the key for aai-cli's secret store"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            secret = k8s.create_secret.call_args.args[1]
            assert_that(secret.string_data["AAI_SECRET_MERKYS_API_KEY"], equal_to("cb_merkys-test-key"))

        with then("aai-cli gets a merkys-work profile pointing at the saved URL"):
            config_map = k8s.create_config_map.call_args.args[1]
            toml = config_map.data["aai-cli-config.toml"]
            assert_that(toml, contains_string("[profiles.merkys-work]"))
            assert_that(toml, contains_string('auth_type = "api_key_header"'))
            assert_that(toml, contains_string('base_url = "https://merkys.customer.example"'))
            assert_that(toml, is_not(contains_string("cb_merkys-test-key")))
            assert_that(config_map.data["AGENTS.md"], contains_string("--profile merkys-work"))

        with then("the bundled aai-merkys skill is mounted"):
            paths = [entry["path"] for entry in json.loads(config_map.data["skills.json"])]
            assert_that(paths, has_item("aai-merkys/SKILL.md"))
            assert_that(paths, has_item("aai-merkys/references/command-reference.md"))
            assert_that(paths, has_item("aai-merkys/references/api-endpoints.md"))


# ---------------------------------------------------------------------------
# Google Workspace (gog) integration
# ---------------------------------------------------------------------------

_GWS_CONTENT = {
    "email": "user@example.com",
    "services": ["gmail", "calendar"],
    "scopes": [
        "https://www.googleapis.com/auth/gmail.modify",
        "https://www.googleapis.com/auth/gmail.settings.basic",
        "https://www.googleapis.com/auth/gmail.settings.sharing",
        "https://www.googleapis.com/auth/calendar",
    ],
    "refresh_token": "gws-refresh-token",
    "client_id": "client-id.apps.googleusercontent.com",
    "client_secret": "GOCSPX-secret",
}


def _configure_gws(client: TestClient, context, content: dict | None = None):
    return client.patch(
        f"{_BASE}/{context.agent.id}",
        json={"secrets": [{"provider": "google_workspace", "content": content or _GWS_CONTENT}]},
        headers=_auth(context),
    )


def test_patch_agent_accepts_google_workspace_secret():
    """Covers the enum member, the content schema, and the DB check constraint."""
    with given([*_GIVEN, there_is_an_agent(), providers_accept_credentials()]) as context:
        client: TestClient = context.client

        with when("I configure a Google Workspace credential"):
            response = _configure_gws(client, context)

        with then("it is stored and listed without exposing its contents"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            providers = [s["provider"] for s in response.json()["secrets"]]
            assert_that(providers, has_item("google_workspace"))
            assert_that(response.text, is_not(contains_string("gws-refresh-token")))


def test_patch_agent_rejects_unsupported_google_workspace_service():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client

        with when("I ask for a service gog's v1 allowlist does not cover"):
            response = _configure_gws(client, context, {**_GWS_CONTENT, "services": ["gmail", "youtube"]})

        with then("it is rejected"):
            assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT))


def test_patch_agent_rejects_google_workspace_scopes_missing_selected_service():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client

        with when("the recorded consent scopes do not cover the selected services"):
            response = _configure_gws(
                client,
                context,
                {
                    **_GWS_CONTENT,
                    "scopes": ["https://www.googleapis.com/auth/gmail.modify"],
                },
            )

        with then("it is rejected"):
            assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT))


def test_start_agent_gog_state_is_not_on_the_hermes_pvc():
    """Hermes' PVC is /opt/data (where aai-cli lives); gog's state is deliberately
    ephemeral, since it is rebuilt from the credential on every boot."""
    with given(
        [*_GIVEN_WITH_HERMES_IMAGE, there_is_an_agent(agent_type=AgentType.HERMES), providers_accept_credentials()]
    ) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I start a Hermes agent with a Google Workspace credential"):
            _configure_gws(client, context)
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("GOG_HOME is under the container home, not the PVC"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            secret = k8s.create_secret.call_args.args[1]
            assert_that(secret.string_data["GOG_HOME"], equal_to("/home/hermes/.config/gogcli"))
            config_map = k8s.create_config_map.call_args.args[1]
            assert_that(config_map.data, has_key("gog-setup.sh"))


def test_start_agent_brokered_google_workspace_leaves_no_renewable_credential_in_the_pod():
    """The point of brokering: gog gets a token per invocation, not the grant itself."""
    with given([*_GIVEN, there_is_an_agent(), providers_accept_credentials()]) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I start an agent whose Google Workspace credential is brokered"):
            _configure_gws(client, context)
            from api.domains.integrations.repository import IntegrationRepository

            context.injector.get(IntegrationRepository).set_policy(
                context.agent.id, SecretProvider.GOOGLE_WORKSPACE, True
            )
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("the refresh token and OAuth client secret are absent from the pod Secret"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            secret = k8s.create_secret.call_args.args[1]
            assert_that(secret.string_data, is_not(has_key("GOG_TOKEN_JSON")))
            assert_that(secret.string_data, is_not(has_key("GOG_CLIENT_JSON")))
            assert_that(secret.string_data, is_not(has_key("GOG_KEYRING_PASSWORD")))
            assert_that(str(secret.string_data), is_not(contains_string("gws-refresh-token")))

        with then("the pod instead carries its Gateway Token and the mint endpoint"):
            assert_that(secret.string_data["GOG_HOME"], equal_to("/home/node/.config/gogcli"))
            assert_that(secret.string_data["GOG_ACCOUNT_EMAIL"], equal_to("user@example.com"))
            assert_that(len(secret.string_data["AF_GATEWAY_TOKEN_GOOGLE_WORKSPACE"]), greater_than(0))
            assert_that(secret.string_data["AF_GATEWAY_TOKEN_URL"], contains_string("/token"))

        with then("the shim is mounted instead of the credential-importing setup script"):
            config_map = k8s.create_config_map.call_args.args[1]
            assert_that(config_map.data, has_key("gog-shim.sh"))
            assert_that(config_map.data["gog-shim.sh"], contains_string("exec /usr/local/bin/gog"))
            assert_that(config_map.data["gog-setup.sh"], is_not(contains_string("gog auth tokens import")))
            assert_that(config_map.data["gog-setup.sh"], contains_string(".local/bin/gog"))
            assert_that(config_map.data["AGENTS.md"], contains_string("Google Workspace (gog)"))
            assert_that(config_map.data["AGENTS.md"], contains_string("user@example.com"))


def test_start_agent_without_google_workspace_has_no_gog_artifacts():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("I start an agent with no Google Workspace credential"):
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("no gog script or env is injected"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            config_map = k8s.create_config_map.call_args.args[1]
            assert_that(config_map.data, is_not(has_key("gog-setup.sh")))
            secret = k8s.create_secret.call_args.args[1]
            assert_that(secret.string_data, is_not(has_key("GOG_TOKEN_JSON")))
            assert_that(config_map.data["AGENTS.md"], is_not(contains_string("Google Workspace (gog)")))


def test_start_agent_with_only_google_workspace_omits_aai_cli_policy():
    """gog takes no --profile, so the aai-cli block must not claim to cover it."""
    with given([*_GIVEN, there_is_an_agent(), providers_accept_credentials()]) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)

        with when("Google Workspace is the agent's only integration"):
            saved = _configure_gws(client, context)
            assert_that(saved.status_code, equal_to(status.HTTP_200_OK), saved.text)
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("the aai-cli integrations block and profiles are absent"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            config_map = k8s.create_config_map.call_args.args[1]
            assert_that(config_map.data["AGENTS.md"], is_not(contains_string("Integrations (aai-cli)")))
            assert_that(config_map.data["aai-cli-config.toml"], is_not(contains_string("[profiles.")))


def test_start_agent_mounts_the_google_workspace_skill_without_the_aai_cli_policy():
    with given([*_GIVEN, there_is_an_agent(), providers_accept_credentials()]) as context:
        client: TestClient = context.client
        k8s: MagicMock = context.injector.get(KubernetesClient)
        seed_aai_cli_skills(context.injector.get(SkillRepository))

        with when("Google Workspace is the agent's only integration"):
            saved = _configure_gws(client, context)
            assert_that(saved.status_code, equal_to(status.HTTP_200_OK), saved.text)
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("the bundled skill is mounted and TOOLS.md points at gog"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            config_map = k8s.create_config_map.call_args.args[1]
            paths = [entry["path"] for entry in json.loads(config_map.data["skills.json"])]
            assert_that(paths, has_item("aai-google-workspace/SKILL.md"))
            assert_that(config_map.data["TOOLS.md"], contains_string("use the gog tool"))

        with then("the aai-cli integrations block and profiles stay absent"):
            assert_that(config_map.data["AGENTS.md"], is_not(contains_string("Integrations (aai-cli)")))
            assert_that(config_map.data["aai-cli-config.toml"], is_not(contains_string("[profiles.")))


def test_start_agent_rejects_google_workspace_without_a_client():
    """The credential must name the OAuth client its refresh token was issued under;
    with no server-owned client configured either, starting has to fail loudly.

    The empty client config is explicit: a developer's root .env may define real Google
    client credentials, which would otherwise be backfilled and let this pass.
    """
    with given([*_GIVEN_WITHOUT_GOOGLE_CLIENT, there_is_an_agent(), providers_accept_credentials()]) as context:
        client: TestClient = context.client

        with when("the stored credential has no client id/secret"):
            content = {k: v for k, v in _GWS_CONTENT.items() if k not in ("client_id", "client_secret")}
            _configure_gws(client, context, content)
            response = client.post(f"{_BASE}/{context.agent.id}/start", headers=_auth(context))

        with then("the start is rejected with a reconnect hint"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(response.json()["detail"], contains_string("Google Workspace credential"))


def test_name_suggestion_advances_after_creation_and_does_not_rewind_after_deletion():
    with given(_GIVEN) as context:
        client = context.client
        base = _BASE.format(organization_id=context.organization.id)
        headers = _auth(context)
        with when("I request a suggestion before creating an Agent"):
            suggestion = client.get(f"{base}/name-suggestion", headers=headers)
        with then("the suggestion is an A name"):
            assert_that(suggestion.status_code, equal_to(200))
            first_name = suggestion.json()["first_name"]
            assert_that(
                first_name, is_in(("Alfie", "Andy", "Archie", "Arlo", "Amos", "Abe", "Adrian", "Alex", "Aaron", "Arie"))
            )
        with when("I create and read an Agent using the suggestion"):
            name = f"{first_name} the Assistant"
            created = client.post(base, json={**_VALID_CREATE, "name": name}, headers=headers)
        with then("the submitted name is persisted"):
            assert_that(created.status_code, equal_to(201))
            agent_url = f"{base}/{created.json()['id']}"
            saved = client.get(agent_url, headers=headers)
            assert_that(saved.status_code, equal_to(200))
            assert_that(saved.json()["name"], equal_to(name))
        with when("I request another suggestion"):
            next_name = client.get(f"{base}/name-suggestion", headers=headers)
        with then("the next initial is B"):
            assert_that(next_name.status_code, equal_to(200))
            assert_that(next_name.json()["first_name"][0], equal_to("B"))
        with when("I delete the Agent and request another suggestion"):
            deleted = client.delete(agent_url, headers=headers)
        with then("soft deletion does not rewind the initial"):
            assert_that(deleted.status_code, equal_to(204))
            suggestion = client.get(f"{base}/name-suggestion", headers=headers)
            assert_that(suggestion.status_code, equal_to(200))
            assert_that(suggestion.json()["first_name"][0], equal_to("B"))


def test_name_suggestion_requires_authentication():
    with given(_GIVEN) as context:
        base = _BASE.format(organization_id=context.organization.id)
        with when("I request a suggestion without authentication"):
            response = context.client.get(f"{base}/name-suggestion")
        with then("authentication is required"):
            assert_that(response.status_code, equal_to(401))


def test_name_suggestion_counts_only_the_active_organization():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        first_org_id = context.organization.id
        with when("I join a second Organization without Agents"):
            there_is_an_organization(name="Second Organization")(context)
            response = context.client.get(
                f"/api/v1/organizations/{context.organization.id}/agents/name-suggestion", headers=_auth(context)
            )
        with then("the second Organization starts at A"):
            assert_that(response.status_code, equal_to(200))
            assert_that(response.json()["first_name"][0], equal_to("A"))
        with when("I request another suggestion in the first Organization"):
            response = context.client.get(
                f"/api/v1/organizations/{first_org_id}/agents/name-suggestion", headers=_auth(context)
            )
        with then("its existing Agent advances its initial to B"):
            assert_that(response.status_code, equal_to(200))
            assert_that(response.json()["first_name"][0], equal_to("B"))


def test_name_suggestion_rejects_non_member():
    with given(_GIVEN) as context:
        other = context.injector.get(OrganizationRepository).save(Organization(name="Other Organization"))
        with when("I request a suggestion from an Organization I have not joined"):
            response = context.client.get(
                f"/api/v1/organizations/{other.id}/agents/name-suggestion", headers=_auth(context)
            )
        with then("access is forbidden"):
            assert_that(response.status_code, equal_to(403))


def test_failed_creation_and_repeated_suggestions_do_not_advance_initial():
    with given(_GIVEN) as context:
        base = _BASE.format(organization_id=context.organization.id)
        with when("I submit an invalid Template"):
            response = context.client.post(
                base, json={**_VALID_CREATE, "template_key": "missing"}, headers=_auth(context)
            )
        with then("creation fails and repeated reads still suggest A"):
            assert_that(response.status_code, equal_to(404))
            for _ in range(2):
                response = context.client.get(f"{base}/name-suggestion", headers=_auth(context))
                assert_that(response.status_code, equal_to(200))
                assert_that(response.json()["first_name"][0], equal_to("A"))


def _select_url(context) -> str:
    return f"{_BASE}/{context.agent.id}/configuration/select"


def test_selection_applies_a_template_and_its_skill_pins_together():
    """The case two requests cannot express.

    The recorded template requires the Skill at v1 while the Agent currently holds
    v2. Selecting the template alone is refused because the Agent's skills do not
    satisfy it yet; re-pinning the skill alone is refused because the Agent's
    current template requires v2. Sent together they validate as one.
    """
    with given(
        [
            *_GIVEN,
            there_is_an_agent(),
            there_is_a_skill(name="Calendar"),
            skill_is_assigned_to_agent(),
        ]
    ) as context:
        client: TestClient = context.client
        skill_repository: SkillRepository = context.injector.get(SkillRepository)
        skill_repository.publish_version(context.skill.id, [("SKILL.md", "# Calendar v2")])
        agent_repository: AgentRepository = context.injector.get(AgentRepository)
        agent_repository.re_pin_skill(context.agent.id, context.skill.id, 2)

        there_is_a_template(template_key="recorded-template", name="Recorded")(context)
        there_is_a_template_skill()(context)
        agent = client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()

        with when("I select the template without its skill pin"):
            refused = client.post(
                _select_url(context),
                json={
                    "selection_type": "organization",
                    "template_key": "recorded-template",
                    "template_version": 1,
                    "expected_agent_updated_at": agent["updated_at"],
                },
                headers=_auth(context),
            )

        with then("it is refused against the Agent's current assignments"):
            assert_that(refused.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(refused.json()["detail"], contains_string("must be pinned to version 1"))

        with when("I select the template and its skill pin together"):
            accepted = client.post(
                _select_url(context),
                json={
                    "selection_type": "organization",
                    "template_key": "recorded-template",
                    "template_version": 1,
                    "expected_agent_updated_at": agent["updated_at"],
                    "skill_versions": [{"skill_id": str(context.skill.id), "version": 1}],
                },
                headers=_auth(context),
            )

        with then("both land"):
            assert_that(accepted.status_code, equal_to(status.HTTP_200_OK))
            body = accepted.json()
            assert_that(body["template_key"], equal_to("recorded-template"))
            assert_that(body["skills"][0]["version"], equal_to(1))


def test_selection_takes_the_named_scope_when_a_fork_shadows_the_platform_lineage():
    """An Organization fork shares its platform lineage's key and restarts at v1,
    so key and version alone name two different templates."""
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client
        delegate = context.injector.get(PostgresRepositoryDelegate)
        platform = PlatformTemplate(
            template_key="shadowed-lineage",
            template_name="Shadowed",
            version=1,
            soul_md="platform soul",
            identity_md="platform identity",
            user_md="platform user",
            tools_md="platform tools",
            agents_md="platform agents",
            boot_md="platform boot",
            bootstrap_md="platform bootstrap",
            heartbeat_md="platform heartbeat",
        )
        delegate.save(platform)
        there_is_a_template(template_key="shadowed-lineage", name="Fork", version=1)(context)
        agent = client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()

        with when("I select the platform template at the shadowed key and version"):
            response = client.post(
                _select_url(context),
                json={
                    "selection_type": "platform",
                    "template_key": "shadowed-lineage",
                    "template_version": 1,
                    "expected_agent_updated_at": agent["updated_at"],
                },
                headers=_auth(context),
            )

        with then("the platform lineage is pinned, not the fork that shadows it"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            repository: AgentRepository = context.injector.get(AgentRepository)
            pinned = repository.get_by_id(context.agent.id)
            assert pinned is not None
            assert_that(pinned.platform_template_id, equal_to(platform.id))
            assert_that(pinned.agent_template_id, none())


def test_a_rejected_selection_writes_nothing():
    # Hermes, because approval and verbose mode are Hermes-only: on OpenClaw the
    # settings would be refused on their own and the model would never be reached.
    with given(
        [
            *_GIVEN,
            there_is_an_agent(agent_type=AgentType.HERMES),
            there_is_a_skill(name="Calendar"),
            skill_is_assigned_to_agent(),
        ]
    ) as context:
        client: TestClient = context.client
        org_repo: OrganizationRepository = context.injector.get(OrganizationRepository)
        org = org_repo.get(context.organization.id)
        assert org is not None
        org.allowed_models = ["openrouter/openai/gpt-4o"]
        org_repo.save(org)
        there_is_a_template(template_key="recorded-template", name="Recorded")(context)
        agent = client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()
        original_pin = agent["template_key"]

        with when("the selection carries a model the Organization does not allow"):
            response = client.post(
                _select_url(context),
                json={
                    "selection_type": "organization",
                    "template_key": "recorded-template",
                    "template_version": 1,
                    "expected_agent_updated_at": agent["updated_at"],
                    "model": "litellm/openrouter/anthropic/claude-opus-5",
                    "verbose_mode": True,
                },
                headers=_auth(context),
            )

        with then("it is refused for the model, not for something incidental"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(response.json()["detail"], contains_string("not in the allowed model list"))

        with then("the template pin and every setting are untouched"):
            after = client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()
            assert_that(after["template_key"], equal_to(original_pin))
            assert_that(after["verbose_mode"], equal_to(False))
            assert_that(after["model"], equal_to(agent["model"]))


def test_a_rejected_skill_pin_leaves_the_template_pin_alone():
    with given([*_GIVEN, there_is_an_agent(), there_is_a_skill(name="Calendar")]) as context:
        client: TestClient = context.client
        there_is_a_template(template_key="recorded-template", name="Recorded")(context)
        agent = client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()
        original_pin = agent["template_key"]

        with when("the selection pins a Skill version that was never published"):
            response = client.post(
                _select_url(context),
                json={
                    "selection_type": "organization",
                    "template_key": "recorded-template",
                    "template_version": 1,
                    "expected_agent_updated_at": agent["updated_at"],
                    "skill_ids": [str(context.skill.id)],
                    "skill_versions": [{"skill_id": str(context.skill.id), "version": 99}],
                },
                headers=_auth(context),
            )

        with then("it is refused and nothing moved"):
            assert_that(response.status_code, is_in([status.HTTP_400_BAD_REQUEST, status.HTTP_404_NOT_FOUND]))
            after = client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()
            assert_that(after["template_key"], equal_to(original_pin))
            assert_that(after["skills"], has_length(0))


def test_selection_applies_recorded_runtime_settings_in_the_same_request():
    with given([*_GIVEN, there_is_an_agent(agent_type=AgentType.HERMES), providers_accept_credentials()]) as context:
        client: TestClient = context.client
        there_is_a_template(template_key="recorded-template", name="Recorded")(context)
        agent = client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()

        with when("I select a template and the settings recorded alongside it"):
            response = client.post(
                _select_url(context),
                json={
                    "selection_type": "organization",
                    "template_key": "recorded-template",
                    "template_version": 1,
                    "expected_agent_updated_at": agent["updated_at"],
                    "approval_mode": "manual",
                    "verbose_mode": True,
                    "max_turns": 150,
                },
                headers=_auth(context),
            )

        with then("the pin and the settings move together"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            body = response.json()
            assert_that(body["template_key"], equal_to("recorded-template"))
            assert_that(body["approval_mode"], equal_to("manual"))
            assert_that(body["verbose_mode"], equal_to(True))
            assert_that(body["max_turns"], equal_to(150))


def test_selection_accepts_one_member_of_a_required_skill_group():
    """A group means "at least one of", so the unchosen alternative is neither
    assigned, version-pinned, nor credentialed — and must not be demanded."""
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client
        there_is_a_template(template_key="group-template", name="Grouped")(context)
        there_is_a_template_skill_group(("GitHub", "Bitbucket"))(context)
        group = _group_skill_ids(context)
        agent = client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()

        with when("I select the template assigning only one member of the group"):
            response = client.post(
                _select_url(context),
                json={
                    "selection_type": "organization",
                    "template_key": "group-template",
                    "template_version": 1,
                    "expected_agent_updated_at": agent["updated_at"],
                    "skill_ids": [group["GitHub"]],
                    "skill_versions": [{"skill_id": group["GitHub"], "version": 1}],
                },
                headers=_auth(context),
            )

        with then("the selection is accepted and the alternative stays unassigned"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assigned = {skill["name"] for skill in response.json()["skills"]}
            assert_that(assigned, equal_to({"GitHub"}))


def test_selection_still_requires_at_least_one_group_member():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client
        there_is_a_template(template_key="group-template", name="Grouped")(context)
        there_is_a_template_skill_group(("GitHub", "Bitbucket"))(context)
        agent = client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()

        with when("I select the template without any member of the group"):
            response = client.post(
                _select_url(context),
                json={
                    "selection_type": "organization",
                    "template_key": "group-template",
                    "template_version": 1,
                    "expected_agent_updated_at": agent["updated_at"],
                },
                headers=_auth(context),
            )

        with then("it is refused"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(response.json()["detail"], contains_string("At least one"))


def test_selection_refuses_a_skill_whose_provider_is_not_configured():
    """The provider invariant covers optional Skills too: a replay can reintroduce
    one whose credential was removed after it was captured."""
    with given(
        [
            *_GIVEN,
            there_is_an_agent(),
            there_is_a_skill(name="Repo Reader", required_providers=[SecretProvider.GITHUB]),
        ]
    ) as context:
        client: TestClient = context.client
        there_is_a_template(template_key="recorded-template", name="Recorded")(context)
        agent = client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()

        with when("the selection assigns a Skill whose provider has no credential"):
            response = client.post(
                _select_url(context),
                json={
                    "selection_type": "organization",
                    "template_key": "recorded-template",
                    "template_version": 1,
                    "expected_agent_updated_at": agent["updated_at"],
                    "skill_ids": [str(context.skill.id)],
                    "skill_versions": [{"skill_id": str(context.skill.id), "version": 1}],
                },
                headers=_auth(context),
            )

        with then("it is refused and nothing is assigned"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(response.json()["detail"], contains_string("github"))
            after = client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()
            assert_that(after["skills"], has_length(0))


def test_a_skill_only_selection_advances_the_agent_revision():
    """Otherwise a stale expected_agent_updated_at stays acceptable, and the
    optimistic-concurrency check that runs under the row lock never fires."""
    with given(
        [
            *_GIVEN,
            there_is_an_agent(),
            there_is_a_skill(name="Calendar"),
        ]
    ) as context:
        client: TestClient = context.client
        skill_repository: SkillRepository = context.injector.get(SkillRepository)
        skill_repository.publish_version(context.skill.id, [("SKILL.md", "# Calendar v2")])
        agent = client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()
        pinned = context.injector.get(TemplateRepository).get_pinned_template(context.agent)
        assert pinned is not None
        stale_timestamp = agent["updated_at"]

        selection = {
            "selection_type": "organization",
            "template_key": pinned.template_key,
            "template_version": pinned.version,
            "expected_agent_updated_at": stale_timestamp,
            "skill_ids": [str(context.skill.id)],
            "skill_versions": [{"skill_id": str(context.skill.id), "version": 1}],
        }

        with when("I re-select the pin the Agent already holds while assigning a Skill"):
            first = client.post(_select_url(context), json=selection, headers=_auth(context))

        with then("it succeeds and the Agent's revision moves"):
            assert_that(first.status_code, equal_to(status.HTTP_200_OK))
            assert_that(first.json()["updated_at"], is_not(equal_to(stale_timestamp)))

        with when("a second request arrives carrying the timestamp from before"):
            second = client.post(
                _select_url(context),
                json={**selection, "skill_versions": [{"skill_id": str(context.skill.id), "version": 2}]},
                headers=_auth(context),
            )

        with then("it is refused as stale rather than silently overwriting"):
            assert_that(second.status_code, equal_to(status.HTTP_409_CONFLICT))


def test_selection_rejects_null_runtime_settings():
    with given([*_GIVEN, there_is_an_agent(agent_type=AgentType.HERMES)]) as context:
        client: TestClient = context.client
        there_is_a_template(template_key="recorded-template", name="Recorded")(context)
        agent = client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()

        for field in ("approval_mode", "verbose_mode"):
            with when(f"the selection sends an explicit null {field}"):
                response = client.post(
                    _select_url(context),
                    json={
                        "selection_type": "organization",
                        "template_key": "recorded-template",
                        "template_version": 1,
                        "expected_agent_updated_at": agent["updated_at"],
                        field: None,
                    },
                    headers=_auth(context),
                )

            with then("it is a validation error, not a database error"):
                assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT))


def test_selection_accepts_a_group_alternative_at_a_different_version():
    """`update_agent` accepts GitHub v1 alongside Bitbucket v2 when the group asks
    for v1 of either: one member satisfies it and the other is the caller's
    business. Replaying that same configuration must not be refused."""
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client
        there_is_a_template(template_key="group-template", name="Grouped")(context)
        there_is_a_template_skill_group(("GitHub", "Bitbucket"))(context)
        group = _group_skill_ids(context)
        skill_repository: SkillRepository = context.injector.get(SkillRepository)
        bitbucket_id = UUID(group["Bitbucket"])
        skill_repository.publish_version(bitbucket_id, [("SKILL.md", "# Bitbucket v2")])
        agent = client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()

        selection = {
            "selection_type": "organization",
            "template_key": "group-template",
            "template_version": 1,
            "expected_agent_updated_at": agent["updated_at"],
            "skill_ids": [group["GitHub"], group["Bitbucket"]],
            "skill_versions": [
                {"skill_id": group["GitHub"], "version": 1},
                {"skill_id": group["Bitbucket"], "version": 2},
            ],
        }

        with when("I select with one member at the required version and the other beyond it"):
            response = client.post(_select_url(context), json=selection, headers=_auth(context))

        with then("the satisfied group is enough"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            versions = {skill["name"]: skill["version"] for skill in response.json()["skills"]}
            assert_that(versions, equal_to({"GitHub": 1, "Bitbucket": 2}))


def test_selection_refuses_a_group_where_no_member_meets_the_required_version():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        client: TestClient = context.client
        there_is_a_template(template_key="group-template", name="Grouped")(context)
        there_is_a_template_skill_group(("GitHub", "Bitbucket"))(context)
        group = _group_skill_ids(context)
        skill_repository: SkillRepository = context.injector.get(SkillRepository)
        skill_repository.publish_version(UUID(group["Bitbucket"]), [("SKILL.md", "# Bitbucket v2")])
        agent = client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()

        with when("I select assigning only a member that is not at the required version"):
            response = client.post(
                _select_url(context),
                json={
                    "selection_type": "organization",
                    "template_key": "group-template",
                    "template_version": 1,
                    "expected_agent_updated_at": agent["updated_at"],
                    "skill_ids": [group["Bitbucket"]],
                    "skill_versions": [{"skill_id": group["Bitbucket"], "version": 2}],
                },
                headers=_auth(context),
            )

        with then("it is refused, naming the group"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(response.json()["detail"], contains_string("One of these template Skills"))


def test_a_template_switch_is_not_blocked_by_a_credential_added_to_a_newer_skill_version():
    """`Skill.required_providers` tracks the newest version, not the pinned one.

    Both templates require Calendar v1 and the Agent stays on v1; a credential added
    by Calendar v2 is about a version the Agent does not use.
    """
    with given(
        [
            *_GIVEN,
            there_is_an_agent(),
            there_is_a_skill(name="Calendar"),
            skill_is_assigned_to_agent(),
        ]
    ) as context:
        client: TestClient = context.client
        there_is_a_template(template_key="next-template", name="Next")(context)
        there_is_a_template_skill()(context)

        # Publishing v2 rewrites the lineage's denormalized requirement.
        skill_repository: SkillRepository = context.injector.get(SkillRepository)
        skill_repository.publish_version(context.skill.id, [("SKILL.md", "# Calendar v2")])
        with Session(context.postgres_delegate.engine) as session:
            skill = session.get(Skill, context.skill.id)
            assert skill is not None
            skill.required_providers = [SecretProvider.GITHUB]
            session.add(skill)
            session.commit()

        agent = client.get(f"{_BASE}/{context.agent.id}", headers=_auth(context)).json()

        with when("I switch templates without touching the Skill"):
            response = client.post(
                _select_url(context),
                json={
                    "selection_type": "organization",
                    "template_key": "next-template",
                    "template_version": 1,
                    "expected_agent_updated_at": agent["updated_at"],
                },
                headers=_auth(context),
            )

        with then("the switch is allowed"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))


@pytest.mark.parametrize("direction", list(MessageDirection))
def test_agent_list_metadata_uses_latest_message_occurrence_across_connections(direction):
    latest = datetime(2026, 10, 6, 11, 28, tzinfo=UTC)
    with given(_GIVEN) as context:
        response = context.client.post(
            _BASE, json=_VALID_CREATE, headers={"Authorization": f"Bearer {context.access_token}"}
        )
        assert_that(response.status_code, equal_to(201))
        assert_that(
            response.json(),
            has_entries(
                creator=has_entries(
                    id=str(context.user.id), full_name=context.user.full_name, email=context.user.email
                ),
                last_message_at=None,
            ),
        )
        agent_id = UUID(response.json()["id"])
        context.agent = context.injector.get(AgentRepository).get_by_id(agent_id)
        there_is_a_recorded_message(latest, direction, "web")(context)
        # A later-ingested older message must not move the timestamp backwards.
        there_is_a_recorded_message(latest - timedelta(days=1))(context)
        for path in (_BASE, f"{_BASE}/{agent_id}"):
            with when("the Agent metadata is read"):
                result = context.client.get(path, headers={"Authorization": f"Bearer {context.access_token}"})
                body = result.json()["items"][0] if path == _BASE else result.json()
            with then("creator provenance and the latest inbound or outbound occurrence are returned"):
                assert_that(result.status_code, equal_to(200))
                assert_that(
                    body,
                    has_entries(
                        creator=has_entries(
                            id=str(context.user.id), full_name=context.user.full_name, email=context.user.email
                        ),
                        last_message_at=latest.isoformat().replace("+00:00", "Z"),
                    ),
                )


def test_agent_list_last_activity_counts_background_model_calls_but_not_memory_or_failures():
    message_at = datetime(2026, 10, 1, 9, 0, tzinfo=UTC)
    call_at = datetime(2026, 10, 8, 9, 0, tzinfo=UTC)
    with given([*_GIVEN, there_is_an_agent(), cost_records_are_clean()]) as context:
        there_is_a_recorded_message(message_at)(context)
        there_are_cost_records(occurred_at=call_at)(context)
        # Neither a memory call nor a failed one is the Agent working.
        there_are_cost_records(occurred_at=call_at + timedelta(days=1), is_memory=True)(context)
        there_are_cost_records(occurred_at=call_at + timedelta(days=2), status="failure")(context)
        for path in (_BASE, f"{_BASE}/{context.agent.id}"):
            with when("the Agent metadata is read"):
                result = context.client.get(path, headers={"Authorization": f"Bearer {context.access_token}"})
                body = result.json()["items"][0] if path == _BASE else result.json()
            with then("the message time is unchanged and the latest successful call is the activity time"):
                assert_that(result.status_code, equal_to(200))
                assert_that(
                    body,
                    has_entries(
                        last_message_at=message_at.isoformat().replace("+00:00", "Z"),
                        last_activity_at=call_at.isoformat().replace("+00:00", "Z"),
                    ),
                )


def test_agent_list_last_activity_is_the_later_of_message_and_model_call():
    message_at = datetime(2026, 10, 8, 9, 0, tzinfo=UTC)
    with given([*_GIVEN, there_is_an_agent(), cost_records_are_clean()]) as context:
        there_is_a_recorded_message(message_at)(context)
        there_are_cost_records(occurred_at=message_at - timedelta(days=3))(context)
        response = context.client.get(_BASE, headers={"Authorization": f"Bearer {context.access_token}"})
        assert_that(
            response.json()["items"][0],
            has_entries(last_activity_at=message_at.isoformat().replace("+00:00", "Z")),
        )


def test_legacy_agent_list_metadata_does_not_guess_creator_or_message_time():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        response = context.client.get(_BASE, headers={"Authorization": f"Bearer {context.access_token}"})
        assert_that(response.status_code, equal_to(200))
        assert_that(
            response.json()["items"][0],
            has_entries(creator=None, last_message_at=None, last_activity_at=None),
        )


@pytest.mark.parametrize("agent_count", [1, 20])
def test_agent_list_batches_shared_credential_labels(agent_count):
    from api.domains.shared_credentials.repository import SharedCredentialRepository
    from api.tests.steps.agent import shared_credential_is_attached_to_agent, there_is_a_shared_credential

    with given([*_GIVEN, there_is_a_shared_credential()]) as context:
        for index in range(agent_count):
            there_is_an_agent(name=f"Teammate {index}")(context)
            shared_credential_is_attached_to_agent()(context)
        repository = context.injector.get(SharedCredentialRepository)
        with patch.object(repository, "get_names_by_ids_and_org", wraps=repository.get_names_by_ids_and_org) as lookup:
            response = context.client.get(
                _BASE,
                params={"page": 1, "page_size": 50},
                headers={"Authorization": f"Bearer {context.access_token}"},
            )
        assert_that(response.status_code, equal_to(200))
        assert_that(response.json()["items"], has_length(agent_count))
        for agent in response.json()["items"]:
            assert_that(
                agent["secrets"],
                equal_to(
                    [
                        {
                            "provider": context.shared_credential.provider,
                            "secret_name": context.shared_credential.name,
                            "shared_credential_id": str(context.shared_credential.id),
                            "shared_credential_name": context.shared_credential.name,
                            "isolation": {
                                "desired": True,
                                "supported_modes": ["direct", "isolated"],
                                "direct_description": "This Agent receives the Jira credential and connects to Jira directly.",
                                "isolated_description": "The Jira credential stays outside this Agent; Agent Barn authenticates requests.",
                                "switch_available": True,
                                "applied": None,
                                "generation": None,
                                "pending": True,
                                "last_verified": None,
                                "reconnect_required": False,
                            },
                            "source": "shared_credential",
                        }
                    ]
                ),
            )
        assert_that(lookup.call_count, equal_to(1))
        assert_that(lookup.call_args.args, equal_to(([context.shared_credential.id], context.organization.id)))


@pytest.mark.parametrize("pin_type", ["organization", "platform", "override"])
def test_agent_list_projects_pin_metadata_without_loading_template_documents(pin_type):
    from api.tests.helpers.sql_queries import capture_sql_statements
    from api.tests.steps.template import agent_uses_template_pin

    with given([*_GIVEN, there_is_an_agent(), agent_uses_template_pin(pin_type)]) as context:
        with capture_sql_statements(context.postgres_delegate.engine) as statements:
            response = context.client.get(_BASE, headers=_auth(context))
        assert_that(response.status_code, equal_to(200))
        body = response.json()["items"][0]
        key, version, kind, override_version = context.expected_template_pin
        assert_that(
            body,
            has_entries(
                template_key=key, template_version=version, template_pin_type=kind, override_version=override_version
            ),
        )
        for column in (
            "soul_md",
            "identity_md",
            "user_md",
            "tools_md",
            "agents_md",
            "boot_md",
            "bootstrap_md",
            "heartbeat_md",
        ):
            assert_that("\n".join(statements), is_not(contains_string(f".{column}")))


def test_agent_list_credential_projections_do_not_load_encrypted_contents():
    from api.tests.helpers.sql_queries import capture_sql_statements
    from api.tests.steps.agent import shared_credential_is_attached_to_agent, there_is_a_shared_credential

    with given(
        [*_GIVEN, there_is_an_agent(), there_is_a_shared_credential(), shared_credential_is_attached_to_agent()]
    ) as context:
        context.postgres_delegate.save(
            AgentSecret(
                agent_id=context.agent.id,
                provider=SecretProvider.FIRECRAWL,
                secret_name="Manual Firecrawl",
                content="encrypted-fixture",
            )
        )
        with capture_sql_statements(context.postgres_delegate.engine) as statements:
            response = context.client.get(_BASE, headers=_auth(context))
        assert_that(response.status_code, equal_to(200))
        assert_that(
            response.json()["items"][0]["secrets"],
            has_item(
                has_entries(
                    provider="firecrawl",
                    secret_name="Manual Firecrawl",
                    shared_credential_id=None,
                    shared_credential_name=None,
                )
            ),
        )
        assert_that("\n".join(statements), is_not(contains_string("agent_secret.content")))
        assert_that("\n".join(statements), is_not(contains_string("shared_credential.content")))


def test_create_response_uses_committed_new_binding_isolation_policy():
    with (
        given([*_GIVEN, providers_accept_credentials()]) as context,
        patch(
            "api.infrastructure.integration_validators.pipedrive.httpx.get",
            return_value=httpx.Response(200, json={"data": {"email": "fixture@example.com"}}),
        ),
    ):
        response = context.client.post(
            _BASE,
            headers=_auth(context),
            json={
                **_VALID_CREATE,
                "secrets": [{"provider": "pipedrive", "content": {"api_token": "fixture", "domain": "acme"}}],
            },
        )
        assert_that(response.status_code, equal_to(status.HTTP_201_CREATED), response.text)
        created = response.json()
        assert_that(created["secrets"][0]["isolation"]["desired"], equal_to(False))
        fetched = context.client.get(f"{_BASE}/{created['id']}", headers=_auth(context))
        assert_that(fetched.status_code, equal_to(200), fetched.text)
        assert_that(created["secrets"], equal_to(fetched.json()["secrets"]))
