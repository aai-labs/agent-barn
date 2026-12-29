"""The leftover report against the database: which Agents it finds, and how it proves them gone."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import UUID, uuid4

from fastapi import status
from hamcrest import assert_that, contains_inanyorder, equal_to, has_entries

from api.domains.agents.leftover_report import LeftoverReportService, ObjectKind, Verdict
from api.domains.agents.models import AgentStatus, AgentType
from api.domains.agents.repository import AgentRepository
from api.infrastructure.kubernetes.client import KubernetesClient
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

_BASE = "/api/v1/organizations/{organization_id}/agents"
_GIVEN = [
    set_env_variable(
        {
            "AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY,
            "LITELLM_BASE_URL": "http://litellm:4000",
            "LITELLM_SECRET_NAME": "litellm",
            "AGENT_DEFAULT_MODEL": "litellm/openrouter/gpt-5-mini",
            "AGENT_LITELLM_BASE_URL": "http://litellm:4000",
            "API_EXTERNAL_URL": "https://api.test.com",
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
# The pass runs as if an hour later, so the deletions the test makes are old enough to count.
_LATER = timedelta(hours=1)
_CREATED = datetime.now(UTC) - timedelta(hours=2)


def _object(agent_id: UUID, **labels: str) -> SimpleNamespace:
    name = f"agent-{agent_id}"
    return SimpleNamespace(
        metadata=SimpleNamespace(name=name, labels={"app": name, **labels}, creation_timestamp=_CREATED)
    )


def _by_name(*agent_ids: UUID):
    names = {f"agent-{agent_id}" for agent_id in agent_ids}
    return lambda name, namespace: _object(UUID(name.removeprefix("agent-"))) if name in names else None


def _delete(context, agent_id: UUID) -> None:
    response = context.client.delete(f"{_BASE}/{agent_id}", headers={"Authorization": f"Bearer {context.access_token}"})
    assert response.status_code == status.HTTP_204_NO_CONTENT


def test_the_report_proves_each_agent_gone_by_its_row_or_its_deletion_event():
    with given(_GIVEN) as context:
        there_is_an_agent(name="Live", status=AgentStatus.RUNNING)(context)
        live = context.agent
        there_is_an_agent(name="Deleted")(context)
        deleted = context.agent
        there_is_an_agent(name="Gone")(context)
        gone = context.agent
        there_is_an_agent(name="Parent", agent_type=AgentType.HERMES, status=AgentStatus.RUNNING)(context)
        parent = context.agent
        there_is_an_agent(name="Bot", agent_type=AgentType.HERMES, parent_agent_id=parent.id, bot_slot=1)(context)
        bot = context.agent
        unknown = uuid4()
        repository: AgentRepository = context.injector.get(AgentRepository)
        _delete(context, deleted.id)
        _delete(context, gone.id)
        repository.hard_delete(gone.id)
        bot.deleted_at = datetime.now(UTC)
        repository.save(bot)
        k8s: MagicMock = context.injector.get(KubernetesClient)
        k8s.reset_mock()
        k8s.list_deployments.return_value = [_object(live.id), _object(deleted.id), _object(unknown)]
        k8s.list_services.return_value = [_object(gone.id)]
        k8s.list_pvcs.return_value = [
            _object(deleted.id, **{"agentfarm.io/component": "agent"}),
            _object(uuid4(), **{"agentbarn.io/component": "restore-point"}),
        ]
        k8s.get_config_map.side_effect = _by_name(live.id, deleted.id, bot.id)
        k8s.get_secret.side_effect = _by_name(bot.id)

        with when("the report runs"):
            report = context.injector.get(LeftoverReportService).run(datetime.now(UTC) + _LATER)

        with then("each Agent with objects has its verdict, and a restore point's volume is not one"):
            assert_that(
                report.verdicts,
                equal_to(
                    {
                        live.id: Verdict.LIVE,
                        deleted.id: Verdict.LEFTOVER,
                        gone.id: Verdict.LEFTOVER,
                        bot.id: Verdict.BOT_OF_RUNNING_PARENT,
                        unknown: Verdict.NO_PROOF,
                    }
                ),
            )
            assert_that(
                report.objects[deleted.id].created,
                has_entries({ObjectKind.DEPLOYMENT: _CREATED, ObjectKind.VOLUME: _CREATED}),
            )
            assert_that(
                list(report.objects[bot.id].created), contains_inanyorder(ObjectKind.CONFIG_MAP, ObjectKind.SECRET)
            )

        with then("a live Agent's ConfigMap is never read, and nothing is removed"):
            read = [call.args[0] for call in k8s.get_config_map.call_args_list]
            assert f"agent-{live.id}" not in read
            assert_that(
                [name for name, _, _ in k8s.mock_calls if name.startswith(("delete", "patch", "create"))],
                equal_to([]),
            )


def test_a_deleted_bot_of_a_stopped_parent_is_a_leftover():
    with given(_GIVEN) as context:
        there_is_an_agent(name="Parent", agent_type=AgentType.HERMES)(context)
        parent = context.agent
        there_is_an_agent(name="Bot", agent_type=AgentType.HERMES, parent_agent_id=parent.id, bot_slot=1, deleted=True)(
            context
        )
        bot = context.agent
        k8s: MagicMock = context.injector.get(KubernetesClient)
        k8s.list_deployments.return_value = k8s.list_services.return_value = k8s.list_pvcs.return_value = []
        k8s.get_config_map.side_effect = k8s.get_secret.side_effect = _by_name(bot.id)

        with when("the report runs"):
            report = context.injector.get(LeftoverReportService).run(datetime.now(UTC) + _LATER)

        with then("the Bot's ConfigMap and Secret are leftovers"):
            assert_that(report.verdicts, equal_to({bot.id: Verdict.LEFTOVER}))
