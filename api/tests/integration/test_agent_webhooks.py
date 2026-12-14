import hashlib
import hmac
import json
import time
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import status
from hamcrest import assert_that, equal_to, has_length, is_, none
from sqlmodel import Session, select

from api.domains.agent_webhooks.models import WebhookInvocation, WebhookInvocationStatus
from api.domains.agent_webhooks.repository import INGRESS_RATE_LIMIT
from api.domains.agents.models import AgentStatus
from api.domains.agents.repository import AgentRepository
from api.domains.communications.models import CommunicationConnection
from api.domains.communications.repository import CommunicationConnectionRepository
from api.domains.events.catalog import AGENT_WEBHOOK_CREATED, AGENT_WEBHOOK_RETIRED, AGENT_WEBHOOK_ROTATED
from api.domains.events.models import EventDelivery, OutboxMessage
from api.domains.events.processor import EventDeliveryProcessor
from api.domains.events.repository import OutboxMessageRepository
from api.domains.events.security_audit import SecurityAuditRecord
from api.domains.rbac.catalog import PERMISSION_ID_BY_KEY, PermissionKey
from api.domains.rbac.models import AgentAccessRole, AgentAccessRolePermission
from api.domains.users.organization_users.models import OrganizationRole
from api.domains.users.organization_users.repository import OrganizationUserRepository
from api.infrastructure.crypto import encrypt_token
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.tests.core.givenpy import given
from api.tests.core.modules import create_test_client, prepare_api_server, prepare_injector, set_env_variable
from api.tests.steps.agent import (
    TEST_ENCRYPTION_KEY,
    MockK8sModule,
    MockLiteLLMModule,
    there_is_agent_access,
    there_is_an_agent,
    there_is_an_agent_in_another_org,
    use_org_for_auth,
)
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
            "API_EXTERNAL_URL": "https://api.agentbarn.test",
        }
    ),
    prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
    prepare_api_server(),
    create_test_client(),
    database_repo_is_ready(),
    database_is_clean(),
    there_is_an_organization_with_user_and_access_token(),
    use_org_for_auth(),
    there_is_an_agent(status=AgentStatus.RUNNING),
]


def _auth(context) -> dict[str, str]:
    return {"Authorization": f"Bearer {context.access_token}"}


def _default_channel_settings(platform: str) -> dict:
    if platform == "slack":
        return {"default_delivery_target": {"channel_id": "C123"}}
    return {"home_channel_id": "home-1"}


def _ensure_native_connection(context, platform: str = "slack", settings: dict | None = None) -> None:
    repository = context.injector.get(CommunicationConnectionRepository)
    if repository.get_active_by_platform_key(context.agent.id, platform) is not None:
        return
    context.injector.get(PostgresRepositoryDelegate).save(
        CommunicationConnection(
            organization_id=context.organization.id,
            agent_id=context.agent.id,
            platform_key=platform,
            display_name=f"Native {platform.title()}",
            settings=_default_channel_settings(platform) if settings is None else settings,
            credentials_encrypted="unused",
        )
    )


def _webhooks_url(context, agent_id=None) -> str:
    return f"/api/v1/organizations/{context.organization.id}/agents/{agent_id or context.agent.id}/webhooks"


def _create_webhook(
    context, name: str = "Jira automation", platform: str | None = "slack", auth_mode: str | None = None
) -> dict:
    if platform is not None:
        _ensure_native_connection(context, platform)
    body = {"display_name": name, "delivery_platform": platform}
    if auth_mode is not None:
        body["auth_mode"] = auth_mode
    response = context.client.post(_webhooks_url(context), json=body, headers=_auth(context))
    assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
    return response.json()


def _fire(context, webhook_id: str, secret: str, body: dict, *, timestamp: int | None = None) -> httpx.Response:
    raw = json.dumps(body, separators=(",", ":")).encode()
    signed_at = str(int(time.time()) if timestamp is None else timestamp)
    signature = "sha256=" + hmac.new(secret.encode(), signed_at.encode() + b"." + raw, hashlib.sha256).hexdigest()
    return context.client.post(
        f"/agent-hooks/v1/{webhook_id}",
        content=raw,
        headers={
            "X-AgentBarn-Webhook-Version": "1",
            "X-AgentBarn-Timestamp": signed_at,
            "X-AgentBarn-Signature": signature,
            "Content-Type": "application/json",
        },
    )


def _fire_token(
    context, webhook_id: str, body: dict, *, authorization: str | None, version: str | None = "1"
) -> httpx.Response:
    headers = {"Content-Type": "application/json"}
    if version is not None:
        headers["X-AgentBarn-Webhook-Version"] = version
    if authorization is not None:
        headers["Authorization"] = authorization
    return context.client.post(f"/agent-hooks/v1/{webhook_id}", json=body, headers=headers)


def _invocation_count(context) -> int:
    with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
        return len(session.exec(select(WebhookInvocation)).all())


def _set_trigger_key(context, value: str = "trigger-key") -> None:
    repository = context.injector.get(AgentRepository)
    context.agent.communication_key_encrypted = encrypt_token(value, TEST_ENCRYPTION_KEY)
    repository.save(context.agent)


def _invocation(context, invocation_id: str) -> WebhookInvocation:
    with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
        invocation = session.get(WebhookInvocation, UUID(invocation_id))
        assert invocation is not None
        session.expunge(invocation)
        return invocation


def test_create_reveals_the_secret_once_and_selects_a_native_delivery_platform() -> None:
    with given(_GIVEN) as context:
        created = _create_webhook(context)

        assert_that(created["delivery_platform"], equal_to("slack"))
        assert_that(created["webhook_url"], equal_to(f"https://api.agentbarn.test/agent-hooks/v1/{created['id']}"))
        assert_that(len(created["signing_secret"]) >= 32, is_(True))

        response = context.client.get(
            f"/api/v1/organizations/{context.organization.id}/agents/{context.agent.id}/webhooks/{created['id']}",
            headers=_auth(context),
        )
        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        assert_that(response.json()["signing_secret"], none())


def test_create_rejects_a_platform_without_an_enabled_native_connection() -> None:
    with given(_GIVEN) as context:
        response = context.client.post(
            f"/api/v1/organizations/{context.organization.id}/agents/{context.agent.id}/webhooks",
            json={"display_name": "Jira", "delivery_platform": "slack"},
            headers=_auth(context),
        )

        assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))


def test_a_connection_without_a_default_channel_is_not_eligible() -> None:
    with given(_GIVEN) as context:
        _ensure_native_connection(context, "discord", settings={})

        platforms = context.client.get(
            f"/api/v1/organizations/{context.organization.id}/agents/{context.agent.id}/webhooks/delivery-platforms",
            headers=_auth(context),
        )
        created = context.client.post(
            f"/api/v1/organizations/{context.organization.id}/agents/{context.agent.id}/webhooks",
            json={"display_name": "Jira", "delivery_platform": "discord"},
            headers=_auth(context),
        )

        assert_that(platforms.status_code, equal_to(status.HTTP_200_OK))
        assert_that(platforms.json(), has_length(0))
        assert_that(created.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
        assert_that(created.json()["detail"], equal_to("The discord connection has no default channel configured"))


def test_ingress_fails_visibly_when_the_default_channel_was_removed() -> None:
    with given(_GIVEN) as context:
        webhook = _create_webhook(context, platform="telegram")
        repository = context.injector.get(CommunicationConnectionRepository)
        connection = repository.get_active_by_platform_key(context.agent.id, "telegram")
        connection.settings = {}
        context.injector.get(PostgresRepositoryDelegate).save(connection)

        response = _fire(context, webhook["id"], webhook["signing_secret"], {"prompt": "Summarize"})

        assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))
        invocation = _invocation(context, response.json()["invocation_id"])
        assert_that(invocation.status, equal_to(WebhookInvocationStatus.DISPATCH_FAILED))
        assert_that(invocation.last_error_code, equal_to("DELIVERY_CHANNEL_UNAVAILABLE"))


def test_ingress_rejects_a_prompt_over_5000_characters() -> None:
    with given(_GIVEN) as context:
        webhook = _create_webhook(context)

        response = _fire(context, webhook["id"], webhook["signing_secret"], {"prompt": "x" * 5_001})

        assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
        with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
            assert_that(list(session.exec(select(WebhookInvocation)).all()), has_length(0))


def test_signed_ingress_persists_one_idempotent_invocation_without_output() -> None:
    with given(_GIVEN) as context:
        webhook = _create_webhook(context)
        payload = {"event_id": "PROJ-42", "prompt": "Summarize PROJ-42"}

        first = _fire(context, webhook["id"], webhook["signing_secret"], payload)
        duplicate = _fire(context, webhook["id"], webhook["signing_secret"], payload)

        assert_that(first.status_code, equal_to(status.HTTP_202_ACCEPTED))
        assert_that(duplicate.json()["invocation_id"], equal_to(first.json()["invocation_id"]))
        assert_that(duplicate.json()["duplicate"], is_(True))
        invocation = _invocation(context, first.json()["invocation_id"])
        assert_that(invocation.status, equal_to(WebhookInvocationStatus.DISPATCH_FAILED))
        assert_that(invocation.last_error_code, equal_to("AGENT_NOT_RUNNING"))
        with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
            assert_that(list(session.exec(select(WebhookInvocation)).all()), has_length(1))


def test_ingress_without_event_id_creates_a_new_invocation_per_request() -> None:
    with given(_GIVEN) as context:
        webhook = _create_webhook(context)
        payload = {"prompt": "Summarize the backlog"}

        first = _fire(context, webhook["id"], webhook["signing_secret"], payload)
        second = _fire(context, webhook["id"], webhook["signing_secret"], payload)

        assert_that(first.status_code, equal_to(status.HTTP_202_ACCEPTED))
        assert_that(second.status_code, equal_to(status.HTTP_202_ACCEPTED))
        assert_that(second.json()["duplicate"], is_(False))
        assert_that(second.json()["invocation_id"] != first.json()["invocation_id"], is_(True))
        assert_that(_invocation(context, first.json()["invocation_id"]).external_event_id, none())


def test_ingress_requires_a_prompt() -> None:
    with given(_GIVEN) as context:
        webhook = _create_webhook(context)

        response = _fire(context, webhook["id"], webhook["signing_secret"], {"event_id": "evt-1"})

        assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))


def test_ingress_rejects_a_bad_signature_without_persisting_an_invocation() -> None:
    with given(_GIVEN) as context:
        webhook = _create_webhook(context)
        response = context.client.post(
            f"/agent-hooks/v1/{webhook['id']}",
            json={"event_id": "evt-1", "prompt": "Do something"},
            headers={"X-AgentBarn-Webhook-Version": "1"},
        )

        assert_that(response.status_code, equal_to(status.HTTP_401_UNAUTHORIZED))
        with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
            assert_that(list(session.exec(select(WebhookInvocation)).all()), has_length(0))


def test_ingress_rejects_a_correctly_signed_request_replayed_outside_the_window() -> None:
    with given(_GIVEN) as context:
        webhook = _create_webhook(context)
        response = _fire(
            context,
            webhook["id"],
            webhook["signing_secret"],
            {"prompt": "Do something"},
            timestamp=int(time.time()) - 301,
        )

        assert_that(response.status_code, equal_to(status.HTTP_401_UNAUTHORIZED))
        with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
            assert_that(list(session.exec(select(WebhookInvocation)).all()), has_length(0))


def test_active_webhook_names_are_unique_per_agent() -> None:
    with given(_GIVEN) as context:
        _create_webhook(context)
        response = context.client.post(
            f"/api/v1/organizations/{context.organization.id}/agents/{context.agent.id}/webhooks",
            json={"display_name": "jira AUTOMATION", "delivery_platform": "slack"},
            headers=_auth(context),
        )
        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))


def test_webhook_is_concealed_through_another_agent_path() -> None:
    with given(_GIVEN) as context:
        webhook = _create_webhook(context)
        response = context.client.get(
            f"/api/v1/organizations/{context.organization.id}/agents/{uuid4()}/webhooks/{webhook['id']}",
            headers=_auth(context),
        )
        assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_ingress_submits_a_native_job_and_stops_tracking_execution(monkeypatch: pytest.MonkeyPatch) -> None:
    with given(_GIVEN) as context:
        webhook = _create_webhook(context)
        _set_trigger_key(context)
        calls: list[dict] = []

        def accept_trigger(method, url, **kwargs):
            calls.append({"method": method, "url": url, **kwargs})
            return httpx.Response(202, json={"native_job_id": "native-job-42"})

        monkeypatch.setattr("api.domains.agent_webhooks.dispatch.httpx.request", accept_trigger)
        response = _fire(
            context,
            webhook["id"],
            webhook["signing_secret"],
            {"event_id": "evt-native", "prompt": "Prepare release notes"},
        )

        assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))
        invocation = _invocation(context, response.json()["invocation_id"])
        assert_that(invocation.status, equal_to(WebhookInvocationStatus.SUBMITTED))
        assert_that(invocation.native_job_id, equal_to("native-job-42"))
        assert_that(invocation.dispatch_attempt_count, equal_to(1))
        submitted = json.loads(calls[0]["content"])
        assert_that(submitted["delivery_platform"], equal_to("slack"))
        assert_that(submitted["prompt"], equal_to("Prepare release notes"))


def test_failed_dispatch_can_be_retried_as_a_new_generation(monkeypatch: pytest.MonkeyPatch) -> None:
    with given(_GIVEN) as context:
        webhook = _create_webhook(context)
        _set_trigger_key(context)
        monkeypatch.setattr(
            "api.domains.agent_webhooks.dispatch.httpx.request",
            lambda *args, **kwargs: httpx.Response(503),
        )
        failed = _fire(
            context,
            webhook["id"],
            webhook["signing_secret"],
            {"event_id": "evt-retry", "prompt": "Try this"},
        )
        failed_invocation = _invocation(context, failed.json()["invocation_id"])
        assert_that(failed_invocation.dispatch_attempt_count, equal_to(3))
        assert_that(failed_invocation.status, equal_to(WebhookInvocationStatus.DISPATCH_FAILED))

        monkeypatch.setattr(
            "api.domains.agent_webhooks.dispatch.httpx.request",
            lambda *args, **kwargs: httpx.Response(202, json={"native_job_id": "retry-job"}),
        )
        retried = context.client.post(
            f"/api/v1/organizations/{context.organization.id}/agents/{context.agent.id}/webhooks/"
            f"{webhook['id']}/invocations/{failed.json()['invocation_id']}/retry",
            headers=_auth(context),
        )

        assert_that(retried.status_code, equal_to(status.HTTP_200_OK))
        assert_that(retried.json()["dispatch_generation"], equal_to(2))
        assert_that(retried.json()["status"], equal_to("SUBMITTED"))
        assert_that(retried.json()["native_job_id"], equal_to("retry-job"))


def _retry(context, webhook_id: str, invocation_id: str) -> httpx.Response:
    return context.client.post(
        f"/api/v1/organizations/{context.organization.id}/agents/{context.agent.id}/webhooks/"
        f"{webhook_id}/invocations/{invocation_id}/retry",
        headers=_auth(context),
    )


def _set_invocation(context, invocation_id: str, **values) -> None:
    with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
        invocation = session.get(WebhookInvocation, UUID(invocation_id))
        assert invocation is not None
        for key, value in values.items():
            setattr(invocation, key, value)
        session.add(invocation)
        session.commit()


def test_an_abandoned_received_dispatch_can_be_retried_once_it_stalls(monkeypatch: pytest.MonkeyPatch) -> None:
    with given(_GIVEN) as context:
        webhook = _create_webhook(context)
        _set_trigger_key(context)
        monkeypatch.setattr(
            "api.domains.agent_webhooks.dispatch.httpx.request",
            lambda *args, **kwargs: httpx.Response(202, json={"native_job_id": "recovered-job"}),
        )
        fired = _fire(context, webhook["id"], webhook["signing_secret"], {"prompt": "Recover me"})
        invocation_id = fired.json()["invocation_id"]
        # As if the API process died between storing the invocation and recording the dispatch.
        _set_invocation(context, invocation_id, status=WebhookInvocationStatus.RECEIVED, native_job_id=None)

        assert_that(_retry(context, webhook["id"], invocation_id).status_code, equal_to(status.HTTP_409_CONFLICT))

        _set_invocation(context, invocation_id, updated_at=datetime.now(UTC) - timedelta(minutes=5))
        retried = _retry(context, webhook["id"], invocation_id)

        assert_that(retried.status_code, equal_to(status.HTTP_200_OK))
        assert_that(retried.json()["status"], equal_to("SUBMITTED"))
        assert_that(retried.json()["dispatch_generation"], equal_to(2))


def test_a_disabled_webhook_does_not_retry_its_invocations(monkeypatch: pytest.MonkeyPatch) -> None:
    with given(_GIVEN) as context:
        webhook = _create_webhook(context)
        _set_trigger_key(context)
        monkeypatch.setattr(
            "api.domains.agent_webhooks.dispatch.httpx.request",
            lambda *args, **kwargs: httpx.Response(400),
        )
        failed = _fire(context, webhook["id"], webhook["signing_secret"], {"prompt": "Not now"})
        disabled = context.client.patch(
            f"/api/v1/organizations/{context.organization.id}/agents/{context.agent.id}/webhooks/{webhook['id']}",
            json={"revision": webhook["revision"], "enabled": False},
            headers=_auth(context),
        )
        assert_that(disabled.status_code, equal_to(status.HTTP_200_OK))

        response = _retry(context, webhook["id"], failed.json()["invocation_id"])

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
        assert_that(
            _invocation(context, failed.json()["invocation_id"]).status,
            equal_to(WebhookInvocationStatus.DISPATCH_FAILED),
        )


# Token authentication


def test_signed_is_the_default_mode_and_reads_report_it() -> None:
    with given(_GIVEN) as context:
        created = _create_webhook(context)

        assert_that(created["auth_mode"], equal_to("signed"))
        assert_that(created["token"], none())


def test_token_mode_reveals_the_token_once_and_never_a_signing_secret() -> None:
    with given(_GIVEN) as context:
        created = _create_webhook(context, auth_mode="token")

        assert_that(created["auth_mode"], equal_to("token"))
        assert_that(created["signing_secret"], none())
        assert_that(created["token"].startswith("abwh_"), is_(True))
        assert_that(len(created["token"]) >= 40, is_(True))
        listed = context.client.get(_webhooks_url(context), headers=_auth(context)).json()
        detail = context.client.get(f"{_webhooks_url(context)}/{created['id']}", headers=_auth(context)).json()
        for read in (listed[0], detail):
            assert_that(read["auth_mode"], equal_to("token"))
            assert_that(read["token"], none())
            assert_that(read["signing_secret"], none())


def test_a_correct_bearer_token_is_accepted() -> None:
    with given(_GIVEN) as context:
        webhook = _create_webhook(context, auth_mode="token")

        response = _fire_token(
            context,
            webhook["id"],
            {"event_id": "jira-PROJ-1-comment-1", "prompt": "Reply on PROJ-1"},
            authorization=f"Bearer {webhook['token']}",
        )

        assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))
        assert_that(response.json()["duplicate"], is_(False))
        assert_that(_invocation_count(context), equal_to(1))


@pytest.mark.parametrize(
    "authorization",
    [None, "Bearer abwh_wrong", "Basic dXNlcjpwYXNz", "Bearer ", "abwh_bare"],
    ids=["missing", "wrong-token", "other-scheme", "empty-bearer", "no-scheme"],
)
def test_token_mode_refuses_a_bad_authorization_header_without_storing_an_invocation(authorization) -> None:
    with given(_GIVEN) as context:
        webhook = _create_webhook(context, auth_mode="token")

        response = _fire_token(context, webhook["id"], {"event_id": "e-1", "prompt": "Hi"}, authorization=authorization)

        assert_that(response.status_code, equal_to(status.HTTP_401_UNAUTHORIZED))
        assert_that(response.json()["detail"], equal_to("Webhook authentication failed"))
        assert_that(_invocation_count(context), equal_to(0))


def test_token_mode_refuses_a_request_that_only_carries_signature_headers() -> None:
    with given(_GIVEN) as context:
        webhook = _create_webhook(context, auth_mode="token")

        # Signed with the token as if it were an HMAC key: the mode never falls back.
        response = _fire(context, webhook["id"], webhook["token"], {"event_id": "e-1", "prompt": "Hi"})

        assert_that(response.status_code, equal_to(status.HTTP_401_UNAUTHORIZED))
        assert_that(response.json()["detail"], equal_to("Webhook authentication failed"))
        assert_that(_invocation_count(context), equal_to(0))


def test_signed_mode_refuses_a_bearer_header() -> None:
    with given(_GIVEN) as context:
        webhook = _create_webhook(context)

        response = _fire_token(
            context,
            webhook["id"],
            {"event_id": "e-1", "prompt": "Hi"},
            authorization=f"Bearer {webhook['signing_secret']}",
        )

        assert_that(response.status_code, equal_to(status.HTTP_401_UNAUTHORIZED))
        assert_that(_invocation_count(context), equal_to(0))


def test_rotating_a_token_stops_the_old_one_and_returns_the_new_one_once() -> None:
    with given(_GIVEN) as context:
        webhook = _create_webhook(context, auth_mode="token")

        rotated = context.client.post(
            f"{_webhooks_url(context)}/{webhook['id']}/rotate-secret?revision={webhook['revision']}",
            headers=_auth(context),
        )
        assert_that(rotated.status_code, equal_to(status.HTTP_200_OK))
        new_token = rotated.json()["token"]
        assert_that(rotated.json()["signing_secret"], none())
        assert_that(new_token.startswith("abwh_"), is_(True))
        assert_that(new_token != webhook["token"], is_(True))

        old = _fire_token(
            context, webhook["id"], {"event_id": "e-1", "prompt": "Hi"}, authorization=f"Bearer {webhook['token']}"
        )
        new = _fire_token(
            context, webhook["id"], {"event_id": "e-1", "prompt": "Hi"}, authorization=f"Bearer {new_token}"
        )

        assert_that(old.status_code, equal_to(status.HTTP_401_UNAUTHORIZED))
        assert_that(new.status_code, equal_to(status.HTTP_202_ACCEPTED))


def test_a_retired_token_webhook_refuses_its_token() -> None:
    with given(_GIVEN) as context:
        webhook = _create_webhook(context, auth_mode="token")
        retired = context.client.delete(
            f"{_webhooks_url(context)}/{webhook['id']}?revision={webhook['revision']}", headers=_auth(context)
        )
        assert_that(retired.status_code, equal_to(status.HTTP_204_NO_CONTENT))

        response = _fire_token(
            context, webhook["id"], {"event_id": "e-1", "prompt": "Hi"}, authorization=f"Bearer {webhook['token']}"
        )

        assert_that(response.status_code, equal_to(status.HTTP_401_UNAUTHORIZED))
        assert_that(_invocation_count(context), equal_to(0))


def test_token_mode_requires_an_event_id() -> None:
    with given(_GIVEN) as context:
        webhook = _create_webhook(context, auth_mode="token")

        response = _fire_token(context, webhook["id"], {"prompt": "Hi"}, authorization=f"Bearer {webhook['token']}")

        assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
        assert_that(response.json()["detail"], equal_to("event_id is required for this webhook"))
        assert_that(_invocation_count(context), equal_to(0))


@pytest.mark.parametrize(
    ("version", "detail"),
    [
        (None, "Missing X-AgentBarn-Webhook-Version header. Send X-AgentBarn-Webhook-Version: 1."),
        ("2", "Unsupported X-AgentBarn-Webhook-Version '2'. Supported: 1."),
    ],
    ids=["missing", "unsupported"],
)
def test_a_missing_or_unsupported_version_header_is_named_in_the_error(version, detail) -> None:
    with given(_GIVEN) as context:
        webhook = _create_webhook(context, auth_mode="token")

        response = _fire_token(
            context,
            webhook["id"],
            {"event_id": "e-1", "prompt": "Hi"},
            authorization=f"Bearer {webhook['token']}",
            version=version,
        )

        assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
        assert_that(response.json()["detail"], equal_to(detail))
        assert_that(_invocation_count(context), equal_to(0))


def test_a_token_request_replayed_days_later_returns_the_original_without_dispatching(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with given(_GIVEN) as context:
        webhook = _create_webhook(context, auth_mode="token")
        _set_trigger_key(context)
        calls: list[str] = []

        def accept_trigger(method, url, **kwargs):
            calls.append(url)
            return httpx.Response(202, json={"native_job_id": "native-job-1"})

        monkeypatch.setattr("api.domains.agent_webhooks.dispatch.httpx.request", accept_trigger)
        body = {"event_id": "jira-PROJ-1-comment-7", "prompt": "Reply on PROJ-1"}
        bearer = f"Bearer {webhook['token']}"
        first = _fire_token(context, webhook["id"], body, authorization=bearer)
        _set_invocation(context, first.json()["invocation_id"], created_at=datetime.now(UTC) - timedelta(days=3))

        replay = _fire_token(context, webhook["id"], body, authorization=bearer)

        assert_that(replay.status_code, equal_to(status.HTTP_202_ACCEPTED))
        assert_that(replay.json()["duplicate"], is_(True))
        assert_that(replay.json()["invocation_id"], equal_to(first.json()["invocation_id"]))
        assert_that(calls, has_length(1))
        assert_that(_invocation_count(context), equal_to(1))


def test_auth_mode_cannot_be_changed_after_creation() -> None:
    with given(_GIVEN) as context:
        webhook = _create_webhook(context)

        response = context.client.patch(
            f"{_webhooks_url(context)}/{webhook['id']}",
            json={"revision": webhook["revision"], "auth_mode": "token"},
            headers=_auth(context),
        )

        assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT))


# Rate limit


def _fill_rate_window(context, webhook_id: str, count: int = INGRESS_RATE_LIMIT) -> None:
    with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
        for index in range(count):
            session.add(
                WebhookInvocation(
                    organization_id=context.organization.id,
                    agent_id=context.agent.id,
                    webhook_id=UUID(webhook_id),
                    external_event_id=f"earlier-{index}",
                    prompt="Earlier",
                )
            )
        session.commit()


@pytest.mark.parametrize("auth_mode", ["signed", "token"])
def test_ingress_refuses_requests_over_the_per_webhook_limit(auth_mode: str) -> None:
    with given(_GIVEN) as context:
        webhook = _create_webhook(context, auth_mode=auth_mode)
        _fill_rate_window(context, webhook["id"])
        body = {"event_id": "one-too-many", "prompt": "Hi"}

        if auth_mode == "token":
            response = _fire_token(context, webhook["id"], body, authorization=f"Bearer {webhook['token']}")
        else:
            response = _fire(context, webhook["id"], webhook["signing_secret"], body)

        assert_that(response.status_code, equal_to(status.HTTP_429_TOO_MANY_REQUESTS))
        assert_that(response.json()["detail"], equal_to("Too many webhook requests"))
        assert_that(response.headers["Retry-After"], equal_to("60"))
        assert_that(_invocation_count(context), equal_to(INGRESS_RATE_LIMIT))


def test_invocations_older_than_the_window_do_not_count() -> None:
    with given(_GIVEN) as context:
        webhook = _create_webhook(context, auth_mode="token")
        _fill_rate_window(context, webhook["id"])
        with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
            for invocation in session.exec(select(WebhookInvocation)).all():
                invocation.created_at = datetime.now(UTC) - timedelta(seconds=61)
                session.add(invocation)
            session.commit()

        response = _fire_token(
            context, webhook["id"], {"event_id": "fresh", "prompt": "Hi"}, authorization=f"Bearer {webhook['token']}"
        )

        assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))


def test_a_repeated_event_id_still_gets_its_duplicate_over_the_limit() -> None:
    with given(_GIVEN) as context:
        webhook = _create_webhook(context, auth_mode="token")
        bearer = f"Bearer {webhook['token']}"
        body = {"event_id": "jira-PROJ-1-comment-1", "prompt": "Hi"}
        first = _fire_token(context, webhook["id"], body, authorization=bearer)
        _fill_rate_window(context, webhook["id"])

        retry = _fire_token(context, webhook["id"], body, authorization=bearer)

        assert_that(retry.status_code, equal_to(status.HTTP_202_ACCEPTED))
        assert_that(retry.json()["duplicate"], is_(True))
        assert_that(retry.json()["invocation_id"], equal_to(first.json()["invocation_id"]))


def test_the_rate_limit_is_per_webhook() -> None:
    with given(_GIVEN) as context:
        busy = _create_webhook(context, "Busy", auth_mode="token")
        quiet = _create_webhook(context, "Quiet", auth_mode="token")
        _fill_rate_window(context, busy["id"])

        response = _fire_token(
            context, quiet["id"], {"event_id": "e-1", "prompt": "Hi"}, authorization=f"Bearer {quiet['token']}"
        )

        assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))


# Authorization and tenancy


def _use_agent_updater_without_secret_management(context) -> None:
    context.organization_user.role = OrganizationRole.MEMBER
    context.injector.get(OrganizationUserRepository).save(context.organization_user)
    delegate = context.injector.get(PostgresRepositoryDelegate)
    role = AgentAccessRole(organization_id=context.organization.id, name=f"Updater {uuid4()}", is_system=False)
    delegate.save(role)
    for key in (PermissionKey.AGENT_READ, PermissionKey.AGENT_UPDATE):
        delegate.save(AgentAccessRolePermission(role_id=role.id, permission_id=PERMISSION_ID_BY_KEY[key]))
    there_is_agent_access(access_role_id=role.id)(context)


def test_token_credentials_need_secret_management() -> None:
    with given(_GIVEN) as context:
        webhook = _create_webhook(context, auth_mode="token")
        _use_agent_updater_without_secret_management(context)

        created = context.client.post(
            _webhooks_url(context),
            json={"display_name": "Jira 2", "delivery_platform": "slack", "auth_mode": "token"},
            headers=_auth(context),
        )
        rotated = context.client.post(
            f"{_webhooks_url(context)}/{webhook['id']}/rotate-secret?revision={webhook['revision']}",
            headers=_auth(context),
        )
        retired = context.client.delete(
            f"{_webhooks_url(context)}/{webhook['id']}?revision={webhook['revision']}", headers=_auth(context)
        )
        renamed = context.client.patch(
            f"{_webhooks_url(context)}/{webhook['id']}",
            json={"revision": webhook["revision"], "display_name": "Jira PROJ"},
            headers=_auth(context),
        )

        assert_that(created.status_code, equal_to(status.HTTP_403_FORBIDDEN))
        assert_that(rotated.status_code, equal_to(status.HTTP_403_FORBIDDEN))
        assert_that(retired.status_code, equal_to(status.HTTP_403_FORBIDDEN))
        assert_that(renamed.status_code, equal_to(status.HTTP_200_OK))


def test_a_token_webhook_is_concealed_through_another_agent_path() -> None:
    with given(_GIVEN) as context:
        webhook = _create_webhook(context, auth_mode="token")

        response = context.client.post(
            f"{_webhooks_url(context, uuid4())}/{webhook['id']}/rotate-secret?revision={webhook['revision']}",
            headers=_auth(context),
        )

        assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_another_organizations_agent_cannot_have_a_token_webhook_created() -> None:
    with given([*_GIVEN, there_is_an_agent_in_another_org()]) as context:
        response = context.client.post(
            _webhooks_url(context, context.other_org_agent.id),
            json={"display_name": "Jira", "delivery_platform": "slack", "auth_mode": "token"},
            headers=_auth(context),
        )

        assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


# Security Audit


def _audited(context, event_name: str) -> list[SecurityAuditRecord]:
    """Project the staged events into the audit trail; tests have no Redis broker."""
    with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
        for message in session.exec(select(OutboxMessage).where(OutboxMessage.event_name == event_name)).all():
            delivery = session.exec(select(EventDelivery).where(EventDelivery.event_id == message.event_id)).one()
            context.injector.get(OutboxMessageRepository).mark_delivery_enqueued(delivery.id)
            context.injector.get(EventDeliveryProcessor).process(delivery.id)
        return list(session.exec(select(SecurityAuditRecord).where(SecurityAuditRecord.action == event_name)).all())


@pytest.mark.parametrize("auth_mode", ["signed", "token"])
def test_credential_lifecycle_writes_one_security_audit_record_each_without_the_credential(auth_mode: str) -> None:
    with given(_GIVEN) as context:
        webhook = _create_webhook(context, auth_mode=auth_mode)
        rotated = context.client.post(
            f"{_webhooks_url(context)}/{webhook['id']}/rotate-secret?revision={webhook['revision']}",
            headers=_auth(context),
        ).json()
        context.client.delete(
            f"{_webhooks_url(context)}/{webhook['id']}?revision={rotated['revision']}", headers=_auth(context)
        )
        credentials = {webhook["signing_secret"] or webhook["token"], rotated["signing_secret"] or rotated["token"]}

        for event_name in (AGENT_WEBHOOK_CREATED, AGENT_WEBHOOK_ROTATED, AGENT_WEBHOOK_RETIRED):
            records = _audited(context, event_name)
            assert_that(records, has_length(1))
            record = records[0]
            assert_that(record.organization_id, equal_to(context.organization.id))
            assert_that(record.subject_id, equal_to(str(context.agent.id)))
            assert_that(record.subject_display, equal_to(context.agent.name))
            assert_that(record.details["webhook_id"], equal_to(webhook["id"]))
            assert_that(record.details["display_name"], equal_to("Jira automation"))
            assert_that(record.details["auth_mode"], equal_to(auth_mode))
            serialized = json.dumps(record.details)
            for credential in credentials:
                assert_that(credential in serialized, is_(False))


# No channel post


def test_a_webhook_without_a_channel_post_needs_no_connection() -> None:
    with given(_GIVEN) as context:
        created = _create_webhook(context, platform=None, auth_mode="token")

        assert_that(created["delivery_platform"], none())
        detail = context.client.get(f"{_webhooks_url(context)}/{created['id']}", headers=_auth(context)).json()
        assert_that(detail["delivery_platform"], none())


def test_create_still_requires_an_explicit_delivery_choice() -> None:
    with given(_GIVEN) as context:
        response = context.client.post(_webhooks_url(context), json={"display_name": "Jira"}, headers=_auth(context))

        assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT))


def test_a_no_post_invocation_dispatches_a_null_platform(monkeypatch: pytest.MonkeyPatch) -> None:
    with given(_GIVEN) as context:
        webhook = _create_webhook(context, platform=None, auth_mode="token")
        _set_trigger_key(context)
        calls: list[dict] = []

        def accept_trigger(method, url, **kwargs):
            calls.append(kwargs)
            return httpx.Response(202, json={"native_job_id": "native-job-7"})

        monkeypatch.setattr("api.domains.agent_webhooks.dispatch.httpx.request", accept_trigger)
        response = _fire_token(
            context,
            webhook["id"],
            {"event_id": "e-1", "prompt": "Reply on PROJ-1"},
            authorization=f"Bearer {webhook['token']}",
        )

        invocation = _invocation(context, response.json()["invocation_id"])
        assert_that(invocation.status, equal_to(WebhookInvocationStatus.SUBMITTED))
        assert_that(invocation.last_error_code, none())
        submitted = json.loads(calls[0]["content"])
        assert_that("delivery_platform" in submitted, is_(True))
        assert_that(submitted["delivery_platform"], none())


def test_an_agent_on_an_old_listener_fails_a_no_post_dispatch_visibly(monkeypatch: pytest.MonkeyPatch) -> None:
    with given(_GIVEN) as context:
        webhook = _create_webhook(context, platform=None, auth_mode="token")
        _set_trigger_key(context)
        monkeypatch.setattr(
            "api.domains.agent_webhooks.dispatch.httpx.request",
            lambda *args, **kwargs: httpx.Response(400, json={"error": "invalid trigger"}),
        )

        response = _fire_token(
            context, webhook["id"], {"event_id": "e-1", "prompt": "Hi"}, authorization=f"Bearer {webhook['token']}"
        )

        invocation = _invocation(context, response.json()["invocation_id"])
        assert_that(invocation.status, equal_to(WebhookInvocationStatus.DISPATCH_FAILED))
        assert_that(invocation.last_error_code, equal_to("AGENT_REJECTED_TRIGGER"))
        assert_that(invocation.last_error_message, equal_to("invalid trigger"))


def test_switching_to_no_post_and_back_rechecks_the_connection() -> None:
    with given(_GIVEN) as context:
        webhook = _create_webhook(context)
        url = f"{_webhooks_url(context)}/{webhook['id']}"

        to_none = context.client.patch(
            url, json={"revision": webhook["revision"], "delivery_platform": None}, headers=_auth(context)
        )
        assert_that(to_none.status_code, equal_to(status.HTTP_200_OK))
        assert_that(to_none.json()["delivery_platform"], none())

        renamed = context.client.patch(
            url, json={"revision": to_none.json()["revision"], "display_name": "Jira PROJ"}, headers=_auth(context)
        )
        assert_that(renamed.json()["delivery_platform"], none())

        no_discord = context.client.patch(
            url, json={"revision": renamed.json()["revision"], "delivery_platform": "discord"}, headers=_auth(context)
        )
        assert_that(no_discord.status_code, equal_to(status.HTTP_400_BAD_REQUEST))

        back = context.client.patch(
            url, json={"revision": renamed.json()["revision"], "delivery_platform": "slack"}, headers=_auth(context)
        )
        assert_that(back.status_code, equal_to(status.HTTP_200_OK))
        assert_that(back.json()["delivery_platform"], equal_to("slack"))


def test_changing_delivery_needs_only_agent_update() -> None:
    with given(_GIVEN) as context:
        webhook = _create_webhook(context)
        _use_agent_updater_without_secret_management(context)

        response = context.client.patch(
            f"{_webhooks_url(context)}/{webhook['id']}",
            json={"revision": webhook["revision"], "delivery_platform": None},
            headers=_auth(context),
        )

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
