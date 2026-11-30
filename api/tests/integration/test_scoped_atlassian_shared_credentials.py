"""Scoped Jira and Confluence API tokens stored as Shared Credentials.

A scoped token only works through the api.atlassian.com gateway, which is keyed by the
site's cloud ID, so an Agent's runtime needs that ID. These tests run the real
validators and the real Shared Credential and Agent APIs against a local stand-in for
the Atlassian site and gateway.
"""

import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any
from unittest.mock import MagicMock, patch

import httpx
import pytest
from fastapi import status
from hamcrest import assert_that, contains_string, equal_to, is_not
from injector import Module, provider, singleton
from sqlmodel import Session

from api.domains.agents.models import (
    PROVIDER_DISPLAY_NAMES,
    AgentSecret,
    AgentStatus,
    ConfluenceContent,
    JiraContent,
    SecretProvider,
    decrypt_content,
)
from api.domains.agents.repository import AgentRepository
from api.domains.credential_gateway.forwarding import UpstreamForwarder, UpstreamResponse
from api.domains.credential_gateway.models import GatewayToken, hash_token, issue_token_value
from api.domains.credential_gateway.repository import GatewayTokenRepository
from api.domains.integrations.repository import IntegrationRepository
from api.domains.shared_credentials.repository import SharedCredentialRepository
from api.infrastructure.integration_validators.atlassian_utils import clear_cloud_id_cache
from api.infrastructure.integration_validators.confluence import validate_confluence
from api.infrastructure.integration_validators.jira import validate_jira
from api.infrastructure.kubernetes.client import KubernetesClient
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.tests.core.givenpy import given, then, when
from api.tests.core.modules import (
    create_test_client,
    prepare_api_server,
    prepare_gateway_server,
    prepare_injector,
    set_env_variable,
)
from api.tests.steps.agent import (
    TEST_ENCRYPTION_KEY,
    MockK8sModule,
    MockLiteLLMModule,
    there_is_a_shared_credential,
    there_is_an_agent,
    use_org_for_auth,
)
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.organization import there_is_an_organization_with_user_and_access_token
from api.tests.steps.template import there_is_a_template

SITE_URL = "https://scoped-test.atlassian.net"
EMAIL = "svc@example.com"
TOKEN = "scoped-token"
CLOUD_ID = "11111111-2222-3333-4444-555555555555"

_GATEWAY_ANSWERS = {
    f"/ex/jira/{CLOUD_ID}/rest/api/3/myself": {"active": True, "displayName": "Service Bot"},
    f"/ex/confluence/{CLOUD_ID}/wiki/api/v2/spaces": {"results": [{"id": 1}]},
}


class _FakeAtlassian(BaseHTTPRequestHandler):
    """An Atlassian site and the api.atlassian.com gateway in one server.

    Like the real ones: the site's own REST endpoints reject a scoped token, and only
    the gateway path keyed by the cloud ID accepts it.
    """

    knows_cloud_id = True
    cloud_id_lookups = 0

    def do_GET(self):
        if self.path == "/_edge/tenant_info":
            type(self).cloud_id_lookups += 1
        raw = self.headers.get("Authorization", "")
        auth = base64.b64decode(raw.split(" ", 1)[1]).decode() if raw.startswith("Basic ") else ""
        if self.path == "/_edge/tenant_info" and self.knows_cloud_id:
            code, body = 200, {"cloudId": CLOUD_ID}
        elif self.path == "/_edge/tenant_info":
            code, body = 404, {}
        elif self.path in _GATEWAY_ANSWERS and auth == f"{EMAIL}:{TOKEN}":
            code, body = 200, _GATEWAY_ANSWERS[self.path]
        else:
            code, body = 401, {}
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def log_message(self, format, *args):
        pass


@pytest.fixture
def atlassian_site():
    """The fake Atlassian server answering for ``SITE_URL`` and for api.atlassian.com."""
    handler = type("Handler", (_FakeAtlassian,), {})
    server = HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    real_get = httpx.get

    def routed(url, *args, **kwargs):
        local = str(url).replace(SITE_URL, base).replace("https://api.atlassian.com", base)
        return real_get(local, *args, **kwargs)

    validators = {SecretProvider.JIRA: validate_jira, SecretProvider.CONFLUENCE: validate_confluence}
    with (
        patch("httpx.get", routed),
        patch.dict("api.domains.agents.service.PROVIDER_VALIDATORS", validators),
        patch.dict("api.domains.shared_credentials.service.PROVIDER_VALIDATORS", validators),
    ):
        yield handler
    server.shutdown()
    server.server_close()


class RecordingForwarderModule(Module):
    """Captures the credential gateway's outbound request instead of sending it."""

    @provider
    @singleton
    def provide_forwarder(self) -> UpstreamForwarder:
        mock: Any = MagicMock(spec=UpstreamForwarder)
        mock.send.return_value = UpstreamResponse(
            status_code=200, content=b"{}", headers={"Content-Type": "application/json"}
        )
        return mock


_ENV = set_env_variable({"AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY})

_GIVEN = [
    _ENV,
    prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
    prepare_api_server(),
    create_test_client(),
    database_repo_is_ready(),
    database_is_clean(),
    there_is_an_organization_with_user_and_access_token(),
    use_org_for_auth(),
    there_is_a_template(),
]

_GATEWAY_GIVEN = [
    _ENV,
    prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule(), RecordingForwarderModule()]),
    prepare_api_server(),
    create_test_client(),
    prepare_gateway_server(),
    database_repo_is_ready(),
    database_is_clean(),
    there_is_an_organization_with_user_and_access_token(),
    use_org_for_auth(),
    there_is_an_agent(),
]

_AGENT_GIVEN = [
    _ENV,
    prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
    prepare_api_server(),
    create_test_client(),
    database_repo_is_ready(),
    database_is_clean(),
    there_is_an_organization_with_user_and_access_token(),
    use_org_for_auth(),
    there_is_an_agent(),
]

_PROVIDERS = pytest.mark.parametrize("provider_key", ["jira", "confluence"])


def _scoped_content() -> dict:
    return {"site_url": SITE_URL, "use_scoped_token": True, "email": EMAIL, "api_token": TOKEN}


def _auth(context) -> dict:
    return {"Authorization": f"Bearer {context.access_token}"}


def _org(context) -> str:
    return f"/api/v1/organizations/{context.organization.id}"


def _save_shared_credential(context, provider_key: str, content: dict):
    return context.client.post(
        f"{_org(context)}/shared-credentials",
        json={"provider": provider_key, "name": f"Scoped {provider_key}", "content": content},
        headers=_auth(context),
    )


def _stored_cloud_id(context, credential_id) -> str:
    row = context.injector.get(SharedCredentialRepository).get_by_id_and_org(credential_id, context.organization.id)
    content = decrypt_content(row.provider, row.content, TEST_ENCRYPTION_KEY)
    assert isinstance(content, (JiraContent, ConfluenceContent))
    return content.cloud_id


def _create_agent_with_shared_credential(context, credential_id):
    return context.client.post(
        f"{_org(context)}/agents",
        json={
            "name": "Reviewer",
            "template_key": "test-template",
            "shared_credentials": [{"shared_credential_id": str(credential_id)}],
        },
        headers=_auth(context),
    )


def _start_agent(context, agent_id):
    """Start the Agent and return the response with everything it provisioned, as text."""
    cluster = context.injector.get(KubernetesClient)
    cluster.reset_mock()
    response = context.client.post(f"{_org(context)}/agents/{agent_id}/start", headers=_auth(context))
    return response, "\n".join(repr(call) for call in cluster.mock_calls)


def _gateway_url(provider_key: str) -> str:
    return f"https://api.atlassian.com/ex/{provider_key}/{CLOUD_ID}"


@_PROVIDERS
def test_agent_starts_with_a_scoped_shared_credential(atlassian_site, provider_key):
    with given(_GIVEN) as context:
        with when("an admin saves a scoped shared credential"):
            saved = _save_shared_credential(context, provider_key, _scoped_content())

        with then("it is stored with the site's cloud ID"):
            assert_that(saved.status_code, equal_to(status.HTTP_201_CREATED), saved.text)
            assert_that(_stored_cloud_id(context, saved.json()["id"]), equal_to(CLOUD_ID))

        with when("an Agent using it is created and started"):
            agent = _create_agent_with_shared_credential(context, saved.json()["id"])
            assert_that(agent.status_code, equal_to(status.HTTP_201_CREATED), agent.text)
            started, provisioned = _start_agent(context, agent.json()["id"])

        with then("the Agent runs and its runtime is pointed at the scoped-token gateway"):
            assert_that(started.status_code, equal_to(status.HTTP_200_OK), started.text)
            assert_that(started.json()["status"], equal_to("RUNNING"))
            assert_that(provisioned, contains_string(_gateway_url(provider_key)))


@_PROVIDERS
def test_a_cloud_id_sent_with_a_scoped_shared_credential_is_replaced_by_the_sites(atlassian_site, provider_key):
    with given(_GIVEN) as context:
        with when("an admin saves a scoped shared credential carrying another tenant's cloud ID"):
            saved = _save_shared_credential(
                context, provider_key, {**_scoped_content(), "cloud_id": "99999999-aaaa-bbbb-cccc-000000000000"}
            )

        with then("the site's own cloud ID is stored"):
            assert_that(saved.status_code, equal_to(status.HTTP_201_CREATED), saved.text)
            assert_that(_stored_cloud_id(context, saved.json()["id"]), equal_to(CLOUD_ID))


@_PROVIDERS
def test_updating_a_shared_credential_to_a_scoped_token_stores_the_cloud_id(atlassian_site, provider_key):
    non_scoped = {"site_url": SITE_URL, "email": EMAIL, "api_token": "site-token"}
    with given([*_GIVEN, there_is_a_shared_credential(provider_key, f"Shared {provider_key}", non_scoped)]) as context:
        with when("an admin replaces its content with a scoped token"):
            updated = context.client.patch(
                f"{_org(context)}/shared-credentials/{context.shared_credential.id}",
                json={"content": _scoped_content()},
                headers=_auth(context),
            )

        with then("it is stored with the site's cloud ID"):
            assert_that(updated.status_code, equal_to(status.HTTP_200_OK), updated.text)
            assert_that(_stored_cloud_id(context, context.shared_credential.id), equal_to(CLOUD_ID))


@_PROVIDERS
def test_agent_starts_with_a_scoped_shared_credential_stored_without_cloud_id(atlassian_site, provider_key):
    legacy = there_is_a_shared_credential(provider_key, f"Legacy {provider_key}", _scoped_content())
    with given([*_GIVEN, legacy]) as context:
        assert_that(_stored_cloud_id(context, context.shared_credential.id), equal_to(""))

        with when("an Agent using it is created and started"):
            agent = _create_agent_with_shared_credential(context, context.shared_credential.id)
            assert_that(agent.status_code, equal_to(status.HTTP_201_CREATED), agent.text)
            started, provisioned = _start_agent(context, agent.json()["id"])

        with then("the Agent runs and its runtime is pointed at the scoped-token gateway"):
            assert_that(started.status_code, equal_to(status.HTTP_200_OK), started.text)
            assert_that(started.json()["status"], equal_to("RUNNING"))
            assert_that(provisioned, contains_string(_gateway_url(provider_key)))


@_PROVIDERS
def test_start_is_refused_when_a_stored_credentials_cloud_id_cannot_be_resolved(atlassian_site, provider_key):
    legacy = there_is_a_shared_credential(provider_key, f"Legacy {provider_key}", _scoped_content())
    with given([*_GIVEN, legacy]) as context:
        agent = _create_agent_with_shared_credential(context, context.shared_credential.id)
        assert_that(agent.status_code, equal_to(status.HTTP_201_CREATED), agent.text)
        agent_id = agent.json()["id"]
        status_before = context.injector.get(AgentRepository).get_by_id(agent_id).status
        assert_that(_stored_cloud_id(context, context.shared_credential.id), equal_to(""))

        with when("the Agent is started while the site's cloud ID cannot be looked up"):
            atlassian_site.knows_cloud_id = False
            clear_cloud_id_cache()
            started, _ = _start_agent(context, agent_id)

        with then("the start is refused with the reason"):
            assert_that(started.status_code, equal_to(status.HTTP_400_BAD_REQUEST), started.text)
            assert_that(str(started.json()["detail"]), contains_string("Could not resolve the Atlassian Cloud ID"))

        with then("the Agent keeps its status and nothing is deployed"):
            assert_that(context.injector.get(AgentRepository).get_by_id(agent_id).status, equal_to(status_before))
            assert_that(status_before, is_not(equal_to(AgentStatus.ERROR)))
            context.injector.get(KubernetesClient).create_deployment.assert_not_called()


@_PROVIDERS
def test_attaching_a_scoped_shared_credential_stored_without_cloud_id_to_an_agent(atlassian_site, provider_key):
    legacy = there_is_a_shared_credential(provider_key, f"Legacy {provider_key}", _scoped_content())
    with given([*_AGENT_GIVEN, legacy]) as context:
        cluster = context.injector.get(KubernetesClient)

        with when("it is attached to an existing Agent from its Integrations settings"):
            applied = context.client.patch(
                f"{_org(context)}/agents/{context.agent.id}",
                json={
                    "shared_credentials": [{"shared_credential_id": str(context.shared_credential.id)}],
                    "policies": [],
                    "custom_api": {"creates": [], "updates": [], "deletes": []},
                    "restart": True,
                },
                headers=_auth(context),
            )

        with then("the Agent restarts with its runtime pointed at the scoped-token gateway"):
            assert_that(applied.status_code, equal_to(status.HTTP_200_OK), applied.text)
            assert_that(applied.json()["status"], equal_to("RUNNING"))
            provisioned = "\n".join(repr(call) for call in cluster.mock_calls)
            assert_that(provisioned, contains_string(_gateway_url(provider_key)))


@_PROVIDERS
def test_credential_gateway_forwards_a_scoped_shared_credential_stored_without_cloud_id(atlassian_site, provider_key):
    legacy = there_is_a_shared_credential(provider_key, f"Legacy {provider_key}", _scoped_content())
    with given([*_GATEWAY_GIVEN, legacy]) as context:
        token = _isolated_shared_credential_token(context, SecretProvider(provider_key))

        with when("the Agent calls the provider through the credential gateway"):
            response = context.gateway_client.get(
                f"/gateway/v1/p/{provider_key}/rest/api/3/myself", headers={"Authorization": f"Bearer {token}"}
            )

        with then("the request is forwarded to the scoped-token gateway"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
            sent = context.injector.get(UpstreamForwarder).send.call_args
            assert_that(sent.args[1], equal_to(f"{_gateway_url(provider_key)}/rest/api/3/myself"))


@_PROVIDERS
def test_credential_gateway_refuses_a_scoped_credential_whose_cloud_id_cannot_be_resolved(atlassian_site, provider_key):
    legacy = there_is_a_shared_credential(provider_key, f"Legacy {provider_key}", _scoped_content())
    atlassian_site.knows_cloud_id = False
    with given([*_GATEWAY_GIVEN, legacy]) as context:
        token = _isolated_shared_credential_token(context, SecretProvider(provider_key))
        forwarder = context.injector.get(UpstreamForwarder)

        def call_through_the_gateway():
            return context.gateway_client.get(
                f"/gateway/v1/p/{provider_key}/rest/api/3/myself", headers={"Authorization": f"Bearer {token}"}
            )

        with when("the Agent calls the provider through the credential gateway"):
            first = call_through_the_gateway()

        with then("the request is refused and nothing is forwarded"):
            assert_that(first.status_code, equal_to(status.HTTP_403_FORBIDDEN), first.text)
            forwarder.send.assert_not_called()
            assert_that(atlassian_site.cloud_id_lookups, equal_to(1))

        with when("it calls again straight away"):
            second = call_through_the_gateway()

        with then("it is refused again without another cloud ID lookup"):
            assert_that(second.status_code, equal_to(status.HTTP_403_FORBIDDEN), second.text)
            forwarder.send.assert_not_called()
            assert_that(atlassian_site.cloud_id_lookups, equal_to(1))


@_PROVIDERS
def test_saving_a_scoped_token_as_non_scoped_in_a_shared_credential_is_refused(atlassian_site, provider_key):
    wrong_type = {**_scoped_content(), "use_scoped_token": False}
    with given(_GIVEN) as context:
        with when("an admin saves a scoped token with Non-scoped token selected"):
            saved = _save_shared_credential(context, provider_key, wrong_type)

        with then("the save is refused, telling them to select Scoped token"):
            assert_that(saved.status_code, equal_to(status.HTTP_400_BAD_REQUEST), saved.text)
            assert_that(
                saved.json()["detail"],
                equal_to('This is a scoped API token. Select "Scoped token" and save again.'),
            )
            listed = context.client.get(f"{_org(context)}/shared-credentials", headers=_auth(context))
            assert_that(listed.json()["total"], equal_to(0))


@_PROVIDERS
def test_saving_a_scoped_shared_credential_fails_when_the_cloud_id_cannot_be_resolved(atlassian_site, provider_key):
    atlassian_site.knows_cloud_id = False
    with given(_GIVEN) as context:
        with when("an admin saves a scoped shared credential for a site with no cloud ID"):
            saved = _save_shared_credential(context, provider_key, _scoped_content())

        with then("the save is refused with the reason, and nothing is stored"):
            assert_that(saved.status_code, equal_to(status.HTTP_400_BAD_REQUEST), saved.text)
            assert_that(saved.json()["detail"], contains_string("Could not resolve the Atlassian Cloud ID"))
            listed = context.client.get(f"{_org(context)}/shared-credentials", headers=_auth(context))
            assert_that(listed.json()["total"], equal_to(0))


def _isolated_shared_credential_token(context, secret_provider: SecretProvider) -> str:
    """Attach the shared credential to the Agent in isolated mode and issue its gateway token."""
    delegate = context.injector.get(PostgresRepositoryDelegate)
    with Session(delegate.engine) as session:
        session.add(
            AgentSecret(
                agent_id=context.agent.id,
                provider=secret_provider,
                secret_name=PROVIDER_DISPLAY_NAMES[secret_provider],
                content=None,
                shared_credential_id=context.shared_credential.id,
            )
        )
        session.commit()
    binding = context.injector.get(AgentRepository).get_secret(context.agent.id, secret_provider)
    context.injector.get(IntegrationRepository).set_policy(context.agent.id, secret_provider, True)
    value = issue_token_value()
    context.injector.get(GatewayTokenRepository).save(
        GatewayToken(
            organization_id=context.agent.organization_id,
            agent_id=context.agent.id,
            provider=secret_provider,
            token_hash=hash_token(value),
            binding_id=binding.id,
        )
    )
    return value
