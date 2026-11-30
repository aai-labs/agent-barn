from unittest.mock import MagicMock, patch
from uuid import uuid7

import pytest
from fastapi import status
from hamcrest import assert_that, equal_to, has_item, not_
from starlette.testclient import TestClient

from api.domains.agents.models import SecretProvider
from api.domains.users.organization_users.models import OrganizationRole
from api.infrastructure.integration_validators import PROVIDER_VALIDATORS, IntegrationValidationResult
from api.tests.core.givenpy import given, then, when
from api.tests.core.modules import (
    create_test_client,
    prepare_api_server,
    prepare_injector,
    set_env_variable,
)
from api.tests.steps.agent import (
    TEST_ENCRYPTION_KEY,
    MockK8sModule,
    MockLiteLLMModule,
    providers_accept_credentials,
    use_org_for_auth,
)
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.organization import (
    there_is_an_organization_with_user_and_access_token,
)
from api.tests.steps.user import there_is_a_user, there_is_an_access_token_for_user

_BASE = "/api/v1/organizations/{organization_id}/shared-credentials"

_JIRA_CONTENT = {
    "site_url": "https://test.atlassian.net",
    "email": "admin@example.com",
    "api_token": "test-jira-token",
}

_GITHUB_CONTENT = {
    "token": "ghp_test_token_12345",
    "owner": "test-org",
    "org": "test-org",
    "repos": [],
}

_GIVEN = [
    set_env_variable(
        {
            "AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY,
            "LITELLM_BASE_URL": "http://litellm:4000",
            "LITELLM_SECRET_NAME": "litellm",
            "AGENT_DEFAULT_MODEL": "litellm/openrouter/gpt-5-mini",
            "AGENT_LITELLM_BASE_URL": "http://litellm:4000",
        }
    ),
    prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
    prepare_api_server(),
    create_test_client(),
    database_repo_is_ready(),
    database_is_clean(),
    there_is_an_organization_with_user_and_access_token(),
    use_org_for_auth(),
    providers_accept_credentials(),
]


_GITLAB_CONTENT = {"base_url": "https://gitlab.example.com", "token": "glpat-shared", "repos": []}


def _auth(context) -> dict:
    return {"Authorization": f"Bearer {context.access_token}"}


def _validators_answer(provider: SecretProvider, answer):
    validator = MagicMock(side_effect=answer) if isinstance(answer, Exception) else MagicMock(return_value=answer)
    return validator, patch.dict(PROVIDER_VALIDATORS, {provider: validator})


def _create_gitlab(client, context, name: str = "Shared GitLab"):
    return client.post(
        _BASE,
        json={"provider": "gitlab", "name": name, "content": _GITLAB_CONTENT},
        headers=_auth(context),
    )


# --- Create ---


def test_create_shared_credential_returns_201():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create a shared credential"):
            response = client.post(
                _BASE,
                json={
                    "provider": "jira",
                    "name": "Production Jira",
                    "content": _JIRA_CONTENT,
                },
                headers=_auth(context),
            )

        with then("it returns 201 with the credential metadata"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            body = response.json()
            assert_that(body["name"], equal_to("Production Jira"))
            assert_that(body["provider"], equal_to("jira"))
            assert_that(body["organization_id"], equal_to(str(context.organization.id)))
            assert_that(body["agent_count"], equal_to(0))
            assert "content" not in body


def test_create_shared_credential_accepts_merkys():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create a shared Merkys credential"):
            response = client.post(
                _BASE,
                json={
                    "provider": "merkys",
                    "name": "Company knowledge",
                    "content": {"base_url": "https://merkys.aai-labs.com", "api_key": "cb_shared-key"},
                },
                headers=_auth(context),
            )

        with then("it is stored without echoing the key"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(response.json()["provider"], equal_to("merkys"))
            assert "cb_shared-key" not in response.text


def test_a_shared_gitlab_credential_is_checked_with_gitlab_before_it_is_saved():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        validator, validators = _validators_answer(
            SecretProvider.GITLAB, IntegrationValidationResult(valid=True, identity="Bot (@bot)")
        )

        with when("I create a shared GitLab credential"), validators:
            response = _create_gitlab(client, context)

        with then("GitLab was asked about the exact token and the credential is saved"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(validator.call_count, equal_to(1))
            assert_that(validator.call_args.args[0].token, equal_to("glpat-shared"))


def test_a_shared_gitlab_credential_gitlab_refuses_is_not_saved():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        _, validators = _validators_answer(
            SecretProvider.GITLAB,
            IntegrationValidationResult(valid=False, error="GitLab must be reachable at a public https address."),
        )

        with when("I create a shared GitLab credential for a private instance"), validators:
            response = _create_gitlab(client, context)
            listed = client.get(_BASE, headers=_auth(context))

        with then("it is refused with GitLab's reason and nothing is stored"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(response.json()["detail"], equal_to("GitLab must be reachable at a public https address."))
            assert_that(listed.json()["total"], equal_to(0))


def test_a_shared_gitlab_credential_is_not_saved_when_gitlab_cannot_be_asked():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        _, validators = _validators_answer(SecretProvider.GITLAB, RuntimeError("boom"))

        with when("the GitLab check raises"), validators:
            response = _create_gitlab(client, context)

        with then("it is refused as retryable without leaking the cause"):
            assert_that(response.status_code, equal_to(status.HTTP_503_SERVICE_UNAVAILABLE))
            assert "boom" not in response.text


def test_new_shared_gitlab_content_is_checked_with_gitlab_before_it_replaces_the_old():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        _, accept = _validators_answer(SecretProvider.GITLAB, IntegrationValidationResult(valid=True, identity="Bot"))
        _, refuse = _validators_answer(
            SecretProvider.GITLAB, IntegrationValidationResult(valid=False, error="Invalid token")
        )
        with accept:
            cred_id = _create_gitlab(client, context).json()["id"]

        with when("I replace the token with one GitLab refuses"), refuse:
            response = client.patch(
                f"{_BASE}/{cred_id}",
                json={"content": {**_GITLAB_CONTENT, "token": "glpat-bad"}},
                headers=_auth(context),
            )

        with then("the update is refused"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(response.json()["detail"], equal_to("Invalid token"))


def test_renaming_a_shared_gitlab_credential_does_not_call_gitlab():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        _, accept = _validators_answer(SecretProvider.GITLAB, IntegrationValidationResult(valid=True, identity="Bot"))
        with accept:
            cred_id = _create_gitlab(client, context).json()["id"]
        validator, validators = _validators_answer(SecretProvider.GITLAB, RuntimeError("must not be called"))

        with when("I only rename it"), validators:
            response = client.patch(f"{_BASE}/{cred_id}", json={"name": "Renamed"}, headers=_auth(context))

        with then("GitLab is not asked"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(validator.called, equal_to(False))


def test_other_shared_providers_are_saved_without_a_live_check():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        validator, validators = _validators_answer(SecretProvider.GITHUB, RuntimeError("must not be called"))

        with when("I create a shared GitHub credential"), validators:
            response = client.post(
                _BASE,
                json={"provider": "github", "name": "GitHub", "content": _GITHUB_CONTENT},
                headers=_auth(context),
            )

        with then("it is saved as before, without asking GitHub"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(validator.called, equal_to(False))


@pytest.mark.parametrize("provider", [SecretProvider.JIRA, SecretProvider.CONFLUENCE])
def test_atlassian_shared_credential_the_provider_refuses_is_not_saved(provider):
    with given(_GIVEN) as context:
        client: TestClient = context.client
        _, validators = _validators_answer(
            provider, IntegrationValidationResult(valid=False, error="Invalid email or API token")
        )

        with when("I create a shared credential the provider refuses"), validators:
            response = client.post(
                _BASE,
                json={"provider": provider.value, "name": "Atlassian", "content": _JIRA_CONTENT},
                headers=_auth(context),
            )

        with then("it is refused with the provider's reason, and nothing is saved"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(response.json()["detail"], equal_to("Invalid email or API token"))
            listed = client.get(_BASE, headers=_auth(context))
            assert_that(listed.json()["total"], equal_to(0))


@pytest.mark.parametrize("provider", [SecretProvider.JIRA, SecretProvider.CONFLUENCE])
def test_updating_an_atlassian_shared_credential_asks_the_provider(provider):
    with given(_GIVEN) as context:
        client: TestClient = context.client
        created = client.post(
            _BASE,
            json={"provider": provider.value, "name": "Atlassian", "content": _JIRA_CONTENT},
            headers=_auth(context),
        )
        assert_that(created.status_code, equal_to(status.HTTP_201_CREATED))
        _, validators = _validators_answer(
            provider, IntegrationValidationResult(valid=False, error="Invalid email or API token")
        )

        with when("I replace its content with one the provider refuses"), validators:
            response = client.patch(
                f"{_BASE}/{created.json()['id']}",
                json={"content": {**_JIRA_CONTENT, "api_token": "another-token"}},
                headers=_auth(context),
            )

        with then("the update is refused with the provider's reason"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(response.json()["detail"], equal_to("Invalid email or API token"))


@pytest.mark.parametrize("on_update", [False, True])
def test_content_a_provider_rule_rejects_is_a_422_not_a_server_error(on_update):
    """A rule raised as a ValueError carries the exception in its context, which cannot be serialized."""
    not_https = {**_GITLAB_CONTENT, "base_url": "http://gitlab.example.com"}
    with given(_GIVEN) as context:
        client: TestClient = context.client
        if on_update:
            created = _create_gitlab(client, context)
            assert_that(created.status_code, equal_to(status.HTTP_201_CREATED))
            response = client.patch(
                f"{_BASE}/{created.json()['id']}", json={"content": not_https}, headers=_auth(context)
            )
        else:
            response = client.post(
                _BASE, json={"provider": "gitlab", "name": "GitLab", "content": not_https}, headers=_auth(context)
            )

        with then("the rule is reported as a validation error"):
            assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_ENTITY))
            assert_that(
                [error["msg"] for error in response.json()["detail"]],
                equal_to(["Value error, base_url must be an https origin such as https://gitlab.example.com"]),
            )


def test_create_shared_credential_rejects_oauth_provider():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I try to create a shared credential for Google Workspace (OAuth provider)"):
            response = client.post(
                _BASE,
                json={
                    "provider": "google_workspace",
                    "name": "Shared Google Workspace",
                    "content": {
                        "email": "alice@example.com",
                        "services": ["gmail"],
                        "scopes": [],
                        "refresh_token": "tok",
                    },
                },
                headers=_auth(context),
            )

        with then("it returns 400"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))


def test_create_shared_credential_rejects_invalid_content():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create a shared credential with invalid content"):
            response = client.post(
                _BASE,
                json={
                    "provider": "jira",
                    "name": "Bad Jira",
                    "content": {"wrong_field": "value"},
                },
                headers=_auth(context),
            )

        with then("it returns 422"):
            assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_ENTITY))


def test_create_shared_credential_rejects_duplicate_name():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create two shared credentials with the same name"):
            client.post(
                _BASE,
                json={
                    "provider": "jira",
                    "name": "Duplicate Name",
                    "content": _JIRA_CONTENT,
                },
                headers=_auth(context),
            )
            response = client.post(
                _BASE,
                json={
                    "provider": "github",
                    "name": "Duplicate Name",
                    "content": _GITHUB_CONTENT,
                },
                headers=_auth(context),
            )

        with then("the second create fails with 409"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))


def test_create_shared_credential_without_auth_returns_401():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create a shared credential without auth"):
            response = client.post(
                _BASE,
                json={
                    "provider": "jira",
                    "name": "No Auth",
                    "content": _JIRA_CONTENT,
                },
            )

        with then("it returns 401"):
            assert_that(response.status_code, equal_to(status.HTTP_401_UNAUTHORIZED))


# --- List ---


def test_list_shared_credentials_returns_200():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create two credentials and list them"):
            client.post(
                _BASE,
                json={
                    "provider": "jira",
                    "name": "Jira Prod",
                    "content": _JIRA_CONTENT,
                },
                headers=_auth(context),
            )
            client.post(
                _BASE,
                json={
                    "provider": "github",
                    "name": "GitHub Prod",
                    "content": _GITHUB_CONTENT,
                },
                headers=_auth(context),
            )
            response = client.get(_BASE, headers=_auth(context))

        with then("both credentials are returned with pagination"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            body = response.json()
            names = [c["name"] for c in body["items"]]
            assert_that(names, has_item("Jira Prod"))
            assert_that(names, has_item("GitHub Prod"))
            assert_that(body["total"], equal_to(2))


def test_list_shared_credentials_search_filter():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create credentials and search by name"):
            client.post(
                _BASE,
                json={
                    "provider": "jira",
                    "name": "Jira Prod",
                    "content": _JIRA_CONTENT,
                },
                headers=_auth(context),
            )
            client.post(
                _BASE,
                json={
                    "provider": "github",
                    "name": "GitHub Prod",
                    "content": _GITHUB_CONTENT,
                },
                headers=_auth(context),
            )
            response = client.get(_BASE, params={"search": "jira"}, headers=_auth(context))

        with then("only matching credentials are returned"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            body = response.json()
            names = [c["name"] for c in body["items"]]
            assert_that(names, has_item("Jira Prod"))
            assert_that(names, not_(has_item("GitHub Prod")))
            assert_that(body["total"], equal_to(1))


def test_list_shared_credentials_provider_filter():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create credentials and filter by provider"):
            client.post(
                _BASE,
                json={
                    "provider": "jira",
                    "name": "Jira Prod",
                    "content": _JIRA_CONTENT,
                },
                headers=_auth(context),
            )
            client.post(
                _BASE,
                json={
                    "provider": "github",
                    "name": "GitHub Prod",
                    "content": _GITHUB_CONTENT,
                },
                headers=_auth(context),
            )
            response = client.get(_BASE, params={"provider": "github"}, headers=_auth(context))

        with then("only matching credentials are returned"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            body = response.json()
            names = [c["name"] for c in body["items"]]
            assert_that(names, has_item("GitHub Prod"))
            assert_that(names, not_(has_item("Jira Prod")))


# --- Get ---


def test_get_shared_credential_returns_200():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create and then get a credential"):
            create_resp = client.post(
                _BASE,
                json={
                    "provider": "jira",
                    "name": "Jira Prod",
                    "content": _JIRA_CONTENT,
                },
                headers=_auth(context),
            )
            cred_id = create_resp.json()["id"]
            response = client.get(f"{_BASE}/{cred_id}", headers=_auth(context))

        with then("it returns 200 with the credential data"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json()["name"], equal_to("Jira Prod"))


def test_get_nonexistent_shared_credential_returns_404():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I get a non-existent credential"):
            from uuid import uuid4

            response = client.get(f"{_BASE}/{uuid4()}", headers=_auth(context))

        with then("it returns 404"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


# --- Update ---


def test_update_shared_credential_name_returns_200():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create and then rename a credential"):
            create_resp = client.post(
                _BASE,
                json={
                    "provider": "jira",
                    "name": "Old Name",
                    "content": _JIRA_CONTENT,
                },
                headers=_auth(context),
            )
            cred_id = create_resp.json()["id"]
            response = client.patch(
                f"{_BASE}/{cred_id}",
                json={"name": "New Name"},
                headers=_auth(context),
            )

        with then("it returns 200 with the updated name"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json()["name"], equal_to("New Name"))


def test_update_shared_credential_content_returns_200():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create and then update content"):
            create_resp = client.post(
                _BASE,
                json={
                    "provider": "jira",
                    "name": "Jira Prod",
                    "content": _JIRA_CONTENT,
                },
                headers=_auth(context),
            )
            cred_id = create_resp.json()["id"]
            response = client.patch(
                f"{_BASE}/{cred_id}",
                json={
                    "content": {
                        "site_url": "https://new.atlassian.net",
                        "email": "new@example.com",
                        "api_token": "new-token",
                    }
                },
                headers=_auth(context),
            )

        with then("it returns 200"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))


# --- Delete ---


def test_delete_shared_credential_returns_204():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create and then delete a credential"):
            create_resp = client.post(
                _BASE,
                json={
                    "provider": "jira",
                    "name": "To Delete",
                    "content": _JIRA_CONTENT,
                },
                headers=_auth(context),
            )
            cred_id = create_resp.json()["id"]
            response = client.delete(f"{_BASE}/{cred_id}", headers=_auth(context))

        with then("it returns 204"):
            assert_that(response.status_code, equal_to(status.HTTP_204_NO_CONTENT))


def test_delete_nonexistent_shared_credential_returns_404():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I delete a non-existent credential"):
            from uuid import uuid4

            response = client.delete(f"{_BASE}/{uuid4()}", headers=_auth(context))

        with then("it returns 404"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


# --- Briefs ---


def test_list_briefs_returns_200():
    with given(_GIVEN) as context:
        client: TestClient = context.client

        with when("I create credentials and list briefs"):
            client.post(
                _BASE,
                json={
                    "provider": "jira",
                    "name": "Jira Prod",
                    "content": _JIRA_CONTENT,
                },
                headers=_auth(context),
            )
            response = client.get(f"{_BASE}/briefs", headers=_auth(context))

        with then("it returns a flat list of briefs"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            body = response.json()
            assert_that(len(body), equal_to(1))
            assert_that(body[0]["name"], equal_to("Jira Prod"))
            assert "agent_count" not in body[0]


# --- Member 403 ---


def _switch_to_member():
    def step(context):
        member_id = uuid7()
        there_is_a_user(
            id=member_id,
            email=f"member-{member_id}@example.com",
            role=OrganizationRole.MEMBER,
            organization_id=context.organization.id,
        )(context)
        there_is_an_access_token_for_user(member_id)(context)

    return step


def _create_credential(client, context) -> str:
    resp = client.post(
        _BASE,
        json={"provider": "jira", "name": "Owner Credential", "content": _JIRA_CONTENT},
        headers=_auth(context),
    )
    return resp.json()["id"]


def test_member_cannot_create_shared_credential():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        _switch_to_member()(context)

        with when("a member tries to create a shared credential"):
            response = client.post(
                _BASE,
                json={"provider": "jira", "name": "Member Cred", "content": _JIRA_CONTENT},
                headers=_auth(context),
            )

        with then("it returns 403"):
            assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_member_cannot_update_shared_credential():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        cred_id = _create_credential(client, context)
        _switch_to_member()(context)

        with when("a member tries to update a shared credential"):
            response = client.patch(
                f"{_BASE}/{cred_id}",
                json={"name": "Renamed"},
                headers=_auth(context),
            )

        with then("it returns 403"):
            assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_member_cannot_delete_shared_credential():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        cred_id = _create_credential(client, context)
        _switch_to_member()(context)

        with when("a member tries to delete a shared credential"):
            response = client.delete(f"{_BASE}/{cred_id}", headers=_auth(context))

        with then("it returns 403"):
            assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_member_cannot_validate_shared_credential():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        cred_id = _create_credential(client, context)
        _switch_to_member()(context)

        with when("a member tries to validate a shared credential"):
            response = client.post(f"{_BASE}/{cred_id}/validate", json={}, headers=_auth(context))

        with then("it returns 403"):
            assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


# --- Cross-org isolation ---


def _setup_org_b(context):
    """Create org B with its own owner, switch auth and URL scope to org B."""
    context.organization = None
    there_is_an_organization_with_user_and_access_token(
        name="Org B",
        email="orgb-owner@example.com",
    )(context)
    assert context.organization is not None
    org_b_id = context.organization.id

    original_request = context.client.request

    def request(method, url, *args, **kwargs):
        if isinstance(url, str):
            url = url.replace("{organization_id}", str(org_b_id))
        return original_request(method, url, *args, **kwargs)

    context.client.request = request


def test_cross_org_get_returns_404():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        cred_id = _create_credential(client, context)

        with when("org B owner tries to get org A's credential"):
            _setup_org_b(context)
            response = client.get(f"{_BASE}/{cred_id}", headers=_auth(context))

        with then("it returns 404"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_cross_org_list_returns_empty():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        _create_credential(client, context)

        with when("org B owner lists shared credentials"):
            _setup_org_b(context)
            response = client.get(_BASE, headers=_auth(context))

        with then("the list is empty"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json()["total"], equal_to(0))


def test_cross_org_briefs_returns_empty():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        _create_credential(client, context)

        with when("org B owner lists briefs"):
            _setup_org_b(context)
            response = client.get(f"{_BASE}/briefs", headers=_auth(context))

        with then("the list is empty"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json(), equal_to([]))


# --- Platform admin without membership ---


def test_platform_admin_without_membership_cannot_manage_shared_credentials():
    with given(_GIVEN) as context:
        client: TestClient = context.client
        cred_id = _create_credential(client, context)

        with when("a platform admin without org membership tries CRUD"):
            saved_org = context.organization
            context.organization = None
            there_is_a_user(
                id=uuid7(),
                email="platform-admin@example.com",
                is_platform_admin=True,
            )(context)
            platform_admin_id = context.user.id
            context.organization = saved_org
            there_is_an_access_token_for_user(platform_admin_id)(context)

            create_resp = client.post(
                _BASE,
                json={"provider": "jira", "name": "PA Cred", "content": _JIRA_CONTENT},
                headers=_auth(context),
            )
            update_resp = client.patch(
                f"{_BASE}/{cred_id}",
                json={"name": "Renamed"},
                headers=_auth(context),
            )
            delete_resp = client.delete(f"{_BASE}/{cred_id}", headers=_auth(context))
            validate_resp = client.post(f"{_BASE}/{cred_id}/validate", json={}, headers=_auth(context))

        with then("all operations return 403"):
            assert_that(create_resp.status_code, equal_to(status.HTTP_403_FORBIDDEN))
            assert_that(update_resp.status_code, equal_to(status.HTTP_403_FORBIDDEN))
            assert_that(delete_resp.status_code, equal_to(status.HTTP_403_FORBIDDEN))
            assert_that(validate_resp.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_shared_credential_name_projection_excludes_other_organizations():
    from api.domains.shared_credentials.repository import SharedCredentialRepository
    from api.tests.steps.agent import there_is_a_shared_credential
    from api.tests.steps.organization import there_is_an_organization

    with given([*_GIVEN, there_is_a_shared_credential()]) as context:
        organization_id = context.organization.id
        visible = context.shared_credential
        there_is_an_organization(name="Other organization")(context)
        there_is_a_shared_credential()(context)
        hidden = context.shared_credential
        repository = context.injector.get(SharedCredentialRepository)

        names = repository.get_names_by_ids_and_org([visible.id, hidden.id], organization_id)

        assert_that(names, equal_to({visible.id: visible.name}))
        assert_that(repository.get_names_by_ids_and_org([], organization_id), equal_to({}))
