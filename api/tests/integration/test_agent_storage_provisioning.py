"""Integration tests for an Agent's volume taking its Agent Storage Size (AF-488).

- A new volume asks for the size the Agent gets: its chosen one, else the default.
- An existing volume smaller than that is enlarged at the next start. Where the storage
  refuses, the Agent starts anyway on the volume it has.
- A volume never shrinks: one larger than the size is left as it is.
- Each start records what the volume asks for, which is what the growth rule reads.
"""

from uuid import UUID

import pytest
from fastapi import status
from hamcrest import assert_that, equal_to, has_entries
from kubernetes.client import V1ObjectMeta, V1PersistentVolumeClaim, V1PersistentVolumeClaimSpec, V1ResourceRequirements
from kubernetes.client.exceptions import ApiException
from urllib3 import HTTPConnectionPool
from urllib3.exceptions import MaxRetryError, ReadTimeoutError

from api.domains.agent_storage_sizes.models import GIB, AgentStorageSize
from api.domains.agents.models import Agent, AgentStatus, AgentType
from api.infrastructure.kubernetes.client import KubernetesClient
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.tests.core.givenpy import given, then, when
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
from api.tests.steps.template import there_is_a_template

_AGENTS = "/api/v1/organizations/{organization_id}/agents"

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
    there_is_an_organization_with_user_and_access_token(email="storage-provisioning@example.com"),
    use_org_for_auth(),
    there_is_a_template(),
]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _delegate(context) -> PostgresRepositoryDelegate:
    return context.injector.get(PostgresRepositoryDelegate)


def _k8s(context):
    return context.injector.get(KubernetesClient)


def _put_on(context, gibibytes: int) -> AgentStorageSize:
    """A storage size of this many GiB, stored as the Agent's choice."""
    size = AgentStorageSize(name=f"{gibibytes} GiB", storage_bytes=gibibytes * GIB, sort_order=gibibytes)
    _delegate(context).save(size)
    agent = _stored_agent(context)
    agent.agent_storage_size_id = size.id
    _delegate(context).save(agent)
    return size


def _existing_volume(context, quantity: str) -> None:
    """The Agent already has a volume asking for `quantity`, which a create returns."""
    claim = V1PersistentVolumeClaim(
        metadata=V1ObjectMeta(name=f"agent-{context.agent.id}"),
        spec=V1PersistentVolumeClaimSpec(resources=V1ResourceRequirements(requests={"storage": quantity})),
    )
    _k8s(context).create_pvc.side_effect = lambda namespace, manifest: claim


def _start(context):
    url = f"{_AGENTS}/{context.agent.id}/start"
    return context.client.post(url, headers=_auth(context.access_token))


def _stored_agent(context, agent_id: UUID | None = None) -> Agent:
    agent = _delegate(context).find_by_id(Agent, agent_id or context.agent.id)
    assert agent is not None
    return agent


def _requested(context) -> dict:
    return _k8s(context).create_pvc.call_args.args[1].spec.resources.requests


@pytest.mark.parametrize("agent_type", [AgentType.OPENCLAW, AgentType.HERMES])
def test_a_new_volume_asks_for_the_agents_storage_size(agent_type):
    with given([*_GIVEN, there_is_an_agent(agent_type=agent_type)]) as context:
        _put_on(context, 20)

        with when("the Agent starts for the first time"):
            response = _start(context)

        with then("its volume asks for 20Gi, and the Agent records it"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(_requested(context), equal_to({"storage": "20Gi"}))
            assert_that(_stored_agent(context).provisioned_storage_bytes, equal_to(20 * GIB))
            read = context.client.get(f"{_AGENTS}/{context.agent.id}", headers=_auth(context.access_token)).json()
            assert_that(read, has_entries(provisioned_storage_bytes=20 * GIB))
            _k8s(context).resize_pvc.assert_not_called()


def test_an_agent_that_never_chose_gets_the_default():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        _start(context)

        assert_that(_requested(context), equal_to({"storage": "1Gi"}))
        assert_that(_stored_agent(context).provisioned_storage_bytes, equal_to(1 * GIB))


def test_a_smaller_existing_volume_is_enlarged_at_the_next_start():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        _put_on(context, 20)
        _existing_volume(context, "1Gi")

        with when("the Agent starts on a volume made before it was given 20 GiB"):
            response = _start(context)

        with then("the volume is enlarged to 20Gi and the Agent records it"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            _k8s(context).resize_pvc.assert_called_once_with(f"agent-{context.agent.id}", "agent-farm", "20Gi")
            assert_that(_stored_agent(context).provisioned_storage_bytes, equal_to(20 * GIB))


@pytest.mark.parametrize(
    "failure",
    [
        ApiException(status=403, reason="Forbidden"),
        ReadTimeoutError(pool=HTTPConnectionPool("kubernetes"), url="/pvc", message="Read timed out."),
        MaxRetryError(pool=HTTPConnectionPool("kubernetes"), url="/pvc"),
    ],
    ids=["refused", "timed-out", "unreachable"],
)
def test_storage_that_cannot_grow_keeps_the_volume_and_the_agent_still_starts(failure):
    with given([*_GIVEN, there_is_an_agent()]) as context:
        _put_on(context, 20)
        _existing_volume(context, "1Gi")
        _k8s(context).resize_pvc.side_effect = failure

        with when("the Agent starts and its volume cannot be enlarged"):
            response = _start(context)

        with then("it runs on the volume it has, which is what it records"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(_stored_agent(context).status, equal_to(AgentStatus.RUNNING))
            assert_that(_stored_agent(context).provisioned_storage_bytes, equal_to(1 * GIB))


def test_a_larger_existing_volume_is_never_shrunk():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        _existing_volume(context, "50Gi")

        with when("the Agent, on the 1 GiB default, starts on a 50 GiB volume"):
            _start(context)

        with then("the volume is left as it is, and the Agent records its real size"):
            _k8s(context).resize_pvc.assert_not_called()
            assert_that(_stored_agent(context).provisioned_storage_bytes, equal_to(50 * GIB))


def test_a_volume_whose_size_cannot_be_read_is_left_alone():
    with given([*_GIVEN, there_is_an_agent()]) as context:
        _put_on(context, 20)
        _k8s(context).create_pvc.side_effect = lambda namespace, manifest: V1PersistentVolumeClaim()

        response = _start(context)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        _k8s(context).resize_pvc.assert_not_called()
        assert_that(_stored_agent(context).provisioned_storage_bytes, equal_to(None))
