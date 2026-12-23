import asyncio
import io
import json
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi import status
from hamcrest import (
    all_of,
    assert_that,
    close_to,
    contains_inanyorder,
    contains_string,
    equal_to,
    greater_than_or_equal_to,
    has_entries,
    has_item,
    has_key,
    has_length,
    is_,
    is_in,
    matches_regexp,
    none,
    not_,
    not_none,
    starts_with,
)
from sqlalchemy import MetaData, Table, literal_column
from sqlmodel import Session, col, select
from starlette.testclient import TestClient

from api.domains.agents.models import AgentStatus, AgentType
from api.domains.communications.delivery_repository import CommunicationDeliveryRepository
from api.domains.communications.email_address_repository import AgentEmailAddressRepository
from api.domains.communications.error_details import normalize_communication_error
from api.domains.communications.maintenance import CommunicationsMaintenance
from api.domains.communications.models import (
    AgentEmailAddress,
    CommunicationConnection,
    CommunicationDelivery,
    CommunicationDeliveryStatus,
    CommunicationJournalEntry,
    CommunicationJournalStage,
    CommunicationSender,
    ConnectionObservedStatus,
    ConversationLocation,
    NormalizedCommunicationEnvelope,
    RuntimeReplyCreate,
)
from api.domains.communications.operations import CommunicationOperationalRepository
from api.domains.communications.repository import CommunicationConnectionRepository
from api.domains.events.catalog import COMMUNICATION_CONNECTION_CREATED
from api.domains.events.models import OutboxMessage
from api.domains.rbac.catalog import AGENT_VIEWER_ROLE_ID, PERMISSION_ID_BY_KEY, PermissionKey
from api.domains.rbac.models import AgentAccessRole, AgentAccessRolePermission
from api.domains.users.organization_users.models import OrganizationRole
from api.domains.users.organization_users.repository import OrganizationUserRepository
from api.domains.web_chat.service import WebChatService
from api.infrastructure.crypto import decrypt_token, encrypt_token
from api.infrastructure.kubernetes.client import KubernetesClient
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.infrastructure.slack.errors import SlackFetchError
from api.tests.core.givenpy import given, then, when
from api.tests.core.modules import (
    create_test_client,
    prepare_api_server,
    prepare_injector,
    set_env_variable,
)
from api.tests.steps.agent import (
    TEST_ENCRYPTION_KEY,
    TEST_SLACK_APP_TOKEN,
    TEST_SLACK_BOT_TOKEN,
    TEST_TELEGRAM_BOT_TOKEN,
    MockK8sModule,
    MockLiteLLMModule,
    there_is_agent_access,
    there_is_an_agent,
    there_is_an_agent_in_another_org,
    use_org_for_auth,
)
from api.tests.steps.communication import there_is_a_connection, there_is_an_outbound_delivery
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.organization import there_is_an_organization_with_user_and_access_token

_GIVEN = [
    set_env_variable(
        {
            "AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY,
            "LITELLM_BASE_URL": "http://litellm:4000",
            "LITELLM_SECRET_NAME": "litellm",
            "AGENT_DEFAULT_MODEL": "litellm/openrouter/gpt-5-mini",
            "AGENT_LITELLM_BASE_URL": "http://litellm:4000",
            "SKIP_SLACK_TOKEN_VALIDATION": "true",
            "SKIP_TELEGRAM_TOKEN_VALIDATION": "true",
            "SKIP_DISCORD_TOKEN_VALIDATION": "true",
            "SKIP_TEAMS_TOKEN_VALIDATION": "true",
        }
    ),
    prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
    prepare_api_server(),
    create_test_client(),
    database_repo_is_ready(),
    database_is_clean(),
    there_is_an_organization_with_user_and_access_token(),
    use_org_for_auth(),
    there_is_an_agent(),
]

_GIVEN_WITH_HERMES_AGENT = [*_GIVEN[:-1], there_is_an_agent(agent_type=AgentType.HERMES)]

_GIVEN_WITH_AGENT_EMAIL = [
    set_env_variable(
        {
            "AGENT_EMAIL_DOMAIN": "agents.agentbarn.test",
            "EMAIL_INBOUND_SECRET": "inbound-secret",
        }
    ),
    *_GIVEN,
]


def _auth(context) -> dict[str, str]:
    return {"Authorization": f"Bearer {context.access_token}"}


def _base_for_agent(context, agent_id: UUID) -> str:
    return f"/api/v1/organizations/{context.organization.id}/agents/{agent_id}/connections"


def _base(context) -> str:
    return _base_for_agent(context, context.agent.id)


def _slack_payload() -> dict:
    return {
        "platform_key": "slack",
        "display_name": "Slack",
        "credentials": {
            "bot_token": TEST_SLACK_BOT_TOKEN,
            "app_token": TEST_SLACK_APP_TOKEN,
        },
    }


def _telegram_payload() -> dict:
    return {
        "platform_key": "telegram",
        "display_name": "Telegram",
        "credentials": {"bot_token": TEST_TELEGRAM_BOT_TOKEN},
    }


def _local_part_row_exists(context, local_part: str) -> bool:
    delegate = context.injector.get(PostgresRepositoryDelegate)
    with Session(delegate.engine) as session:
        row = session.exec(
            select(AgentEmailAddress).where(col(AgentEmailAddress.local_part) == local_part)
        ).one_or_none()
        return row is not None and row.released_at is not None


def _email_payload(name: str = "Email") -> dict:
    return {
        "platform_key": "email",
        "display_name": name,
        "settings": {"sender_policy": "allowlist", "allowed_senders": ["@acme.test"]},
        "credentials": {},
    }


def _discord_payload(name: str = "Community Discord", bot_token: str = "token-one") -> dict:
    return {
        "platform_key": "discord",
        "display_name": name,
        "settings": {"allowed_channel_ids": ["channel-one"]},
        "credentials": {"bot_token": bot_token},
    }


def test_platform_catalog_lists_the_shipped_plugins() -> None:
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I list the shipped Communication Platforms"):
            response = client.get(
                f"/api/v1/organizations/{context.organization.id}/communication-platforms",
                headers=_auth(context),
            )

        with then("the stable plugin catalogue is returned"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            catalogue = response.json()
            assert_that(
                [item["key"] for item in catalogue],
                contains_inanyorder("discord", "email", "slack", "teams", "telegram", "web", "whatsapp"),
            )
            for platform in ("discord", "telegram", "slack", "teams", "whatsapp"):
                native = next(item for item in catalogue if item["key"] == platform)
                assert_that(native["transport"], equal_to("native"))
                assert_that("supervised_ingress" in native["capabilities"], equal_to(False))
                assert_that("processing_feedback" in native["capabilities"], equal_to(False))
                assert_that("agent_initiated_delivery" in native["capabilities"], equal_to(False))
                assert_that("interactive_components" in native["capabilities"], equal_to(False))
            slack = next(item for item in catalogue if item["key"] == "slack")
            assert_that(slack["schema_version"], equal_to(3))
            assert_that(slack["settings_schema"]["properties"], not_(has_key("verbose_mode")))
            discord = next(item for item in catalogue if item["key"] == "discord")
            assert_that(discord["schema_version"], equal_to(2))
            assert_that(discord["settings_schema"]["properties"], has_key("require_mention"))
            hints = {item["key"]: item["setup_hint"] for item in catalogue}
            assert_that(
                hints["slack"],
                all_of(
                    contains_string("## Create a Slack app"),
                    contains_string("[Slack app management](https://api.slack.com/apps)"),
                    contains_string("**From Manifest**"),
                    contains_string("xoxb-"),
                    contains_string("xapp-"),
                    contains_string("connections:write"),
                ),
            )
            assert_that(
                hints["discord"],
                all_of(
                    contains_string("Message Content Intent"),
                    contains_string("View Channels"),
                    contains_string("Read Message History"),
                    contains_string("Developer Mode"),
                    contains_string("Install bot to server"),
                ),
            )
            assert_that(
                hints["telegram"],
                all_of(
                    contains_string("@BotFather"),
                    contains_string("/newbot"),
                    contains_string("getUpdates"),
                    contains_string("native runtime"),
                    contains_string("group administrator"),
                    contains_string("/setprivacy"),
                    contains_string("remove and re-add"),
                    contains_string("only when mentioned or replied to"),
                    contains_string("Listen-in groups"),
                    contains_string("webhook"),
                ),
            )


def test_slack_workspace_preview_loads_directory_without_creating_a_connection() -> None:
    with given(_GIVEN) as context:
        # The Connection editor creates this transient target while an operator
        # is choosing a person. Directory discovery needs only Slack credentials,
        # not a complete scheduled-delivery destination.
        preview = {
            "platform_key": "slack",
            "settings": {"default_delivery_target": {"kind": "user", "recipient": ""}},
            "credentials": _slack_payload()["credentials"],
        }
        with patch(
            "api.infrastructure.slack.client.SlackClient.list_channels",
            return_value=[{"id": "C1", "name": "ops", "is_private": False}],
        ):
            channels = context.client.post(
                f"/api/v1/organizations/{context.organization.id}/agents/{context.agent.id}/connection-directory-preview",
                json={**preview, "kind": "channels"},
                headers=_auth(context),
            )
        with patch(
            "api.infrastructure.slack.client.SlackClient.list_users",
            return_value=[{"id": "U1", "name": "aria", "real_name": "Aria", "display_name": ""}],
        ):
            users = context.client.post(
                f"/api/v1/organizations/{context.organization.id}/agents/{context.agent.id}/connection-directory-preview",
                json={**preview, "kind": "users"},
                headers=_auth(context),
            )

        assert_that(channels.status_code, equal_to(status.HTTP_200_OK))
        assert_that(channels.json()["entries"], equal_to([{"id": "C1", "label": "#ops", "detail": None}]))
        assert_that(users.status_code, equal_to(status.HTTP_200_OK))
        assert_that(users.json()["entries"], equal_to([{"id": "U1", "label": "Aria", "detail": "@aria"}]))
        assert_that(context.client.get(_base(context), headers=_auth(context)).json(), equal_to([]))


def test_discord_bot_preview_loads_guilds_without_creating_a_connection() -> None:
    with given(_GIVEN) as context:
        preview = {
            "platform_key": "discord",
            "kind": "guilds",
            "credentials": _discord_payload()["credentials"],
        }
        with patch(
            "api.infrastructure.discord.client.DiscordClient.list_guilds",
            return_value=[{"id": "guild-1", "name": "Community"}],
        ):
            response = context.client.post(
                f"/api/v1/organizations/{context.organization.id}/agents/{context.agent.id}/connection-directory-preview",
                json=preview,
                headers=_auth(context),
            )

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        assert_that(response.json()["entries"], equal_to([{"id": "guild-1", "label": "Community", "detail": None}]))
        assert_that(context.client.get(_base(context), headers=_auth(context)).json(), equal_to([]))


def test_slack_workspace_preview_reports_a_provider_failure_instead_of_a_server_error() -> None:
    with given(_GIVEN) as context:
        preview = {"platform_key": "slack", "kind": "channels", "credentials": _slack_payload()["credentials"]}
        with patch(
            "api.infrastructure.slack.client.SlackClient.list_channels",
            side_effect=SlackFetchError("conversations.list error: missing_scope"),
        ):
            response = context.client.post(
                f"/api/v1/organizations/{context.organization.id}/agents/{context.agent.id}/connection-directory-preview",
                json=preview,
                headers=_auth(context),
            )

        # A bad token or a missing scope is the operator's input, not a bug, and 401/403
        # would make the web client treat it as its own session expiring.
        assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
        detail = response.json()["detail"]
        assert_that(detail, contains_string("missing_scope"))
        # The normalized summary already carries the code; it must not be appended twice.
        assert_that(detail.count("missing_scope"), equal_to(1))


def test_connection_directory_reports_a_provider_outage_as_bad_gateway() -> None:
    with given(_GIVEN) as context:
        created = context.client.post(_base(context), json=_slack_payload(), headers=_auth(context))
        connection_id = created.json()["id"]
        with patch(
            "api.infrastructure.slack.client.SlackClient.list_channels",
            side_effect=SlackFetchError("conversations.list request failed: connection refused"),
        ):
            response = context.client.get(
                f"{_base(context)}/{connection_id}/directory/channels", headers=_auth(context)
            )

        assert_that(response.status_code, equal_to(status.HTTP_502_BAD_GATEWAY))
        # Provider text must never be echoed back to the client.
        assert_that(response.json()["detail"], not_(contains_string("connection refused")))


def test_slack_bots_can_be_browsed_before_and_after_saving_a_connection() -> None:
    with given(_GIVEN) as context:
        created = context.client.post(_base(context), json=_slack_payload(), headers=_auth(context))
        with patch(
            "api.infrastructure.slack.client.SlackClient.list_bots",
            return_value=[{"id": "U0BOT1", "name": "scanner", "real_name": "Security Scanner", "display_name": ""}],
        ):
            saved = context.client.get(
                f"{_base(context)}/{created.json()['id']}/directory/bots", headers=_auth(context)
            )
            preview = context.client.post(
                f"/api/v1/organizations/{context.organization.id}/agents/{context.agent.id}/connection-directory-preview",
                json={"platform_key": "slack", "kind": "bots", "credentials": _slack_payload()["credentials"]},
                headers=_auth(context),
            )

        bots = [{"id": "U0BOT1", "label": "Security Scanner", "detail": "@scanner"}]
        assert_that(saved.status_code, equal_to(status.HTTP_200_OK))
        assert_that(saved.json(), equal_to(bots))
        assert_that(preview.status_code, equal_to(status.HTTP_200_OK))
        assert_that(preview.json()["entries"], equal_to(bots))


def test_slack_connection_directory_lists_safe_channels_and_users() -> None:
    with given(_GIVEN) as context:
        created = context.client.post(_base(context), json=_slack_payload(), headers=_auth(context))
        connection_id = created.json()["id"]
        with patch(
            "api.infrastructure.slack.client.SlackClient.list_channels",
            return_value=[{"id": "C1", "name": "ops", "is_private": True}],
        ):
            channels = context.client.get(
                f"{_base(context)}/{connection_id}/directory/channels", headers=_auth(context)
            )
        with patch(
            "api.infrastructure.slack.client.SlackClient.list_users",
            return_value=[{"id": "U1", "name": "aria", "real_name": "Aria", "display_name": ""}],
        ):
            users = context.client.get(f"{_base(context)}/{connection_id}/directory/users", headers=_auth(context))

        assert_that(channels.status_code, equal_to(status.HTTP_200_OK))
        assert_that(channels.json(), equal_to([{"id": "C1", "label": "#ops", "detail": "Private channel"}]))
        assert_that(users.status_code, equal_to(status.HTTP_200_OK))
        assert_that(users.json(), equal_to([{"id": "U1", "label": "Aria", "detail": "@aria"}]))


def test_discord_connection_directory_requires_a_guild_for_nested_candidates() -> None:
    with given(_GIVEN) as context:
        created = context.client.post(_base(context), json=_discord_payload(), headers=_auth(context))
        connection_id = created.json()["id"]
        with patch(
            "api.infrastructure.discord.client.DiscordClient.list_guilds",
            return_value=[{"id": "guild-1", "name": "Community"}],
        ):
            guilds = context.client.get(f"{_base(context)}/{connection_id}/directory/guilds", headers=_auth(context))
        with patch(
            "api.infrastructure.discord.client.DiscordClient.list_guild_members",
            return_value=[{"id": "user-1", "name": "Aria"}],
        ):
            users = context.client.get(
                f"{_base(context)}/{connection_id}/directory/users?guild_id=guild-1", headers=_auth(context)
            )

        assert_that(guilds.status_code, equal_to(status.HTTP_200_OK))
        assert_that(guilds.json(), equal_to([{"id": "guild-1", "label": "Community", "detail": None}]))
        assert_that(users.status_code, equal_to(status.HTTP_200_OK))
        assert_that(users.json(), equal_to([{"id": "user-1", "label": "Aria", "detail": None}]))


def test_agent_reads_project_distinct_active_connection_platforms() -> None:
    with given(_GIVEN) as context:
        context.client.post(_base(context), json=_slack_payload(), headers=_auth(context))
        context.client.post(_base(context), json=_discord_payload(), headers=_auth(context))

        response = context.client.get(
            f"/api/v1/organizations/{context.organization.id}/agents/{context.agent.id}",
            headers=_auth(context),
        )

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        assert_that(response.json()["configured_platform_keys"], equal_to(["discord", "slack"]))


def test_list_connections_without_authentication_returns_401() -> None:
    with given(_GIVEN) as context:
        with when("I list Communication Connections without a token"):
            response = context.client.get(_base(context))

        with then("authentication is required"):
            assert_that(response.status_code, equal_to(status.HTTP_401_UNAUTHORIZED))


def test_create_connection_rejects_unknown_platform() -> None:
    with given(_GIVEN) as context:
        payload = _discord_payload()
        payload["platform_key"] = "carrier-pigeon"

        with when("I create a Connection for a plugin that is not shipped"):
            response = context.client.post(_base(context), json=payload, headers=_auth(context))

        with then("the platform key fails domain validation"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))


def test_create_connection_rejects_incomplete_payload() -> None:
    with given(_GIVEN) as context:
        with when("I omit the required credentials"):
            response = context.client.post(
                _base(context),
                json={"platform_key": "discord", "display_name": "Incomplete"},
                headers=_auth(context),
            )

        with then("request validation reports the missing field"):
            assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_ENTITY))


def test_email_connection_is_refused_when_the_environment_has_no_agent_email_domain() -> None:
    with given(_GIVEN) as context:
        with when("I add an Email connection on an environment with no agent email domain"):
            response = context.client.post(
                _base(context),
                json=_email_payload(),
                headers=_auth(context),
            )

        with then("the connection is refused rather than created with an unroutable address"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(response.json()["detail"], contains_string("AGENT_EMAIL_DOMAIN"))


def test_an_allowed_sender_that_can_never_match_is_refused_when_saved() -> None:
    with given(_GIVEN_WITH_AGENT_EMAIL) as context:
        payload = _email_payload()
        payload["settings"]["allowed_senders"] = ["@acme"]

        with when("I add an Email connection whose allowed sender is a domain with no ending"):
            refused = context.client.post(_base(context), json=payload, headers=_auth(context))

        with then("it is refused with what an entry must look like"):
            assert_that(refused.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(refused.json()["detail"], contains_string('"@acme" is not a full address'))
            assert_that(refused.json()["detail"], contains_string("@acme.com"))

        created = context.client.post(_base(context), json=_email_payload(), headers=_auth(context)).json()
        url = f"{_base(context)}/{created['id']}"

        with when("I change a saved Connection's allowed sender to one"):
            changed = context.client.patch(
                url,
                json={"revision": created["revision"], "settings": payload["settings"]},
                headers=_auth(context),
            )

        with then("the change is refused and the saved entry stays"):
            assert_that(changed.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            listed = context.client.get(_base(context), headers=_auth(context)).json()
            assert_that(listed[0]["settings"]["allowed_senders"], equal_to(["@acme.test"]))


def test_a_connection_saved_with_an_unusable_allowed_sender_can_still_be_renamed_and_disabled() -> None:
    with given(_GIVEN_WITH_AGENT_EMAIL) as context:
        created = context.client.post(_base(context), json=_email_payload(), headers=_auth(context)).json()
        delegate = context.injector.get(PostgresRepositoryDelegate)
        table = Table("communication_connection", MetaData(), autoload_with=delegate.engine)
        stored = {"sender_policy": "allowlist", "allowed_senders": ["@acme"]}
        with delegate.engine.begin() as connection:
            connection.execute(table.update().where(table.c.id == UUID(created["id"])).values(settings=stored))

        with when("I rename it the way the web form does, sending its settings back unchanged"):
            renamed = context.client.patch(
                f"{_base(context)}/{created['id']}",
                json={"revision": created["revision"], "display_name": "Renamed", "settings": stored},
                headers=_auth(context),
            )

        with then("the rename is accepted and the stored entry is left as it was"):
            assert_that(renamed.status_code, equal_to(status.HTTP_200_OK))
            assert_that(renamed.json(), has_entries(display_name="Renamed"))
            assert_that(renamed.json()["settings"]["allowed_senders"], equal_to(["@acme"]))

        with when("I disable it without sending settings"):
            disabled = context.client.patch(
                f"{_base(context)}/{created['id']}",
                json={"revision": renamed.json()["revision"], "enabled": False},
                headers=_auth(context),
            )

        with then("it is disabled"):
            assert_that(disabled.status_code, equal_to(status.HTTP_200_OK))
            assert_that(disabled.json(), has_entries(enabled=False))

        with when("I change its settings to another entry no sender can match"):
            changed = context.client.patch(
                f"{_base(context)}/{created['id']}",
                json={
                    "revision": disabled.json()["revision"],
                    "settings": {"sender_policy": "allowlist", "allowed_senders": ["@acme", "acme.org"]},
                },
                headers=_auth(context),
            )

        with then("the change is refused"):
            assert_that(changed.status_code, equal_to(status.HTTP_400_BAD_REQUEST))


def test_email_connection_is_created_without_any_per_agent_credential() -> None:
    with given(_GIVEN_WITH_AGENT_EMAIL) as context:
        with when("I add an Email connection on a configured environment"):
            response = context.client.post(
                _base(context),
                json=_email_payload(),
                headers=_auth(context),
            )

        with then("it is accepted and exposes no credential material"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            body = response.json()
            assert_that(body["platform_key"], equal_to("email"))
            assert_that(body, not_(has_key("credentials")))
            delegate = context.injector.get(PostgresRepositoryDelegate)
            with Session(delegate.engine) as session:
                connection = session.exec(
                    select(CommunicationConnection).where(CommunicationConnection.id == UUID(body["id"]))
                ).one()
                assert_that(connection.model_dump(), not_(has_key("driver_key_encrypted")))


def web_chat_is_opened(context) -> None:
    context.injector.get(WebChatService)._get_or_create_connection(context.agent.id, context.organization.id)


def test_creating_connections_records_who_deployed_the_agent_and_whether_it_was_the_first() -> None:
    with given(_GIVEN) as context:
        with when("after Web Chat is opened, I connect the Agent to Slack and then to Telegram"):
            web_chat_is_opened(context)
            first = context.client.post(_base(context), json=_slack_payload(), headers=_auth(context))
            second = context.client.post(_base(context), json=_telegram_payload(), headers=_auth(context))

        with then("each records a connection.created Event, only the first marked first, without credentials"):
            assert_that(first.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(second.status_code, equal_to(status.HTTP_201_CREATED))
            with Session(context.postgres_delegate.engine) as session:
                events = list(
                    session.exec(
                        select(OutboxMessage)
                        .where(
                            OutboxMessage.organization_id == context.organization.id,
                            OutboxMessage.event_name == COMMUNICATION_CONNECTION_CREATED,
                        )
                        .order_by(col(OutboxMessage.created_at))
                    ).all()
                )
            assert_that(
                [
                    (
                        event.payload["connection_id"],
                        event.payload["platform_key"],
                        event.payload["first_in_organization"],
                        event.payload["agent_id"],
                        event.payload["runtime"],
                        event.actor["type"],
                    )
                    for event in events
                ],
                equal_to(
                    [
                        (
                            first.json()["id"],
                            "slack",
                            True,
                            str(context.agent.id),
                            context.agent.agent_type,
                            "MEMBERSHIP",
                        ),
                        (
                            second.json()["id"],
                            "telegram",
                            False,
                            str(context.agent.id),
                            context.agent.agent_type,
                            "MEMBERSHIP",
                        ),
                    ]
                ),
            )
            assert_that(str([event.payload for event in events]), not_(contains_string(TEST_SLACK_BOT_TOKEN)))


@pytest.mark.parametrize("payload_factory", [_slack_payload, _discord_payload, _telegram_payload])
def test_new_native_connection_stores_provider_credentials_without_a_driver_key(payload_factory) -> None:
    with given(_GIVEN) as context:
        payload = payload_factory()
        with when("I create a native Connection"):
            response = context.client.post(_base(context), json=payload, headers=_auth(context))

        with then("provider credentials remain encrypted and no driver credential is minted"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            body = response.json()
            assert_that(body, not_(has_key("driver_key_encrypted")))
            delegate = context.injector.get(PostgresRepositoryDelegate)
            with Session(delegate.engine) as session:
                connection = session.exec(
                    select(CommunicationConnection).where(CommunicationConnection.id == UUID(body["id"]))
                ).one()
                assert_that(connection.model_dump(), not_(has_key("driver_key_encrypted")))
                assert_that(
                    json.loads(decrypt_token(connection.credentials_encrypted, TEST_ENCRYPTION_KEY)),
                    equal_to(payload["credentials"]),
                )


@pytest.mark.parametrize("retire_agent", [False, True])
def test_current_connection_crud_leaves_inert_legacy_fields_and_scrubs_provider_credentials(retire_agent) -> None:
    with given(_GIVEN) as context:
        created = context.client.post(_base(context), json=_discord_payload(), headers=_auth(context))
        assert_that(created.status_code, equal_to(status.HTTP_201_CREATED))
        connection_id = UUID(created.json()["id"])
        delegate = context.injector.get(PostgresRepositoryDelegate)
        # Reflection models an older reader/writer without reintroducing these
        # retired fields into the current application mapping.
        table = Table("communication_connection", MetaData(), autoload_with=delegate.engine)
        legacy_fields = {
            "driver_key_encrypted": "fixture-retired-driver",
            "ingress_lease_owner": "fixture-retired-owner",
            "ingress_lease_expires_at": datetime.now(UTC) + timedelta(hours=1),
        }
        with delegate.engine.begin() as connection:
            connection.execute(table.update().where(table.c.id == connection_id).values(**legacy_fields))

        with when("current code reads and updates a Connection with legacy values"):
            listed = context.client.get(_base(context), headers=_auth(context))
            updated = context.client.patch(
                f"{_base(context)}/{connection_id}",
                headers=_auth(context),
                json={"revision": created.json()["revision"], "display_name": "Updated native Connection"},
            )

        with then("current reads omit legacy fields and updates preserve older readers' values"):
            assert_that(listed.status_code, equal_to(status.HTTP_200_OK))
            assert_that(updated.status_code, equal_to(status.HTTP_200_OK))
            for name in legacy_fields:
                assert_that(updated.json(), not_(has_key(name)))
            with delegate.engine.connect() as connection:
                row = connection.execute(table.select().where(table.c.id == connection_id)).mappings().one()
                assert_that({name: row[name] for name in legacy_fields}, equal_to(legacy_fields))

        with when("current code retires the Connection or deletes its Agent"):
            if retire_agent:
                retired = context.client.delete(
                    f"/api/v1/organizations/{context.organization.id}/agents/{context.agent.id}",
                    headers=_auth(context),
                )
            else:
                retired = context.client.delete(
                    f"{_base(context)}/{connection_id}?revision={updated.json()['revision']}",
                    headers=_auth(context),
                )

        with then("provider credentials and identities are released while legacy values remain inert"):
            assert_that(retired.status_code, equal_to(status.HTTP_204_NO_CONTENT))
            with delegate.engine.connect() as connection:
                row = connection.execute(table.select().where(table.c.id == connection_id)).mappings().one()
                assert_that({name: row[name] for name in legacy_fields}, equal_to(legacy_fields))
                assert_that(row["credentials_encrypted"], equal_to(""))
                assert_that(row["credential_fingerprint"], none())
                assert_that(row["credential_scope_key"], none())
                assert_that(row["retired_at"], not_none())


def test_an_email_connection_is_allocated_its_own_address() -> None:
    with given(_GIVEN_WITH_AGENT_EMAIL) as context:
        with when("I add an Email connection"):
            response = context.client.post(_base(context), json=_email_payload(), headers=_auth(context))

        with then("it carries an address on the configured agent domain"):
            address = response.json()["managed_address"]
            assert_that(address, matches_regexp(r"^agent\+[a-z0-9-]+-[0-9a-f]{4}@agents\.agentbarn\.test$"))


def test_the_allocated_address_carries_a_slug_of_the_agent_name() -> None:
    with given(_GIVEN_WITH_AGENT_EMAIL) as context:
        with when("I add an Email connection for an agent named in the fixture"):
            response = context.client.post(_base(context), json=_email_payload(), headers=_auth(context))

        with then("the address is recognisable as that agent's"):
            local_part = response.json()["managed_address"].split("+")[1].split("@")[0]
            assert_that(local_part, starts_with(context.agent.name.lower().replace(" ", "-")))


def test_an_email_connection_offers_no_webhook_url_to_paste_anywhere() -> None:
    with given(_GIVEN_WITH_AGENT_EMAIL) as context:
        with when("I add an Email connection"):
            response = context.client.post(_base(context), json=_email_payload(), headers=_auth(context))

        with then("it is reached at its address, so there is no per-connection URL to configure"):
            body = response.json()
            assert_that(body["webhook_url"], equal_to(None))
            assert_that(body["managed_address"], not_(equal_to(None)))


def test_a_platform_without_a_managed_address_reports_none() -> None:
    with given(_GIVEN_WITH_AGENT_EMAIL) as context:
        with when("I add a Discord connection"):
            response = context.client.post(_base(context), json=_discord_payload(), headers=_auth(context))

        with then("no address is allocated for it"):
            assert_that(response.json()["managed_address"], equal_to(None))


def test_a_replacement_email_connection_gets_a_different_address() -> None:
    with given(_GIVEN_WITH_AGENT_EMAIL) as context:
        with when("I replace the Agent's Email connection"):
            first = context.client.post(_base(context), json=_email_payload("Support"), headers=_auth(context))
            context.client.delete(
                f"{_base(context)}/{first.json()['id']}?revision={first.json()['revision']}",
                headers=_auth(context),
            )
            second = context.client.post(_base(context), json=_email_payload("Sales"), headers=_auth(context))

        with then("the replacement is separately addressable"):
            assert_that(first.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(second.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(
                first.json()["managed_address"],
                not_(equal_to(second.json()["managed_address"])),
            )


def test_the_allocated_address_is_listed_with_the_connection() -> None:
    with given(_GIVEN_WITH_AGENT_EMAIL) as context:
        created = context.client.post(_base(context), json=_email_payload(), headers=_auth(context)).json()

        with when("I list the agent's connections"):
            response = context.client.get(_base(context), headers=_auth(context))

        with then("the address comes back with it"):
            [listed] = [item for item in response.json() if item["platform_key"] == "email"]
            assert_that(listed["managed_address"], equal_to(created["managed_address"]))


def test_retiring_an_email_connection_releases_its_address_without_freeing_it() -> None:
    with given(_GIVEN_WITH_AGENT_EMAIL) as context:
        created = context.client.post(_base(context), json=_email_payload(), headers=_auth(context)).json()
        addresses: AgentEmailAddressRepository = context.injector.get(AgentEmailAddressRepository)
        local_part = created["managed_address"].split("+")[1].split("@")[0]

        with when("I retire the connection"):
            response = context.client.delete(
                f"{_base(context)}/{created['id']}?revision={created['revision']}",
                headers=_auth(context),
            )

        with then("inbound mail no longer resolves, and the local part stays claimed"):
            assert_that(response.status_code, equal_to(status.HTTP_204_NO_CONTENT))
            assert_that(addresses.resolve(local_part), equal_to(None))
            assert_that(_local_part_row_exists(context, local_part), equal_to(True))


def test_deleting_an_agent_releases_the_addresses_of_its_email_connections() -> None:
    with given(_GIVEN_WITH_AGENT_EMAIL) as context:
        created = context.client.post(_base(context), json=_email_payload(), headers=_auth(context)).json()
        addresses: AgentEmailAddressRepository = context.injector.get(AgentEmailAddressRepository)
        local_part = created["managed_address"].split("+")[1].split("@")[0]

        with when("I delete the agent"):
            response = context.client.delete(
                f"/api/v1/organizations/{context.organization.id}/agents/{context.agent.id}",
                headers=_auth(context),
            )

        with then("its address stops routing even though the connection was never retired directly"):
            assert_that(response.status_code, is_in([status.HTTP_200_OK, status.HTTP_204_NO_CONTENT]))
            assert_that(addresses.resolve(local_part), equal_to(None))
            assert_that(_local_part_row_exists(context, local_part), equal_to(True))


def test_create_connection_requires_agent_update_permission() -> None:
    with given(_GIVEN) as context:
        context.organization_user.role = OrganizationRole.MEMBER
        context.injector.get(OrganizationUserRepository).save(context.organization_user)
        there_is_agent_access(access_role_id=AGENT_VIEWER_ROLE_ID)(context)

        with when("I create a Connection without Agent update permission"):
            response = context.client.post(
                _base(context),
                json=_discord_payload(),
                headers=_auth(context),
            )

        with then("the visible Agent rejects the mutation"):
            assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_other_organization_agent_is_hidden() -> None:
    with given([*_GIVEN, there_is_an_agent_in_another_org()]) as context:
        with when("I list Connections through the original Organization route"):
            response = context.client.get(_base(context), headers=_auth(context))

        with then("the cross-Organization Agent is hidden"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_agent_has_at_most_one_active_connection_per_platform() -> None:
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I add a second Discord connection, a Slack one, and then replace the Discord one"):
            first = client.post(_base(context), json=_discord_payload(), headers=_auth(context))
            second = client.post(
                _base(context),
                json=_discord_payload("Partner Discord", "token-two"),
                headers=_auth(context),
            )
            other_platform = client.post(_base(context), json=_slack_payload(), headers=_auth(context))
            client.delete(
                f"{_base(context)}/{first.json()['id']}?revision={first.json()['revision']}",
                headers=_auth(context),
            )
            replacement = client.post(
                _base(context),
                json=_discord_payload("Partner Discord", "token-two"),
                headers=_auth(context),
            )
            listed = client.get(_base(context), headers=_auth(context))

        with then("only one Connection per platform is active, without exposing credentials"):
            assert_that(first.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(first.json(), has_entries(platform_key="discord", display_name="Community Discord", revision=1))
            assert_that(first.json(), not_(has_key("credentials")))
            assert_that(second.status_code, equal_to(status.HTTP_409_CONFLICT))
            assert_that(second.json()["detail"], contains_string("already has a Connection on this platform"))
            assert_that(other_platform.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(replacement.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(
                sorted(item["platform_key"] for item in listed.json()),
                equal_to(["discord", "slack"]),
            )


def test_retiring_agent_releases_all_platform_credentials() -> None:
    with given(_GIVEN_WITH_HERMES_AGENT) as context:
        client: TestClient = context.client
        retired_agent_id = context.agent.id
        retired_agent_connections = _base_for_agent(context, retired_agent_id)

        with when("I retire the Hermes Agent and assign its tokens to OpenClaw"):
            slack = client.post(
                retired_agent_connections,
                json=_slack_payload(),
                headers=_auth(context),
            )
            telegram = client.post(
                retired_agent_connections,
                json=_telegram_payload(),
                headers=_auth(context),
            )
            retired = client.delete(
                f"/api/v1/organizations/{context.organization.id}/agents/{retired_agent_id}",
                headers=_auth(context),
            )
            there_is_an_agent(name="OpenClaw Agent", agent_type=AgentType.OPENCLAW)(context)
            openclaw_connections = _base(context)
            reassigned_slack = client.post(
                openclaw_connections,
                json=_slack_payload(),
                headers=_auth(context),
            )
            reassigned_telegram = client.post(
                openclaw_connections,
                json=_telegram_payload(),
                headers=_auth(context),
            )

        with then("retiring the Agent releases both platform tokens"):
            assert_that(slack.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(telegram.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(retired.status_code, equal_to(status.HTTP_204_NO_CONTENT))
            assert_that(reassigned_slack.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(reassigned_telegram.status_code, equal_to(status.HTTP_201_CREATED))


def test_duplicate_active_connection_name_returns_conflict() -> None:
    with given(_GIVEN) as context:
        client: TestClient = context.client
        client.post(_base(context), json=_discord_payload(), headers=_auth(context))

        with when("I reuse the active display name with different casing"):
            response = client.post(
                _base(context),
                json=_discord_payload("community discord", "token-two"),
                headers=_auth(context),
            )

        with then("the database-backed invariant returns a conflict"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))


def test_stale_connection_update_returns_conflict() -> None:
    with given(_GIVEN) as context:
        client: TestClient = context.client
        created = client.post(_base(context), json=_discord_payload(), headers=_auth(context)).json()
        url = f"{_base(context)}/{created['id']}"
        current = client.patch(
            url,
            json={"revision": 1, "display_name": "Updated Discord"},
            headers=_auth(context),
        )

        with when("I update using the superseded revision"):
            stale = client.patch(
                url,
                json={"revision": 1, "enabled": False},
                headers=_auth(context),
            )

        with then("optimistic concurrency rejects the stale write"):
            assert_that(current.status_code, equal_to(status.HTTP_200_OK))
            assert_that(current.json()["revision"], equal_to(2))
            assert_that(stale.status_code, equal_to(status.HTTP_409_CONFLICT))


def test_connection_settings_name_and_credentials_can_be_updated() -> None:
    with given(_GIVEN) as context:
        client: TestClient = context.client
        created = client.post(_base(context), json=_discord_payload(), headers=_auth(context)).json()

        with when("I update every editable schema-driven field"):
            response = client.patch(
                f"{_base(context)}/{created['id']}",
                json={
                    "revision": created["revision"],
                    "display_name": "Renamed Discord",
                    "settings": {"allowed_channel_ids": ["channel-two"]},
                    "credentials": {"bot_token": "rotated-token"},
                },
                headers=_auth(context),
            )

        with then("the public configuration changes without exposing credentials"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(
                response.json(),
                has_entries(
                    display_name="Renamed Discord",
                    settings={
                        "allowed_channel_ids": ["channel-two"],
                        "allowed_user_ids": [],
                        "allowed_role_ids": [],
                        "allow_all_users": False,
                        "require_mention": True,
                        "home_channel_id": None,
                        "listen_in_channel_ids": [],
                    },
                    external_identity="validation-skipped",
                    revision=2,
                ),
            )
            assert_that(response.json(), not_(has_key("credentials")))


def _stored_credentials(context, connection_id: str) -> dict:
    delegate = context.injector.get(PostgresRepositoryDelegate)
    with Session(delegate.engine) as session:
        connection = session.exec(
            select(CommunicationConnection).where(CommunicationConnection.id == UUID(connection_id))
        ).one()
        return json.loads(decrypt_token(connection.credentials_encrypted, TEST_ENCRYPTION_KEY))


def test_a_credential_left_blank_keeps_its_stored_value() -> None:
    with given(_GIVEN) as context:
        client: TestClient = context.client
        created = client.post(_base(context), json=_slack_payload(), headers=_auth(context)).json()

        with when("I replace only the bot token"):
            response = client.patch(
                f"{_base(context)}/{created['id']}",
                json={"revision": created["revision"], "credentials": {"bot_token": "xoxb-rotated", "app_token": ""}},
                headers=_auth(context),
            )

        with then("the app-level token stays as it was stored"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(
                _stored_credentials(context, created["id"]),
                equal_to({"bot_token": "xoxb-rotated", "app_token": TEST_SLACK_APP_TOKEN}),
            )


def test_new_credentials_forget_the_workspace_slack_reported() -> None:
    with given(_GIVEN) as context:
        client: TestClient = context.client
        created = client.post(_base(context), json=_slack_payload(), headers=_auth(context)).json()
        engine = context.injector.get(PostgresRepositoryDelegate).engine

        def workspace() -> str | None:
            with Session(engine) as session:
                connection = session.get(CommunicationConnection, UUID(created["id"]))
                assert connection is not None
                return connection.external_workspace_id

        with Session(engine) as session:
            connection = session.get(CommunicationConnection, UUID(created["id"]))
            assert connection is not None
            connection.external_workspace_id = "T0OLD"
            session.add(connection)
            session.commit()

        with when("the bot token is replaced, perhaps by another workspace's app"):
            response = client.patch(
                f"{_base(context)}/{created['id']}",
                json={"revision": created["revision"], "credentials": {"bot_token": "xoxb-rotated", "app_token": ""}},
                headers=_auth(context),
            )

        with then("the workspace is learned again from the new tokens"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(workspace(), equal_to(None))


def test_all_credentials_can_be_replaced_when_the_stored_credentials_cannot_be_decrypted() -> None:
    with given(_GIVEN) as context:
        client: TestClient = context.client
        payload = _slack_payload()
        created = client.post(_base(context), json=payload, headers=_auth(context))
        assert_that(created.status_code, equal_to(status.HTTP_201_CREATED))
        connection_id = created.json()["id"]
        delegate = context.injector.get(PostgresRepositoryDelegate)
        with Session(delegate.engine) as session:
            connection = session.exec(
                select(CommunicationConnection).where(CommunicationConnection.id == UUID(connection_id))
            ).one()
            connection.credentials_encrypted = encrypt_token(
                json.dumps(payload["credentials"]), Fernet.generate_key().decode()
            )
            session.commit()

        replacement = {"bot_token": "xoxb-rotated", "app_token": "xapp-rotated"}
        with when("I replace both tokens after the old encryption key was lost"):
            response = client.patch(
                f"{_base(context)}/{connection_id}",
                json={"revision": created.json()["revision"], "credentials": replacement},
                headers=_auth(context),
            )

        with then("the replacement is stored under the current encryption key"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(_stored_credentials(context, connection_id), equal_to(replacement))


def test_a_configuration_error_names_the_field_without_echoing_the_credentials() -> None:
    with given(_GIVEN) as context:
        secret = "xoxb-must-never-come-back"
        with when("I submit a Slack Connection without its app-level token"):
            response = context.client.post(
                _base(context),
                json={"platform_key": "slack", "display_name": "Slack", "credentials": {"bot_token": secret}},
                headers=_auth(context),
            )

        with then("the error names the missing field and leaves the bot token out"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(response.json()["detail"], equal_to("App-level token: Field required"))
            assert_that(response.text, not_(contains_string(secret)))


def _discord_with(**settings) -> dict:
    return {**_discord_payload(), "settings": {"allowed_channel_ids": ["channel-one"], **settings}}


def _slack_listening_in() -> dict:
    return {**_slack_payload(), "settings": {"group_policy": "open", "listen_in_channel_ids": ["C1"]}}


def test_openclaw_refuses_require_mention_off_with_discord_listen_in() -> None:
    with given(_GIVEN) as context:
        response = context.client.post(
            _base(context),
            json=_discord_with(require_mention=False, listen_in_channel_ids=["channel-one"]),
            headers=_auth(context),
        )

        assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
        assert_that(response.json()["detail"], contains_string("Require @mention"))


def test_openclaw_refuses_listen_in_on_another_platform_while_require_mention_is_off() -> None:
    with given(_GIVEN) as context:
        client: TestClient = context.client
        discord = client.post(_base(context), json=_discord_with(require_mention=False), headers=_auth(context))

        slack = client.post(_base(context), json=_slack_listening_in(), headers=_auth(context))

        assert_that(discord.status_code, equal_to(status.HTTP_201_CREATED))
        assert_that(slack.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
        assert_that(slack.json()["detail"], contains_string("Require @mention"))


def test_openclaw_refuses_turning_require_mention_off_while_listening_in() -> None:
    with given(_GIVEN) as context:
        client: TestClient = context.client
        created = client.post(
            _base(context), json=_discord_with(listen_in_channel_ids=["channel-one"]), headers=_auth(context)
        ).json()

        response = client.patch(
            f"{_base(context)}/{created['id']}",
            json={
                "revision": created["revision"],
                "settings": {
                    "allowed_channel_ids": ["channel-one"],
                    "listen_in_channel_ids": ["channel-one"],
                    "require_mention": False,
                },
            },
            headers=_auth(context),
        )

        assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))


def test_openclaw_allows_require_mention_off_without_listen_in() -> None:
    with given(_GIVEN) as context:
        response = context.client.post(
            _base(context), json=_discord_with(require_mention=False), headers=_auth(context)
        )

        assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
        assert_that(response.json()["settings"]["require_mention"], equal_to(False))


def test_openclaw_ignores_a_disabled_connection_when_checking_require_mention() -> None:
    with given(_GIVEN) as context:
        client: TestClient = context.client
        discord = client.post(_base(context), json=_discord_with(require_mention=False), headers=_auth(context)).json()
        client.patch(
            f"{_base(context)}/{discord['id']}",
            json={"revision": discord["revision"], "enabled": False},
            headers=_auth(context),
        )

        slack = client.post(_base(context), json=_slack_listening_in(), headers=_auth(context))

        assert_that(slack.status_code, equal_to(status.HTTP_201_CREATED))


def test_hermes_allows_require_mention_off_with_listen_in() -> None:
    with given(_GIVEN_WITH_HERMES_AGENT) as context:
        response = context.client.post(
            _base(context),
            json=_discord_with(require_mention=False, listen_in_channel_ids=["channel-one"]),
            headers=_auth(context),
        )

        assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))


def test_unknown_connection_update_returns_404() -> None:
    with given(_GIVEN) as context:
        with when("I update a Connection that does not exist"):
            response = context.client.patch(
                f"{_base(context)}/00000000-0000-0000-0000-000000000099",
                json={"revision": 1, "enabled": False},
                headers=_auth(context),
            )

        with then("the subordinate resource is hidden as not found"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_connection_diagnostics_and_reconnect_preserve_safe_operational_history() -> None:
    with given(_GIVEN) as context:
        client: TestClient = context.client
        created = client.post(_base(context), json=_discord_payload(), headers=_auth(context)).json()
        connection_id = UUID(created["id"])
        repository = context.injector.get(CommunicationConnectionRepository)

        repository.record_health(
            connection_id,
            ConnectionObservedStatus.ERROR,
            error_code="authorization-token",
            error_message="provider rejected an invalid credential",
        )

        with when("I inspect the Connection and request a reconnect"):
            diagnostics = client.get(f"{_base(context)}/{connection_id}/summary", headers=_auth(context))
            reconnect = client.post(f"{_base(context)}/{connection_id}/reconnect", headers=_auth(context))
            journal_page = client.get(
                f"{_base(context)}/{connection_id}/journal?page=1&page_size=2&kind=connection", headers=_auth(context)
            )
            delivery_page = client.get(
                f"{_base(context)}/{connection_id}/journal?kind=delivery", headers=_auth(context)
            )

        with then("the API separates health from delivery and records safe recovery history"):
            assert_that(diagnostics.status_code, equal_to(status.HTTP_200_OK))
            assert_that(
                diagnostics.json(),
                has_entries(
                    provider_connectivity="ERROR",
                    end_to_end_health="degraded",
                    delivery_counts=has_entries(total=0),
                ),
            )
            assert_that(reconnect.status_code, equal_to(status.HTTP_409_CONFLICT))
            assert_that(journal_page.status_code, equal_to(status.HTTP_200_OK))
            assert_that(delivery_page.status_code, equal_to(status.HTTP_200_OK))
            assert_that(
                diagnostics.json()["connection"],
                has_entries(
                    observed_status="ERROR",
                    revision=1,
                    transport="native",
                    recovery_actions=[],
                ),
            )

            with Session(context.postgres_delegate.engine) as session:
                journal = list(
                    session.exec(
                        select(CommunicationJournalEntry)
                        .where(CommunicationJournalEntry.connection_id == connection_id)
                        .order_by(col(CommunicationJournalEntry.occurred_at))
                    ).all()
                )
                events = list(
                    session.exec(
                        select(OutboxMessage)
                        .where(
                            OutboxMessage.organization_id == context.organization.id,
                            OutboxMessage.event_name != COMMUNICATION_CONNECTION_CREATED,
                        )
                        .order_by(col(OutboxMessage.created_at))
                    ).all()
                )

            assert_that(
                [getattr(entry.stage, "value", entry.stage) for entry in journal],
                equal_to(["connection_error"]),
            )
            assert_that(journal[0].error_code, equal_to("REDACTED"))
            assert_that(journal[0].error_summary, equal_to("Provider error details were redacted"))
            assert_that(len(events), equal_to(1))
            assert_that(str(events[0].payload), not_(contains_string("invalid credential")))
            assert_that(str(diagnostics.json()), not_(contains_string("provider rejected")))
            assert_that(journal_page.json(), has_entries(page=1, page_size=2, total=1))
            assert_that(len(journal_page.json()["items"]), equal_to(1))
            assert_that(str(journal_page.json()), not_(contains_string("provider rejected")))
            assert_that(delivery_page.json(), has_entries(total=0, items=[]))


def test_structured_provider_diagnostics_are_retained_without_provider_secrets() -> None:
    with given(_GIVEN) as context:
        client: TestClient = context.client
        created = client.post(_base(context), json=_telegram_payload(), headers=_auth(context)).json()
        connection_id = UUID(created["id"])
        repository = context.injector.get(CommunicationConnectionRepository)
        request = httpx.Request(
            "GET",
            "https://api.telegram.org/botsecret-token/getUpdates",
        )
        response = httpx.Response(
            503,
            request=request,
            headers={"Retry-After": "30", "X-Request-ID": "telegram-request-123"},
            json={"ok": False, "error": "service_unavailable"},
        )
        normalized = normalize_communication_error(
            httpx.HTTPStatusError("503 provider error for a botsecret-token URL", request=request, response=response),
            operation="poll_updates",
        )

        repository.record_health(
            connection_id,
            ConnectionObservedStatus.ERROR,
            error_code=normalized.code,
            error_message=normalized.summary,
            error_details=normalized.details,
        )

        summary = client.get(f"{_base(context)}/{connection_id}/summary", headers=_auth(context))
        journal = client.get(
            f"{_base(context)}/{connection_id}/journal?kind=connection",
            headers=_auth(context),
        )
        connection_list = client.get(_base(context), headers=_auth(context))

        expected_details = has_entries(
            category="provider_unavailable",
            operation="poll_updates",
            http_status=503,
            provider_code="service_unavailable",
            retryable=True,
            retry_after_seconds=30,
            request_id="telegram-request-123",
        )
        expected_summary = "The provider is temporarily unavailable (HTTP 503, service_unavailable)"

        assert_that(summary.status_code, equal_to(status.HTTP_200_OK))
        assert_that(
            summary.json()["connection"],
            has_entries(
                last_error_code="PROVIDER_UNAVAILABLE",
                last_error_message=expected_summary,
                last_error_details=expected_details,
            ),
        )
        assert_that(
            summary.json()["recent_failures"][0],
            has_entries(
                error_code="PROVIDER_UNAVAILABLE",
                error_summary=expected_summary,
                error_details=expected_details,
            ),
        )
        assert_that(
            journal.json()["items"][0],
            has_entries(
                error_code="PROVIDER_UNAVAILABLE",
                error_summary=expected_summary,
                error_details=expected_details,
            ),
        )
        assert_that(
            connection_list.json()[0],
            has_entries(
                last_error_code="PROVIDER_UNAVAILABLE",
                last_error_message=expected_summary,
                last_error_details=expected_details,
            ),
        )
        assert_that(str(summary.json()), not_(contains_string("botsecret-token")))


@pytest.mark.parametrize("platform_key", ["web", "email"])
def test_gateway_without_provider_session_only_offers_delivery_retry(platform_key: str) -> None:
    with given(_GIVEN_WITH_AGENT_EMAIL) as context:
        if platform_key == "web":
            created = context.client.post(
                f"/api/v1/organizations/{context.organization.id}/agents/{context.agent.id}/web-chat/messages",
                json={"text": "hello"},
                headers=_auth(context),
            )
            assert_that(created.status_code, equal_to(status.HTTP_202_ACCEPTED))
            connection = context.client.get(_base(context), headers=_auth(context)).json()[0]
        else:
            created = context.client.post(
                _base(context),
                json=_email_payload() if platform_key == "email" else _teams_payload(),
                headers=_auth(context),
            )
            assert_that(created.status_code, equal_to(status.HTTP_201_CREATED))
            connection = created.json()
        assert_that(connection, has_entries(transport="gateway", recovery_actions=["retry_delivery"]))

        with when("I request a reconnect without a gateway provider session"):
            response = context.client.post(f"{_base(context)}/{connection['id']}/reconnect", headers=_auth(context))

        with then("the Connection rejects the request without incrementing its revision"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
            listed = context.client.get(_base(context), headers=_auth(context))
            assert_that(listed.json()[0]["revision"], equal_to(connection["revision"]))


@pytest.mark.parametrize("platform_key", ["slack", "discord", "telegram", "teams"])
def test_native_connection_reports_no_gateway_recovery_actions(platform_key: str) -> None:
    payloads = {
        "slack": _slack_payload,
        "discord": _discord_payload,
        "telegram": _telegram_payload,
        "teams": _teams_payload,
    }
    with given(_GIVEN) as context:
        created = context.client.post(_base(context), json=payloads[platform_key](), headers=_auth(context))
        assert_that(created.status_code, equal_to(status.HTTP_201_CREATED))

        with when("I read the native Connection and its diagnostics"):
            listed = context.client.get(_base(context), headers=_auth(context))
            summary = context.client.get(f"{_base(context)}/{created.json()['id']}/summary", headers=_auth(context))

        with then("each read identifies native transport and excludes gateway recovery"):
            assert_that(listed.status_code, equal_to(status.HTTP_200_OK))
            assert_that(summary.status_code, equal_to(status.HTTP_200_OK))
            for connection in [created.json(), listed.json()[0], summary.json()["connection"]]:
                assert_that(connection, has_entries(transport="native", recovery_actions=[]))


@pytest.mark.parametrize("agent_type", [AgentType.HERMES, AgentType.OPENCLAW])
def test_native_reconnect_preserves_health_and_history(agent_type: AgentType) -> None:
    with given([*_GIVEN[:-1], there_is_an_agent(agent_type=agent_type)]) as context:
        client: TestClient = context.client
        created = client.post(_base(context), json=_discord_payload(), headers=_auth(context))
        assert_that(created.status_code, equal_to(status.HTTP_201_CREATED))
        connection_id = UUID(created.json()["id"])
        repository = context.injector.get(CommunicationConnectionRepository)
        repository.record_health(connection_id, ConnectionObservedStatus.ERROR, error_code="PROVIDER_UNAVAILABLE")

        with when("I request gateway recovery for a native Connection"):
            reconnect = client.post(f"{_base(context)}/{connection_id}/reconnect", headers=_auth(context))

        with then("the request is rejected without changing the Connection"):
            assert_that(reconnect.status_code, equal_to(status.HTTP_409_CONFLICT))
            assert_that(reconnect.json()["detail"], contains_string("restart the Agent"))
            summary = client.get(f"{_base(context)}/{connection_id}/summary", headers=_auth(context))
            assert_that(summary.status_code, equal_to(status.HTTP_200_OK))
            assert_that(summary.json()["connection"], has_entries(revision=1, observed_status="ERROR"))
            journal = client.get(f"{_base(context)}/{connection_id}/journal?kind=connection", headers=_auth(context))
            assert_that(journal.status_code, equal_to(status.HTTP_200_OK))
            assert_that([entry["stage"] for entry in journal.json()["items"]], equal_to(["connection_error"]))


def test_native_retry_preserves_historical_dead_lettered_delivery() -> None:
    with given([*_GIVEN[:-1], there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        client: TestClient = context.client
        created = client.post(_base(context), json=_discord_payload(), headers=_auth(context))
        assert_that(created.status_code, equal_to(status.HTTP_201_CREATED))
        connection_id = UUID(created.json()["id"])
        context.connection = context.injector.get(CommunicationConnectionRepository).get_active(connection_id)
        there_is_an_outbound_delivery(status=CommunicationDeliveryStatus.DEAD_LETTERED)(context)
        outbound_id = context.outbound_delivery_id
        context.injector.get(CommunicationOperationalRepository).record_journal(
            organization_id=context.organization.id,
            agent_id=context.agent.id,
            connection_id=connection_id,
            delivery_id=outbound_id,
            stage=CommunicationJournalStage.DEAD_LETTERED,
            error_code="PROVIDER_UNAVAILABLE",
        )

        with when("I retry a gateway Delivery after its Connection has moved to native transport"):
            response = client.post(
                f"{_base(context)}/{connection_id}/deliveries/{outbound_id}/retry", headers=_auth(context)
            )

        with then("the Delivery remains dead-lettered and readable without being requeued"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
            with Session(context.postgres_delegate.engine) as session:
                delivery = session.get(CommunicationDelivery, outbound_id)
                assert_that(delivery, not_none())
                assert_that(delivery.status if delivery else None, equal_to(CommunicationDeliveryStatus.DEAD_LETTERED))
            journal = client.get(
                f"{_base(context)}/{connection_id}/journal?kind=delivery&delivery_id={outbound_id}",
                headers=_auth(context),
            )
            assert_that(journal.status_code, equal_to(status.HTTP_200_OK))
            assert_that([entry["stage"] for entry in journal.json()["items"]], not_(has_item("retry_requested")))
            assert_that(journal.json()["items"][0]["stage"], equal_to("dead_lettered"))


@pytest.mark.parametrize("cross_organization", [False, True])
def test_native_recovery_keeps_unknown_or_cross_organization_resources_hidden(cross_organization: bool) -> None:
    with given(_GIVEN) as context:
        created = context.client.post(_base(context), json=_discord_payload(), headers=_auth(context))
        assert_that(created.status_code, equal_to(status.HTTP_201_CREATED))
        connection_id = created.json()["id"] if cross_organization else str(uuid4())
        if cross_organization:
            there_is_an_agent_in_another_org()(context)

        with when("I attempt recovery through an inaccessible Connection path"):
            reconnect = context.client.post(f"{_base(context)}/{connection_id}/reconnect", headers=_auth(context))
            retry = context.client.post(
                f"{_base(context)}/{connection_id}/deliveries/{uuid4()}/retry", headers=_auth(context)
            )

        with then("neither mutation reveals the Connection's native transport"):
            assert_that(reconnect.status_code, equal_to(status.HTTP_404_NOT_FOUND))
            assert_that(retry.status_code, equal_to(status.HTTP_404_NOT_FOUND))


@pytest.mark.parametrize("native", [False, True])
def test_diagnostics_read_does_not_grant_connection_recovery_permission(native: bool) -> None:
    with given(_GIVEN) as context:
        client: TestClient = context.client
        created = client.post(_base(context), json=_discord_payload(), headers=_auth(context)).json()
        connection_url = f"{_base(context)}/{created['id']}"
        context.organization_user.role = OrganizationRole.MEMBER
        context.injector.get(OrganizationUserRepository).save(context.organization_user)
        there_is_agent_access(access_role_id=AGENT_VIEWER_ROLE_ID)(context)

        with when("a viewer reads diagnostics and activity while attempting a reconnect"):
            diagnostics = client.get(f"{connection_url}/summary", headers=_auth(context))
            journal_page = client.get(f"{connection_url}/journal", headers=_auth(context))
            reconnect = client.post(f"{connection_url}/reconnect", headers=_auth(context))
            retry = client.post(f"{connection_url}/deliveries/{uuid4()}/retry", headers=_auth(context))

        with then("read access remains available while recovery requires Agent update"):
            assert_that(diagnostics.status_code, equal_to(status.HTTP_200_OK))
            assert_that(journal_page.status_code, equal_to(status.HTTP_200_OK))
            assert_that(reconnect.status_code, equal_to(status.HTTP_403_FORBIDDEN))
            assert_that(retry.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def _envelope(message_id: str) -> NormalizedCommunicationEnvelope:
    return NormalizedCommunicationEnvelope(
        provider_message_id=message_id,
        occurred_at=datetime.now(UTC),
        location=ConversationLocation(id="channel-one", type="CHANNEL", thread_id="thread-one"),
        sender=CommunicationSender(id="person-one", display_name="Person One"),
        text=f"message {message_id}",
    )


def test_connection_summary_reports_richer_health_and_delivery_signals() -> None:
    with given([*_GIVEN[:-1], there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        client: TestClient = context.client
        there_is_a_connection()(context)
        connection_id = context.connection.id
        connections = context.injector.get(CommunicationConnectionRepository)
        deliveries = context.injector.get(CommunicationDeliveryRepository)

        connections.record_health(connection_id, ConnectionObservedStatus.CONNECTED)

        succeeded = deliveries.accept_inbound(connection_id=connection_id, envelope=_envelope("succeeded"))
        claimed = deliveries.claim_next_inbound(agent_id=context.agent.id)
        assert_that(
            claimed.delivery_id if claimed is not None else None,
            equal_to(succeeded.delivery_id),
        )
        assert_that(
            deliveries.complete_runtime_delivery(
                claimed.delivery_id if claimed is not None else UUID(int=0),
                agent_id=context.agent.id,
                succeeded=True,
            ),
            is_(True),
        )

        for message_id in ("failed-one", "failed-two"):
            accepted = deliveries.accept_inbound(connection_id=connection_id, envelope=_envelope(message_id))
            claimed = deliveries.claim_next_inbound(agent_id=context.agent.id)
            assert_that(
                claimed.delivery_id if claimed is not None else None,
                equal_to(accepted.delivery_id),
            )
            assert_that(
                deliveries.complete_runtime_delivery(
                    claimed.delivery_id if claimed is not None else UUID(int=0),
                    agent_id=context.agent.id,
                    succeeded=False,
                    error_code="model_error",
                    error_message="the model failed",
                    max_attempts=1,
                ),
                is_(True),
            )

        deliveries.accept_inbound(connection_id=connection_id, envelope=_envelope("still-pending"))

        connections.record_health(
            connection_id,
            ConnectionObservedStatus.ERROR,
            error_code="authorization-token",
            error_message="provider rejected the bearer token",
        )

        with when("I inspect the Connection summary"):
            summary = client.get(f"{_base(context)}/{connection_id}/summary", headers=_auth(context))

        with then("aggregate health and delivery-trend signals are reported"):
            assert_that(summary.status_code, equal_to(status.HTTP_200_OK))
            body = summary.json()
            assert_that(body["last_successful_connection_at"], not_none())
            assert_that(body["current_error_age_seconds"], not_none())
            assert_that(body["current_error_age_seconds"], greater_than_or_equal_to(0.0))
            assert_that(body["consecutive_failure_count"], equal_to(2))
            assert_that(body["delivery_success_rate"], close_to(1 / 3, 0.001))
            assert_that(body["oldest_pending_delivery_age_seconds"], not_none())
            assert_that(
                [state["status"] for state in body["connection_history"]],
                equal_to(["ERROR", "CONNECTED"]),
            )
            assert_that(str(body), not_(contains_string("provider rejected")))


def test_diagnostics_and_journal_reject_windows_over_90_days() -> None:
    with given(_GIVEN) as context:
        created = context.client.post(_base(context), json=_discord_payload(), headers=_auth(context)).json()
        connection_id = created["id"]
        invalid_window = "2025-01-01T00:00:00Z"
        window_end = "2025-04-02T00:00:00Z"

        summary = context.client.get(
            f"{_base(context)}/{connection_id}/summary?since={invalid_window}&until={window_end}",
            headers=_auth(context),
        )
        journal = context.client.get(
            f"{_base(context)}/{connection_id}/journal?kind=connection&since={invalid_window}&until={window_end}",
            headers=_auth(context),
        )

        assert_that(summary.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
        assert_that(journal.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
        assert_that(summary.json()["detail"], equal_to("Diagnostics window cannot exceed 90 days"))
        assert_that(journal.json()["detail"], equal_to("Diagnostics window cannot exceed 90 days"))


def test_connection_and_journal_reads_redact_legacy_error_details() -> None:
    with given([*_GIVEN[:-1], there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        client: TestClient = context.client
        created = client.post(_base(context), json=_discord_payload(), headers=_auth(context)).json()
        connection_id = UUID(created["id"])
        operations = context.injector.get(CommunicationOperationalRepository)
        legacy_entry = operations.record_journal(
            organization_id=context.organization.id,
            agent_id=context.agent.id,
            connection_id=connection_id,
            stage=CommunicationJournalStage.CONNECTION_ERROR,
            error_code="provider_error",
            error_summary="Provider error details were redacted",
        )

        with Session(context.injector.get(PostgresRepositoryDelegate).engine, expire_on_commit=False) as session:
            connection = session.get(CommunicationConnection, connection_id)
            if connection is None:
                raise AssertionError("Connection was not persisted")
            connection.last_error_code = "authorization-token"
            connection.last_error_message = "provider returned confidential details"
            session.add(connection)
            journal_entry = session.get(CommunicationJournalEntry, legacy_entry.id)
            if journal_entry is None:
                raise AssertionError("Journal entry was not persisted")
            journal_entry.error_code = "authorization-token"
            journal_entry.error_summary = "provider returned confidential details"
            session.add(journal_entry)
            session.commit()

        with when("I read a Connection and its legacy journal entry"):
            connection_read = client.get(_base(context), headers=_auth(context))
            journal_read = client.get(
                f"{_base(context)}/{connection_id}/journal?kind=connection",
                headers=_auth(context),
            )

        with then("legacy error details are redacted at every read boundary"):
            assert_that(connection_read.status_code, equal_to(status.HTTP_200_OK))
            connection_items = connection_read.json()
            matching_connection = next(
                (item for item in connection_items if item.get("id") == str(connection_id)),
                None,
            )
            if matching_connection is None:
                raise AssertionError("Connection was not returned by the list endpoint")
            assert_that(
                matching_connection,
                has_entries(
                    last_error_code="REDACTED",
                    last_error_message="Provider error details were redacted",
                ),
            )
            assert_that(journal_read.status_code, equal_to(status.HTTP_200_OK))
            assert_that(
                journal_read.json()["items"][0],
                has_entries(
                    error_code="REDACTED",
                    error_summary="Provider error details were redacted",
                ),
            )


def test_communication_journal_pruning_keeps_the_configured_retention_window_bounded() -> None:
    with given([*_GIVEN[:-1], there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        client: TestClient = context.client
        created = client.post(_base(context), json=_discord_payload(), headers=_auth(context)).json()
        connection_id = UUID(created["id"])
        operations = context.injector.get(CommunicationOperationalRepository)
        now = datetime.now(UTC)

        operations.record_journal(
            organization_id=context.organization.id,
            agent_id=context.agent.id,
            connection_id=connection_id,
            stage=CommunicationJournalStage.CONNECTION_ERROR,
            occurred_at=now - timedelta(days=40),
            error_code="provider_error",
            error_summary="Provider error details were redacted",
        )
        operations.record_journal(
            organization_id=context.organization.id,
            agent_id=context.agent.id,
            connection_id=connection_id,
            stage=CommunicationJournalStage.CONNECTION_CONNECTED,
            occurred_at=now - timedelta(days=1),
        )

        with when("the retention sweep runs for a thirty-day window"):
            removed = operations.prune_journal(retention_days=30)

        with then("expired history is removed while recent operational history remains"):
            assert_that(removed, equal_to(1))
            with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
                remaining = list(
                    session.exec(
                        select(CommunicationJournalEntry).where(
                            CommunicationJournalEntry.connection_id == connection_id
                        )
                    ).all()
                )
            assert_that(remaining, has_length(1))
            assert_that(remaining[0].stage, equal_to(CommunicationJournalStage.CONNECTION_CONNECTED))


def test_journal_filters_narrow_by_stage_error_direction_and_delivery() -> None:
    with given([*_GIVEN[:-1], there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        client: TestClient = context.client
        there_is_a_connection()(context)
        connection_id = context.connection.id
        deliveries = context.injector.get(CommunicationDeliveryRepository)

        # An inbound Delivery that stays queued, plus an outbound reply that
        # gets dead-lettered, so direction and retry filters have two distinct
        # Deliveries to tell apart.
        accepted = deliveries.accept_inbound(connection_id=connection_id, envelope=_envelope("provider-1"))
        outbound_id = deliveries.enqueue_runtime_reply(
            agent_id=context.agent.id,
            source_delivery_id=accepted.delivery_id,
            reply=RuntimeReplyCreate(idempotency_key="reply-1", text="retry me"),
        )
        claimed = deliveries.claim_next_outbound()
        assert_that(claimed, is_(not_(none())))
        assert_that(
            deliveries.complete_outbound(
                outbound_id,
                error_code="provider_timeout",
                error_message="temporary provider failure",
                max_attempts=1,
            ),
            is_(True),
        )

        base = f"{_base(context)}/{connection_id}/journal"

        with when("I filter Connection activity along several axes"):
            failed_only = client.get(f"{base}?kind=delivery&failed_only=true", headers=_auth(context))
            retryable_before = client.get(f"{base}?kind=delivery&retryable_only=true", headers=_auth(context))
            inbound_direction = client.get(f"{base}?kind=delivery&direction=INBOUND", headers=_auth(context))
            outbound_direction = client.get(f"{base}?kind=delivery&direction=OUTBOUND", headers=_auth(context))
            by_stage = client.get(f"{base}?kind=delivery&stage=dead_lettered", headers=_auth(context))
            by_delivery = client.get(
                f"{base}?kind=delivery&delivery_id={outbound_id}&order=asc", headers=_auth(context)
            )

            retry = client.post(
                f"{_base(context)}/{connection_id}/deliveries/{outbound_id}/retry",
                headers=_auth(context),
            )
            retryable_after = client.get(f"{base}?kind=delivery&retryable_only=true", headers=_auth(context))

        with then("each filter composes correctly against the joined Delivery state"):
            assert_that(failed_only.json()["total"], equal_to(2))
            failed_stages = {item["stage"] for item in failed_only.json()["items"]}
            assert_that(failed_stages, equal_to({"provider_delivery_attempted", "dead_lettered"}))
            assert_that(
                all(item["error_code"] == "provider_timeout" for item in failed_only.json()["items"]), is_(True)
            )

            assert_that(retryable_before.json()["total"], equal_to(1))
            assert_that(retryable_before.json()["items"][0]["stage"], equal_to("dead_lettered"))

            assert_that(inbound_direction.json()["total"], equal_to(1))
            assert_that(inbound_direction.json()["items"][0]["stage"], equal_to("queued"))
            assert_that(outbound_direction.json()["total"], equal_to(4))

            assert_that(by_stage.json()["total"], equal_to(1))

            by_delivery_stages = [item["stage"] for item in by_delivery.json()["items"]]
            assert_that(
                by_delivery_stages,
                equal_to(
                    ["reply_queued", "provider_delivery_attempted", "provider_delivery_attempted", "dead_lettered"]
                ),
            )
            assert_that(by_delivery.json()["items"], has_length(len(by_delivery_stages)))

            assert_that(retry.status_code, equal_to(status.HTTP_202_ACCEPTED))
            # The dead-lettered Delivery Transition is still there, but the Delivery it
            # belongs to is no longer dead-lettered, so it drops off retryable_only.
            assert_that(retryable_after.json()["total"], equal_to(0))


def test_retryable_journal_filter_excludes_dead_lettered_inbound_deliveries() -> None:
    with given([*_GIVEN[:-1], there_is_an_agent(status=AgentStatus.RUNNING)]) as context:
        there_is_a_connection()(context)
        connection_id = context.connection.id
        deliveries = context.injector.get(CommunicationDeliveryRepository)
        accepted = deliveries.accept_inbound(connection_id=connection_id, envelope=_envelope("inbound-dead-letter"))
        claimed = deliveries.claim_next_inbound(agent_id=context.agent.id)
        assert_that(claimed, is_(not_(none())))
        assert_that(
            deliveries.complete_runtime_delivery(
                claimed.delivery_id if claimed is not None else UUID(int=0),
                agent_id=context.agent.id,
                succeeded=False,
                error_code="runtime_timeout",
                error_message="runtime failed",
                max_attempts=1,
            ),
            is_(True),
        )

        response = context.client.get(
            f"{_base(context)}/{connection_id}/journal?kind=delivery&retryable_only=true",
            headers=_auth(context),
        )

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        assert_that(response.json()["total"], equal_to(0))
        assert_that(accepted.delivery_id, is_(not_none()))


def _teams_payload(name: str = "Microsoft Teams") -> dict:
    return {
        "platform_key": "teams",
        "display_name": name,
        "credentials": {
            "app_id": "11111111-1111-4111-8111-111111111111",
            "app_password": "placeholder",
            "tenant_id": "22222222-2222-4222-8222-222222222222",
        },
    }


def test_install_link_returns_the_recommended_url_for_a_discord_connection() -> None:
    with given(_GIVEN) as context:
        created = context.client.post(_base(context), json=_discord_payload(), headers=_auth(context))
        connection_id = created.json()["id"]

        with when("I request the install link for the saved Connection"):
            with patch(
                "api.infrastructure.discord.client.DiscordClient.get_current_application",
                return_value={"id": "123456789012345678"},
            ):
                response = context.client.get(
                    f"{_base(context)}/{connection_id}/install-link",
                    headers=_auth(context),
                )

        with then("the recommended least-privilege install URL is returned"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(
                response.json(),
                equal_to(
                    {
                        "url": (
                            "https://discord.com/oauth2/authorize"
                            "?client_id=123456789012345678&scope=bot%20applications.commands&permissions=274878286912"
                        )
                    }
                ),
            )


def test_install_link_is_rejected_for_a_platform_without_the_capability() -> None:
    with given(_GIVEN) as context:
        created = context.client.post(_base(context), json=_slack_payload(), headers=_auth(context))
        connection_id = created.json()["id"]

        with when("I request an install link for a Slack Connection"):
            response = context.client.get(
                f"{_base(context)}/{connection_id}/install-link",
                headers=_auth(context),
            )

        with then("the platform reports it provides no bot install link"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(response.json()["detail"], contains_string("does not provide a bot install link"))


def test_install_link_is_concealed_across_organizations() -> None:
    with given(_GIVEN) as context:
        created = context.client.post(_base(context), json=_discord_payload(), headers=_auth(context))
        connection_id = created.json()["id"]
        other_agent_id = uuid4()

        with when("I request the install link through another Agent's path"):
            response = context.client.get(
                f"{_base_for_agent(context, other_agent_id)}/{connection_id}/install-link",
                headers=_auth(context),
            )

        with then("the Connection is concealed"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_teams_connection_serves_a_downloadable_app_package() -> None:
    with given(_GIVEN) as context:
        created = context.client.post(_base(context), json=_teams_payload(), headers=_auth(context))
        connection_id = created.json()["id"]

        with when("I download the Teams app package for the Connection"):
            response = context.client.get(
                f"{_base(context)}/{connection_id}/app-package",
                headers=_auth(context),
            )

        with then("a Teams-installable zip is returned"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.headers["content-type"], equal_to("application/zip"))
            assert_that(response.headers["content-disposition"], contains_string(".zip"))
            with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
                assert_that(sorted(archive.namelist()), equal_to(["color.png", "manifest.json", "outline.png"]))
                manifest = json.loads(archive.read("manifest.json"))
            assert_that(manifest["bots"][0]["botId"], equal_to("11111111-1111-4111-8111-111111111111"))
            assert_that("placeholder" in archive_text(response.content), equal_to(False))


def test_recreated_teams_connection_packages_the_same_teams_app() -> None:
    with given(_GIVEN) as context:
        first = context.client.post(_base(context), json=_teams_payload(), headers=_auth(context)).json()
        first_package = context.client.get(f"{_base(context)}/{first['id']}/app-package", headers=_auth(context))
        context.client.delete(f"{_base(context)}/{first['id']}?revision={first['revision']}", headers=_auth(context))

        with when("the Connection is re-created for the same bot and its package downloaded"):
            second = context.client.post(_base(context), json=_teams_payload(), headers=_auth(context)).json()
            second_package = context.client.get(
                f"{_base(context)}/{second['id']}/app-package",
                headers=_auth(context),
            )

        with then("the package updates the installed Teams app instead of adding a second app for the bot"):
            assert_that(second["id"], not_(equal_to(first["id"])))
            first_manifest = json.loads(archive_text(first_package.content))
            second_manifest = json.loads(archive_text(second_package.content))
            assert_that(second_manifest["id"], equal_to(first_manifest["id"]))


def test_app_package_is_rejected_for_a_platform_without_provisioning() -> None:
    with given(_GIVEN) as context:
        created = context.client.post(_base(context), json=_discord_payload(), headers=_auth(context))
        connection_id = created.json()["id"]

        with when("I request an app package for Discord"):
            response = context.client.get(
                f"{_base(context)}/{connection_id}/app-package",
                headers=_auth(context),
            )

        with then("the platform reports it provides no installable package"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))


def test_app_package_is_concealed_across_organizations() -> None:
    with given(_GIVEN) as context:
        created = context.client.post(_base(context), json=_teams_payload(), headers=_auth(context))
        connection_id = created.json()["id"]
        other_agent_id = uuid4()

        with when("I request the package through another Agent's path"):
            response = context.client.get(
                f"{_base_for_agent(context, other_agent_id)}/{connection_id}/app-package",
                headers=_auth(context),
            )

        with then("the Connection is concealed"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def archive_text(payload: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        return archive.read("manifest.json").decode()


def test_app_package_is_named_after_the_agent_not_the_connection() -> None:
    with given(_GIVEN) as context:
        created = context.client.post(
            _base(context),
            json=_teams_payload(name="Microsoft Teams"),
            headers=_auth(context),
        )
        connection_id = created.json()["id"]

        with when("I download the package for a Connection labelled with the platform name"):
            response = context.client.get(
                f"{_base(context)}/{connection_id}/app-package",
                headers=_auth(context),
            )

        with then("the bot is named after the Agent, so two Agents never collide in Teams"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            manifest = json.loads(archive_text(response.content))
            assert_that(manifest["name"]["short"], equal_to(context.agent.name))
            assert_that(manifest["name"]["short"], not_(equal_to("Microsoft Teams")))
            slug = context.agent.name.lower().replace(" ", "-")
            assert_that(response.headers["content-disposition"], contains_string(f"{slug}-teams-app.zip"))


@pytest.mark.parametrize("mutation", ["revision", "disabled", "retired", "native"])
def test_stale_email_configuration_health_cannot_mutate_changed_connection(mutation: str) -> None:
    with given(_GIVEN_WITH_AGENT_EMAIL) as context:
        created = context.client.post(_base(context), json=_email_payload(), headers=_auth(context)).json()
        connection_id = UUID(created["id"])
        repository = context.injector.get(CommunicationConnectionRepository)
        delegate = context.injector.get(PostgresRepositoryDelegate)
        with Session(delegate.engine) as session:
            connection = session.get(CommunicationConnection, connection_id)
            assert connection is not None
            if mutation == "revision":
                connection.revision += 1
            elif mutation == "disabled":
                connection.enabled = False
            elif mutation == "retired":
                connection.retired_at = datetime.now(UTC)
            else:
                connection.platform_key = "slack"
            session.add(connection)
            session.commit()
        repository.record_health(
            connection_id, ConnectionObservedStatus.CONNECTED, expected_revision=created["revision"]
        )
        with Session(delegate.engine) as session:
            connection = session.get(CommunicationConnection, connection_id)
            assert connection is not None
            assert connection.observed_status == ConnectionObservedStatus.PENDING
            assert connection.last_health_at is None


def test_concurrent_email_configuration_health_emits_one_connection_transition() -> None:
    with given(_GIVEN_WITH_AGENT_EMAIL) as context:
        created = context.client.post(_base(context), json=_email_payload(), headers=_auth(context)).json()
        connection_id = UUID(created["id"])
        repository = context.injector.get(CommunicationConnectionRepository)

        def record_health():
            repository.record_health(
                connection_id, ConnectionObservedStatus.CONNECTED, expected_revision=created["revision"]
            )

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(record_health) for _ in range(2)]
            for future in futures:
                future.result()
        delegate = context.injector.get(PostgresRepositoryDelegate)
        with Session(delegate.engine) as session:
            entries = session.exec(
                select(CommunicationJournalEntry).where(
                    col(CommunicationJournalEntry.connection_id) == connection_id,
                    col(CommunicationJournalEntry.stage) == CommunicationJournalStage.CONNECTION_CONNECTED,
                )
            ).all()
            assert len(entries) == 1
            connection = session.get(CommunicationConnection, connection_id)
            assert connection is not None
            assert_that(connection.model_dump(), not_(has_key("ingress_lease_owner")))
            assert_that(connection.model_dump(), not_(has_key("ingress_lease_expires_at")))


def test_repeat_email_maintenance_cycle_does_not_rewrite_unchanged_health() -> None:
    with given(_GIVEN_WITH_AGENT_EMAIL) as context:
        created = context.client.post(_base(context), json=_email_payload(), headers=_auth(context)).json()
        connection_id = UUID(created["id"])
        worker = context.injector.get(CommunicationsMaintenance)
        delegate = context.injector.get(PostgresRepositoryDelegate)
        asyncio.run(worker._reconcile())
        with Session(delegate.engine) as session:
            connection = session.exec(
                select(CommunicationConnection).where(col(CommunicationConnection.id) == connection_id)
            ).one()
            assert_that(connection, not_none())
            assert_that(connection.observed_status, equal_to(ConnectionObservedStatus.CONNECTED))
            previous_health_at = connection.last_health_at
            previous_version = session.exec(
                select(literal_column("xmin::text"))
                .select_from(CommunicationConnection)
                .where(col(CommunicationConnection.id) == connection_id)
            ).one()

        with when("Email maintenance validates the same configuration again"):
            asyncio.run(worker._reconcile())

        with then("the durable row and its health timestamp remain unchanged"):
            with Session(delegate.engine) as session:
                connection = session.exec(
                    select(CommunicationConnection).where(col(CommunicationConnection.id) == connection_id)
                ).one()
                assert_that(connection, not_none())
                assert_that(connection.last_health_at, equal_to(previous_health_at))
                version = session.exec(
                    select(literal_column("xmin::text"))
                    .select_from(CommunicationConnection)
                    .where(col(CommunicationConnection.id) == connection_id)
                ).one()
                assert_that(version, equal_to(previous_version))


def test_email_maintenance_pages_only_enabled_nonretired_email_connections() -> None:
    with given(_GIVEN_WITH_AGENT_EMAIL) as context:
        created = context.client.post(_base(context), json=_email_payload(), headers=_auth(context)).json()
        context.client.post(_base(context), json=_discord_payload(), headers=_auth(context))
        repository = context.injector.get(CommunicationConnectionRepository)
        page = repository.list_enabled_email_page(limit=1)
        assert [connection.id for connection in page] == [UUID(created["id"])]
        assert repository.list_enabled_email_page(after_id=page[-1].id, limit=1) == []
        delegate = context.injector.get(PostgresRepositoryDelegate)
        with Session(delegate.engine) as session:
            connection = session.get(CommunicationConnection, page[-1].id)
            assert connection is not None
            connection.enabled = False
            session.add(connection)
            session.commit()
        assert repository.list_enabled_email_page() == []


def test_journal_pruning_deletes_at_most_one_batch_and_preserves_recent_entries() -> None:
    with given(_GIVEN_WITH_AGENT_EMAIL) as context:
        created = context.client.post(_base(context), json=_discord_payload(), headers=_auth(context)).json()
        connection_id = UUID(created["id"])
        operations = context.injector.get(CommunicationOperationalRepository)
        for _ in range(3):
            operations.record_journal(
                organization_id=context.organization.id,
                agent_id=context.agent.id,
                connection_id=connection_id,
                stage=CommunicationJournalStage.CONNECTION_ERROR,
                occurred_at=datetime.now(UTC) - timedelta(days=40),
            )
        assert operations.prune_journal(retention_days=30, batch_size=2) == 2
        assert operations.prune_journal(retention_days=30, batch_size=2) == 1
        assert operations.prune_journal(retention_days=30, batch_size=2) == 0


def _custom_slack_payload() -> dict:
    return {**_slack_payload(), "settings": {"api_url": "https://chat.example.com/slack/api"}}


def test_custom_slack_server_is_accepted_only_on_a_hermes_agent() -> None:
    with given(_GIVEN_WITH_HERMES_AGENT) as context:
        client: TestClient = context.client
        hermes_id = context.agent.id

        with when("I add a Custom Slack server to a Hermes Agent, a Bot, and an OpenClaw Agent"):
            hermes = client.post(_base(context), json=_custom_slack_payload(), headers=_auth(context))
            there_is_an_agent(name="Bot", agent_type=AgentType.HERMES, parent_agent_id=hermes_id, bot_slot=1)(context)
            bot = client.post(_base(context), json=_custom_slack_payload(), headers=_auth(context))
            there_is_an_agent(name="OpenClaw Agent", agent_type=AgentType.OPENCLAW)(context)
            openclaw = client.post(_base(context), json=_custom_slack_payload(), headers=_auth(context))
            own_tokens = {"bot_token": "xoxb-openclaw-own", "app_token": "xapp-openclaw-own"}
            openclaw_slack = client.post(
                _base(context), json={**_slack_payload(), "credentials": own_tokens}, headers=_auth(context)
            )
            moved_to_custom = client.patch(
                f"{_base(context)}/{openclaw_slack.json()['id']}",
                json={"settings": _custom_slack_payload()["settings"], "revision": openclaw_slack.json()["revision"]},
                headers=_auth(context),
            )

        with then("only the Hermes Agent keeps it, stored normalized; plain Slack still works everywhere"):
            assert_that(hermes.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(hermes.json()["settings"]["api_url"], equal_to("https://chat.example.com/slack/api/"))
            for refused in (bot, openclaw, moved_to_custom):
                assert_that(refused.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
                assert_that(refused.json()["detail"], contains_string("Custom Slack server"))
            assert_that(openclaw_slack.status_code, equal_to(status.HTTP_201_CREATED))


def test_allowed_slack_bots_are_accepted_on_every_agent_and_bot() -> None:
    allowed = {**_slack_payload(), "settings": {"bot_policy": "allowlist", "allowed_bot_ids": ["U0BOT1"]}}
    with given(_GIVEN_WITH_HERMES_AGENT) as context:
        client: TestClient = context.client
        hermes_id = context.agent.id

        with when("I allow a Slack bot on a Hermes Agent, its Bot, an OpenClaw Agent and its Bot, then open one"):
            hermes = client.post(_base(context), json=allowed, headers=_auth(context))
            there_is_an_agent(name="Bot", agent_type=AgentType.HERMES, parent_agent_id=hermes_id, bot_slot=1)(context)
            hermes_bot_tokens = {"bot_token": "xoxb-hermes-bot", "app_token": "xapp-hermes-bot"}
            bot = client.post(
                _base(context), json={**allowed, "credentials": hermes_bot_tokens}, headers=_auth(context)
            )
            there_is_an_agent(name="OpenClaw Agent", agent_type=AgentType.OPENCLAW)(context)
            openclaw_id = context.agent.id
            own_tokens = {"bot_token": "xoxb-openclaw-own", "app_token": "xapp-openclaw-own"}
            openclaw = client.post(_base(context), json={**allowed, "credentials": own_tokens}, headers=_auth(context))
            opened = client.patch(
                f"{_base(context)}/{openclaw.json()['id']}",
                json={"settings": {"bot_policy": "open"}, "revision": openclaw.json()["revision"]},
                headers=_auth(context),
            )
            there_is_an_agent(
                name="OpenClaw Bot", agent_type=AgentType.OPENCLAW, parent_agent_id=openclaw_id, bot_slot=1
            )(context)
            bot_tokens = {"bot_token": "xoxb-openclaw-bot", "app_token": "xapp-openclaw-bot"}
            openclaw_bot = client.post(
                _base(context), json={**allowed, "credentials": bot_tokens}, headers=_auth(context)
            )

        with then("every one keeps it"):
            for created in (hermes, bot, openclaw, openclaw_bot):
                assert_that(created.status_code, equal_to(status.HTTP_201_CREATED))
                assert_that(created.json()["settings"]["allowed_bot_ids"], equal_to(["U0BOT1"]))
            assert_that(opened.status_code, equal_to(status.HTTP_200_OK))
            assert_that(opened.json()["settings"]["bot_policy"], equal_to("open"))


def _whatsapp_payload() -> dict:
    return {
        "platform_key": "whatsapp",
        "display_name": "WhatsApp",
        "settings": {"allowed_numbers": ["+1 555 123 4567"]},
        "credentials": {},
    }


def _pairing_url(context, connection_id: str) -> str:
    return f"{_base(context)}/{connection_id}/whatsapp-pairing"


def test_whatsapp_is_accepted_on_hermes_and_openclaw_agents_but_not_on_a_bot() -> None:
    with given(_GIVEN_WITH_HERMES_AGENT) as context:
        client: TestClient = context.client
        hermes_id = context.agent.id

        with when("I add WhatsApp to a Hermes Agent, a Bot, and an OpenClaw Agent"):
            hermes = client.post(_base(context), json=_whatsapp_payload(), headers=_auth(context))
            there_is_an_agent(name="Bot", agent_type=AgentType.HERMES, parent_agent_id=hermes_id, bot_slot=1)(context)
            bot = client.post(_base(context), json=_whatsapp_payload(), headers=_auth(context))
            there_is_an_agent(name="OpenClaw Agent", agent_type=AgentType.OPENCLAW)(context)
            openclaw = client.post(_base(context), json=_whatsapp_payload(), headers=_auth(context))

        with then("both runtimes keep it, numbers normalized; the Bot is told to use its Parent Agent"):
            for created in (hermes, openclaw):
                assert_that(created.status_code, equal_to(status.HTTP_201_CREATED))
                assert_that(created.json()["settings"]["allowed_numbers"], equal_to(["15551234567"]))
                assert_that(created.json()["settings"]["mode"], equal_to("bot"))
            assert_that(bot.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(bot.json()["detail"], contains_string("not available for a Bot"))
            assert_that(bot.json()["detail"], contains_string("Add WhatsApp to the Parent Agent instead"))


def test_whatsapp_pairing_streams_only_the_pairing_events_from_the_agent_pod() -> None:
    with given([*_GIVEN[:-1], there_is_an_agent(agent_type=AgentType.HERMES, status=AgentStatus.RUNNING)]) as context:
        client: TestClient = context.client
        k8s = context.injector.get(KubernetesClient)
        k8s.get_pod_name_for_deployment.return_value = "agent-pod"
        k8s.stream_exec_lines.return_value = iter(
            [
                '{"ts":1,"event":"started","session":"/opt/data/platforms/whatsapp/pairing"}',
                '{"level":40,"msg":"stream errored out"}',
                '{"ts":2,"event":"qr","qr":"https://wa.me/settings/linked_devices#2@abc"}',
                None,
                '{"ts":3,"event":"connected","user":{"id":"15551234567:12@s.whatsapp.net","name":"Front desk"}}',
                '{"event":"linked"}',
            ]
        )
        connection = client.post(_base(context), json=_whatsapp_payload(), headers=_auth(context)).json()

        with when("I link a phone"):
            response = client.post(_pairing_url(context, connection["id"]), headers=_auth(context))

        with then("the QR payload, linked number and outcome stream back, run in the Agent's own pod"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(
                response.text,
                equal_to(
                    'data: {"event": "qr", "qr": "https://wa.me/settings/linked_devices#2@abc"}\n\n'
                    ": keepalive\n\n"
                    'data: {"event": "connected", "phone": "+15551234567"}\n\n'
                    'data: {"event": "linked"}\n\n'
                ),
            )
            pod, _namespace, command = k8s.stream_exec_lines.call_args.args
            assert_that(pod, equal_to("agent-pod"))
            assert_that(command[:2], equal_to(["sh", "-c"]))
            assert_that(command[2], contains_string("--pair-only --pair-json"))


def test_whatsapp_pairing_on_openclaw_drives_the_gateway_login_and_passes_its_qr_image() -> None:
    with given([*_GIVEN[:-1], there_is_an_agent(agent_type=AgentType.OPENCLAW, status=AgentStatus.RUNNING)]) as context:
        client: TestClient = context.client
        k8s = context.injector.get(KubernetesClient)
        k8s.get_pod_name_for_deployment.return_value = "agent-pod"
        k8s.stream_exec_lines.return_value = iter(
            [
                '{"event":"qr_image","image":"data:image/png;base64,AAAA"}',
                '{"event":"qr_image","image":"javascript:alert(1)"}',
                '{"event":"connected"}',
                '{"event":"linked"}',
            ]
        )
        connection = client.post(_base(context), json=_whatsapp_payload(), headers=_auth(context)).json()

        with when("I link a phone to an OpenClaw Agent"):
            response = client.post(_pairing_url(context, connection["id"]), headers=_auth(context))

        with then("the gateway's own login runs in the pod, and only its PNG QR code comes back"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(
                response.text,
                equal_to(
                    'data: {"event": "qr_image", "image": "data:image/png;base64,AAAA"}\n\n'
                    'data: {"event": "connected", "phone": null}\n\n'
                    'data: {"event": "linked"}\n\n'
                ),
            )
            command = k8s.stream_exec_lines.call_args.args[2]
            assert_that(command[2], contains_string("web.login.start"))
            assert_that(command[2], not_(contains_string("bridge.js")))
            # A linked phone is logged out only when the person confirmed replacing it.
            assert_that(command[3:], equal_to(["agentbarn-whatsapp-pairing"]))
            assert_that(k8s.stream_exec_lines.call_args.kwargs["max_seconds"], equal_to(210))

        with when("they confirm replacing the phone that is linked now"):
            k8s.stream_exec_lines.return_value = iter(['{"event":"linked"}'])
            client.post(f"{_pairing_url(context, connection['id'])}?replace=true", headers=_auth(context))

        with then("the script is told to log it out"):
            assert_that(
                k8s.stream_exec_lines.call_args.args[2][3:], equal_to(["agentbarn-whatsapp-pairing", "replace"])
            )


def test_whatsapp_pairing_needs_a_running_agent_and_a_whatsapp_connection() -> None:
    with given(_GIVEN_WITH_HERMES_AGENT) as context:
        client: TestClient = context.client
        whatsapp = client.post(_base(context), json=_whatsapp_payload(), headers=_auth(context)).json()
        telegram = client.post(_base(context), json=_telegram_payload(), headers=_auth(context)).json()

        with when("I try to link a phone to a stopped Agent, and to a Telegram Connection"):
            stopped = client.post(_pairing_url(context, whatsapp["id"]), headers=_auth(context))
            wrong_platform = client.post(_pairing_url(context, telegram["id"]), headers=_auth(context))

        with then("neither starts pairing"):
            assert_that(stopped.status_code, equal_to(status.HTTP_409_CONFLICT))
            assert_that(wrong_platform.status_code, equal_to(status.HTTP_404_NOT_FOUND))
            context.injector.get(KubernetesClient).stream_exec_lines.assert_not_called()


def test_whatsapp_pairing_needs_secret_management_as_well_as_agent_update() -> None:
    with given([*_GIVEN[:-1], there_is_an_agent(agent_type=AgentType.HERMES, status=AgentStatus.RUNNING)]) as context:
        client: TestClient = context.client
        connection = client.post(_base(context), json=_whatsapp_payload(), headers=_auth(context)).json()
        context.organization_user.role = OrganizationRole.MEMBER
        context.injector.get(OrganizationUserRepository).save(context.organization_user)
        delegate = context.injector.get(PostgresRepositoryDelegate)
        role = AgentAccessRole(organization_id=context.organization.id, name=f"Updater {uuid4()}", is_system=False)
        delegate.save(role)
        for key in (PermissionKey.AGENT_READ, PermissionKey.AGENT_UPDATE):
            delegate.save(AgentAccessRolePermission(role_id=role.id, permission_id=PERMISSION_ID_BY_KEY[key]))
        there_is_agent_access(access_role_id=role.id)(context)

        with when("someone who may edit the Agent but not manage its secrets tries to link a phone"):
            response = client.post(_pairing_url(context, connection["id"]), headers=_auth(context))

        with then("it is refused: a linked phone grants the Agent that WhatsApp account"):
            assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))
            context.injector.get(KubernetesClient).stream_exec_lines.assert_not_called()


def test_whatsapp_pairing_is_refused_for_a_bot() -> None:
    with given(_GIVEN_WITH_HERMES_AGENT) as context:
        client: TestClient = context.client
        there_is_an_agent(
            name="Bot",
            agent_type=AgentType.HERMES,
            parent_agent_id=context.agent.id,
            bot_slot=1,
            status=AgentStatus.RUNNING,
        )(context)
        # The API refuses WhatsApp for a Bot, so this one is stored directly.
        connection = CommunicationConnection(
            organization_id=context.agent.organization_id,
            agent_id=context.agent.id,
            platform_key="whatsapp",
            display_name="WhatsApp",
            settings={},
            credentials_encrypted="",
        )
        context.injector.get(PostgresRepositoryDelegate).save(connection)

        with when("someone tries to link a phone to the Bot"):
            response = client.post(_pairing_url(context, str(connection.id)), headers=_auth(context))

        with then("it is refused, because the Bot shares its Parent Agent's pod"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            context.injector.get(KubernetesClient).stream_exec_lines.assert_not_called()


def test_whatsapp_pairing_is_refused_to_a_viewer() -> None:
    with given([*_GIVEN[:-1], there_is_an_agent(agent_type=AgentType.HERMES, status=AgentStatus.RUNNING)]) as context:
        client: TestClient = context.client
        connection = client.post(_base(context), json=_whatsapp_payload(), headers=_auth(context)).json()
        context.organization_user.role = OrganizationRole.MEMBER
        context.injector.get(OrganizationUserRepository).save(context.organization_user)
        there_is_agent_access(access_role_id=AGENT_VIEWER_ROLE_ID)(context)

        with when("an Agent Viewer tries to link a phone"):
            response = client.post(_pairing_url(context, connection["id"]), headers=_auth(context))

        with then("it is refused"):
            assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))
            context.injector.get(KubernetesClient).stream_exec_lines.assert_not_called()
