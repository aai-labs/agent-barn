from datetime import UTC, datetime

import pytest
from fastapi import status

from api.domains.egress.models import EgressOutcome, EgressRoute
from api.domains.egress.repository import EgressRepository
from api.domains.rbac.catalog import OrganizationRole
from api.domains.users.organization_users.repository import OrganizationUserRepository
from api.tests.core.givenpy import given
from api.tests.core.modules import create_test_client, prepare_api_server, prepare_injector, set_env_variable
from api.tests.steps.agent import (
    TEST_ENCRYPTION_KEY,
    MockK8sModule,
    MockLiteLLMModule,
    there_is_an_agent,
    use_org_for_auth,
)
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.organization import there_is_an_organization_with_user_and_access_token

NETWORK_ACCESS = "/api/v1/organizations/{organization_id}/network-access"
DESTINATIONS = f"{NETWORK_ACCESS}/destinations"


_GIVEN = [
    set_env_variable({"AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY}),
    prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
    prepare_api_server(),
    create_test_client(),
    database_repo_is_ready(),
    database_is_clean(),
    there_is_an_organization_with_user_and_access_token(),
    use_org_for_auth(),
    there_is_an_agent(),
]


def _auth(context) -> dict[str, str]:
    return {"Authorization": f"Bearer {context.access_token}"}


def test_an_owner_turns_watch_on_and_lists_destinations():
    with given(_GIVEN) as context:
        before = context.client.get(NETWORK_ACCESS, headers=_auth(context))
        changed = context.client.put(NETWORK_ACCESS, json={"mode": "WATCH"}, headers=_auth(context))
        context.injector.get(EgressRepository).record_destination(
            context.agent.id,
            context.agent.organization_id,
            "api.github.com",
            route=EgressRoute.PROXY,
            outcome=EgressOutcome.ALLOWED,
            at=datetime.now(UTC),
        )
        listed = context.client.get(DESTINATIONS, headers=_auth(context))

        assert before.json() == {"mode": "OFF", "can_manage": True, "agents_to_restart": []}
        assert changed.json()["mode"] == "WATCH"
        assert context.client.get(NETWORK_ACCESS, headers=_auth(context)).json()["mode"] == "WATCH"
        assert [(item["host"], item["route"], item["connections"]) for item in listed.json()["items"]] == [
            ("api.github.com", "PROXY", 1)
        ]


@pytest.mark.parametrize("body", [{}, {"mode": "ENFORCE"}, {"mode": "WATCH", "agent_id": "x"}])
def test_an_unknown_mode_or_field_is_refused(body):
    with given(_GIVEN) as context:
        response = context.client.put(NETWORK_ACCESS, json=body, headers=_auth(context))

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT


def test_members_and_signed_out_callers_are_refused():
    with given(_GIVEN) as context:
        context.organization_user.role = OrganizationRole.MEMBER
        context.injector.get(OrganizationUserRepository).save(context.organization_user)

        for method, url, body in (
            ("GET", NETWORK_ACCESS, None),
            ("PUT", NETWORK_ACCESS, {"mode": "WATCH"}),
            ("GET", DESTINATIONS, None),
        ):
            member = context.client.request(method, url, json=body, headers=_auth(context))
            signed_out = context.client.request(method, url, json=body)

            assert member.status_code == status.HTTP_403_FORBIDDEN
            assert signed_out.status_code == status.HTTP_401_UNAUTHORIZED
