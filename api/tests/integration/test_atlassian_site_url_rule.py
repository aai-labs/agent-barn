"""Jira and Confluence site URLs must be an Atlassian Cloud site.

The API server sends the account's email and API token to the site URL, so only
``https://<name>.atlassian.net`` is accepted. Content stored before the rule existed
may name any host: it must be refused with a fixable message, and never called.
"""

import json
import logging
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from fastapi import status
from hamcrest import assert_that, contains_string, equal_to, is_not
from injector import Module, provider, singleton
from sqlmodel import Session

from api.domains.agents.models import PROVIDER_DISPLAY_NAMES, AgentSecret, AgentStatus, SecretProvider
from api.domains.agents.repository import AgentRepository
from api.domains.credential_gateway.forwarding import UpstreamForwarder
from api.domains.credential_gateway.models import GatewayToken, hash_token, issue_token_value
from api.domains.credential_gateway.repository import GatewayTokenRepository
from api.domains.integrations.repository import IntegrationRepository
from api.domains.shared_credentials.models import SharedCredential
from api.domains.shared_credentials.repository import SharedCredentialRepository
from api.infrastructure.crypto import encrypt_token
from api.infrastructure.integration_validators import PROVIDER_VALIDATORS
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
    there_is_an_agent,
    use_org_for_auth,
)
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.organization import there_is_an_organization_with_user_and_access_token
from api.tests.steps.template import there_is_a_template

SITE_URL_ERROR = "Enter your Atlassian Cloud site, like https://your-domain.atlassian.net."
INTERNAL_SITE = "http://169.254.169.254"


class RecordingForwarderModule(Module):
    """Captures the credential gateway's outbound request instead of sending it."""

    @provider
    @singleton
    def provide_forwarder(self) -> UpstreamForwarder:
        mock: Any = MagicMock(spec=UpstreamForwarder)
        return mock


def _given(*, forwarder: bool = False, agent: bool = True) -> list:
    modules: list[Module] = [MockK8sModule(), MockLiteLLMModule()]
    if forwarder:
        modules.append(RecordingForwarderModule())
    return [
        set_env_variable({"AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY}),
        prepare_injector(modules=modules),
        prepare_api_server(),
        create_test_client(),
        prepare_gateway_server(),
        database_repo_is_ready(),
        database_is_clean(),
        there_is_an_organization_with_user_and_access_token(),
        use_org_for_auth(),
        there_is_an_agent() if agent else there_is_a_template(),
    ]


_PROVIDERS = pytest.mark.parametrize("provider_key", ["jira", "confluence"])
_SOURCES = pytest.mark.parametrize("shared", [False, True])
_REJECTED_SITES = pytest.mark.parametrize(
    "site_url",
    [INTERNAL_SITE, "https://jira.internal.example.com", "https://user:pw@acme.atlassian.net"],
)


def _content(site_url: str) -> dict:
    return {"site_url": site_url, "email": "svc@example.com", "api_token": "the-token"}


def _auth(context) -> dict:
    return {"Authorization": f"Bearer {context.access_token}"}


def _org(context) -> str:
    return f"/api/v1/organizations/{context.organization.id}"


def _nothing_is_called():
    """No validator and no HTTP request may run for a refused site."""
    validator = MagicMock(side_effect=AssertionError("the provider must not be asked"))
    request = MagicMock(side_effect=AssertionError("no request may be sent"))
    validators = dict.fromkeys((SecretProvider.JIRA, SecretProvider.CONFLUENCE), validator)
    return validator, request, patch.dict(PROVIDER_VALIDATORS, validators), patch("httpx.get", request)


def _stored_before_the_rule(
    context, provider_key: str, *, shared: bool, site_url: str = INTERNAL_SITE, attached: bool = True
):
    """Attach to the Agent a credential whose stored site is not an Atlassian Cloud site.

    Written straight to the database: no save path accepts such content any more.
    """
    secret_provider = SecretProvider(provider_key)
    ciphertext = encrypt_token(json.dumps({**_content(site_url), "use_scoped_token": False}), TEST_ENCRYPTION_KEY)
    delegate = context.injector.get(PostgresRepositoryDelegate)
    with Session(delegate.engine) as session:
        credential = None
        if shared:
            credential = SharedCredential(
                organization_id=context.organization.id,
                provider=secret_provider,
                name=f"Old {provider_key}",
                content=ciphertext,
                created_by=context.user.id,
            )
            session.add(credential)
            session.flush()
        if attached:
            session.add(
                AgentSecret(
                    agent_id=context.agent.id,
                    provider=secret_provider,
                    secret_name=PROVIDER_DISPLAY_NAMES[secret_provider],
                    content=None if shared else ciphertext,
                    shared_credential_id=credential.id if credential else None,
                )
            )
        session.commit()
        return credential.id if credential else None


def _agent_status(context) -> AgentStatus:
    return context.injector.get(AgentRepository).get_by_id(context.agent.id).status


@_PROVIDERS
@_REJECTED_SITES
def test_an_agent_is_not_created_with_a_site_that_is_not_atlassian_cloud(provider_key, site_url):
    with given(_given(agent=False)) as context:
        validator, request, validators, requests = _nothing_is_called()

        with when("an Agent is created with such a site"), validators, requests:
            created = context.client.post(
                f"{_org(context)}/agents",
                json={
                    "name": "Reviewer",
                    "template_key": "test-template",
                    "secrets": [{"provider": provider_key, "content": _content(site_url)}],
                },
                headers=_auth(context),
            )

        with then("it is refused with the rule, nothing is called and no Agent exists"):
            assert_that(created.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_ENTITY), created.text)
            assert_that([error["msg"] for error in created.json()["detail"]], equal_to([SITE_URL_ERROR]))
            assert_that(validator.called, equal_to(False))
            assert_that(request.called, equal_to(False))
            listed = context.client.get(f"{_org(context)}/agents", headers=_auth(context))
            assert_that(listed.json()["total"], equal_to(0))


@_PROVIDERS
@_REJECTED_SITES
def test_a_shared_credential_is_not_saved_with_a_site_that_is_not_atlassian_cloud(provider_key, site_url):
    with given(_given(agent=False)) as context:
        validator, request, validators, requests = _nothing_is_called()

        with when("an admin saves a shared credential with such a site"), validators, requests:
            saved = context.client.post(
                f"{_org(context)}/shared-credentials",
                json={"provider": provider_key, "name": "Atlassian", "content": _content(site_url)},
                headers=_auth(context),
            )

        with then("it is refused with the rule, nothing is called and nothing is stored"):
            assert_that(saved.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_ENTITY), saved.text)
            assert_that([error["msg"] for error in saved.json()["detail"]], equal_to([SITE_URL_ERROR]))
            assert_that(validator.called, equal_to(False))
            assert_that(request.called, equal_to(False))
            listed = context.client.get(f"{_org(context)}/shared-credentials", headers=_auth(context))
            assert_that(listed.json()["total"], equal_to(0))


@_PROVIDERS
@_REJECTED_SITES
def test_a_shared_credential_is_not_updated_to_a_site_that_is_not_atlassian_cloud(provider_key, site_url):
    with given(_given(agent=False)) as context:
        credential = SharedCredential(
            organization_id=context.organization.id,
            provider=SecretProvider(provider_key),
            name="Atlassian",
            content=encrypt_token(json.dumps(_content("https://acme.atlassian.net")), TEST_ENCRYPTION_KEY),
            created_by=context.user.id,
        )
        repository = context.injector.get(SharedCredentialRepository)
        repository.save(credential)
        stored_before = credential.content
        validator, request, validators, requests = _nothing_is_called()

        with when("an admin replaces its content with such a site"), validators, requests:
            updated = context.client.patch(
                f"{_org(context)}/shared-credentials/{credential.id}",
                json={"content": _content(site_url)},
                headers=_auth(context),
            )

        with then("it is refused with the rule, nothing is called and the stored content is unchanged"):
            assert_that(updated.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_ENTITY), updated.text)
            assert_that([error["msg"] for error in updated.json()["detail"]], equal_to([SITE_URL_ERROR]))
            assert_that(validator.called, equal_to(False))
            assert_that(request.called, equal_to(False))
            stored = repository.get_by_id_and_org(credential.id, context.organization.id)
            assert_that(stored.content, equal_to(stored_before))


@_PROVIDERS
@_REJECTED_SITES
def test_an_agents_secret_is_not_updated_to_a_site_that_is_not_atlassian_cloud(provider_key, site_url):
    with given(_given()) as context:
        validator, request, validators, requests = _nothing_is_called()

        with when("the Agent is patched with a credential for such a site"), validators, requests:
            patched = context.client.patch(
                f"{_org(context)}/agents/{context.agent.id}",
                json={"secrets": [{"provider": provider_key, "content": _content(site_url)}]},
                headers=_auth(context),
            )

        with then("it is refused with the rule, nothing is called and nothing is stored"):
            assert_that(patched.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_ENTITY), patched.text)
            assert_that([error["msg"] for error in patched.json()["detail"]], equal_to([SITE_URL_ERROR]))
            assert_that(validator.called, equal_to(False))
            assert_that(request.called, equal_to(False))
            assert_that(context.injector.get(AgentRepository).get_secrets_for_agent(context.agent.id), equal_to([]))


@_PROVIDERS
def test_a_shared_credential_stored_with_another_site_cannot_be_attached_to_an_agent(provider_key):
    with given(_given()) as context:
        credential_id = _stored_before_the_rule(context, provider_key, shared=True, attached=False)
        status_before = _agent_status(context)
        validator, request, validators, requests = _nothing_is_called()

        with when("it is attached to the Agent from its Integrations settings"), validators, requests:
            patched = context.client.patch(
                f"{_org(context)}/agents/{context.agent.id}",
                json={
                    "shared_credentials": [{"shared_credential_id": str(credential_id)}],
                    "policies": [],
                    "custom_api": {"creates": [], "updates": [], "deletes": []},
                    "restart": True,
                },
                headers=_auth(context),
            )

        with then("it is refused, naming the rule and the fix"):
            assert_that(patched.status_code, equal_to(status.HTTP_400_BAD_REQUEST), patched.text)
            assert_that(str(patched.json()["detail"]), contains_string(f"(site_url: {SITE_URL_ERROR})"))
            assert_that(str(patched.json()["detail"]), contains_string("Edit the shared credential and save it again"))

        with then("the Agent is unchanged and nothing is called"):
            assert_that(context.injector.get(AgentRepository).get_secrets_for_agent(context.agent.id), equal_to([]))
            assert_that(_agent_status(context), equal_to(status_before))
            context.injector.get(KubernetesClient).create_deployment.assert_not_called()
            assert_that(validator.called, equal_to(False))
            assert_that(request.called, equal_to(False))


@_PROVIDERS
@_SOURCES
def test_start_is_refused_for_a_stored_site_that_is_not_atlassian_cloud(provider_key, shared):
    with given(_given()) as context:
        _stored_before_the_rule(context, provider_key, shared=shared)
        status_before = _agent_status(context)
        validator, request, validators, requests = _nothing_is_called()

        with when("the Agent is started"), validators, requests:
            started = context.client.post(f"{_org(context)}/agents/{context.agent.id}/start", headers=_auth(context))

        with then("the start is refused, naming the rule and the fix"):
            assert_that(started.status_code, equal_to(status.HTTP_400_BAD_REQUEST), started.text)
            assert_that(str(started.json()["detail"]), contains_string(SITE_URL_ERROR))
            assert_that(str(started.json()["detail"]), contains_string("save it again"))
            assert_that(str(started.json()["detail"]), is_not(contains_string("Value error")))

        with then("the Agent keeps its status, nothing is deployed and the site is never called"):
            assert_that(_agent_status(context), equal_to(status_before))
            assert_that(status_before, is_not(equal_to(AgentStatus.ERROR)))
            context.injector.get(KubernetesClient).create_deployment.assert_not_called()
            assert_that(validator.called, equal_to(False))
            assert_that(request.called, equal_to(False))


@_PROVIDERS
@_SOURCES
def test_credential_gateway_refuses_a_stored_site_that_is_not_atlassian_cloud(provider_key, shared, caplog):
    with given(_given(forwarder=True)) as context:
        _stored_before_the_rule(context, provider_key, shared=shared)
        secret_provider = SecretProvider(provider_key)
        binding = context.injector.get(AgentRepository).get_secret(context.agent.id, secret_provider)
        context.injector.get(IntegrationRepository).set_policy(context.agent.id, secret_provider, True)
        token = issue_token_value()
        context.injector.get(GatewayTokenRepository).save(
            GatewayToken(
                organization_id=context.agent.organization_id,
                agent_id=context.agent.id,
                provider=secret_provider,
                token_hash=hash_token(token),
                binding_id=binding.id,
            )
        )
        _, request, _, requests = _nothing_is_called()

        with when("the Agent calls the provider through the credential gateway"), requests:
            caplog.set_level(logging.WARNING, logger="api.domains.credential_gateway.service")
            response = context.gateway_client.get(
                f"/gateway/v1/p/{provider_key}/rest/api/3/myself", headers={"Authorization": f"Bearer {token}"}
            )

        with then("the request is refused and nothing is forwarded or called"):
            assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN), response.text)
            context.injector.get(UpstreamForwarder).send.assert_not_called()
            assert_that(request.called, equal_to(False))

        with then("the refusal is logged with the provider, Agent and Organization, and no credential value"):
            assert_that(
                caplog.text,
                contains_string(
                    f"Gateway refused a stored {provider_key} credential that is no longer valid "
                    f"for agent {context.agent.id} in organization {context.agent.organization_id}"
                ),
            )
            assert_that(caplog.text, is_not(contains_string("the-token")))
            assert_that(caplog.text, is_not(contains_string("169.254.169.254")))


@_PROVIDERS
@_SOURCES
def test_validating_a_stored_site_that_is_not_atlassian_cloud_names_the_fix(provider_key, shared):
    with given(_given()) as context:
        _stored_before_the_rule(context, provider_key, shared=shared)
        validator, request, validators, requests = _nothing_is_called()

        with when("the Agent's integration is validated on demand"), validators, requests:
            response = context.client.post(
                f"{_org(context)}/agents/{context.agent.id}/integrations/{provider_key}/validate",
                headers=_auth(context),
            )

        with then("it is refused with the rule and the fix, without asking the provider"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST), response.text)
            assert_that(response.json()["detail"], contains_string(SITE_URL_ERROR))
            assert_that(response.json()["detail"], contains_string(f"(site_url: {SITE_URL_ERROR})"))
            assert_that(response.json()["detail"], contains_string("save it again"))
            assert_that(validator.called, equal_to(False))
            assert_that(request.called, equal_to(False))


@_PROVIDERS
def test_validating_a_shared_credential_stored_with_another_site_names_the_fix(provider_key):
    with given(_given()) as context:
        credential_id = _stored_before_the_rule(context, provider_key, shared=True)
        validator, request, validators, requests = _nothing_is_called()

        with when("the shared credential is validated on demand"), validators, requests:
            response = context.client.post(
                f"{_org(context)}/shared-credentials/{credential_id}/validate", json={}, headers=_auth(context)
            )

        with then("it is refused with the rule and the fix, without asking the provider"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST), response.text)
            assert_that(response.json()["detail"], contains_string(SITE_URL_ERROR))
            assert_that(response.json()["detail"], contains_string(f"(site_url: {SITE_URL_ERROR})"))
            assert_that(response.json()["detail"], contains_string("save it again"))
            assert_that(validator.called, equal_to(False))
            assert_that(request.called, equal_to(False))
