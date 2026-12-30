"""The leftover report against the database: which Agents it finds, and how it proves them gone."""

import logging
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

from fastapi import status
from hamcrest import assert_that, calling, contains_inanyorder, contains_string, equal_to, raises
from kubernetes.client.exceptions import ApiException
from pydantic import BaseModel, ConfigDict

from api.domains.agents.leftover_report import LeftoverReportService, ObjectKind, Verdict, main
from api.domains.agents.leftover_repository import AgentLeftoverReportRepository
from api.domains.agents.models import AgentStatus, AgentType
from api.domains.agents.repository import AgentRepository
from api.domains.events.catalog import AGENT_DELETED, AGENT_STARTED
from api.domains.events.models import ActorIdentity, ActorIdentityType, SubjectIdentity, SubjectIdentityType
from api.domains.events.registry import DomainEventDefinition, DomainEventRegistry
from api.domains.events.repository import OutboxMessageRepository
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


def _object(agent_id: UUID, labels: dict[str, str] | None = None, *, deleting: bool = False) -> SimpleNamespace:
    name = f"agent-{agent_id}"
    return SimpleNamespace(
        metadata=SimpleNamespace(
            name=name,
            labels={"app": name, **(labels or {})},
            creation_timestamp=_CREATED,
            deletion_timestamp=datetime.now(UTC) if deleting else None,
        )
    )


def _by_name(*agent_ids: UUID):
    names = {f"agent-{agent_id}" for agent_id in agent_ids}
    return lambda name, namespace: _object(UUID(name.removeprefix("agent-"))).metadata if name in names else None


def _report(context) -> LeftoverReportService:
    return LeftoverReportService(
        context.injector.get(AgentRepository),
        context.injector.get(AgentLeftoverReportRepository),
        context.injector.get(KubernetesClient),
        "agent-farm",
    )


def _cluster_with_nothing_listed(context) -> MagicMock:
    k8s: MagicMock = context.injector.get(KubernetesClient)
    k8s.list_deployments.return_value = k8s.list_services.return_value = k8s.list_pvcs.return_value = []
    k8s.get_config_map_metadata.return_value = k8s.get_secret_metadata.return_value = None
    return k8s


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
            _object(deleted.id, {"agentfarm.io/component": "agent"}),
            _object(uuid4(), {"agentbarn.io/component": "restore-point"}),
            _object(uuid4(), deleting=True),
        ]
        k8s.get_config_map_metadata.side_effect = _by_name(live.id, deleted.id, bot.id)
        k8s.get_secret_metadata.side_effect = _by_name(bot.id)

        with when("the report runs"):
            now = datetime.now(UTC) + _LATER
            report = _report(context).run(now)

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
                equal_to(
                    {ObjectKind.DEPLOYMENT: _CREATED, ObjectKind.VOLUME: _CREATED, ObjectKind.CONFIG_MAP: _CREATED}
                ),
            )
            assert_that(
                list(report.objects[bot.id].created), contains_inanyorder(ObjectKind.CONFIG_MAP, ObjectKind.SECRET)
            )

        with then("a volume the cluster is already removing is counted apart, with no verdict"):
            assert_that(report.being_deleted[ObjectKind.VOLUME], equal_to(1))

        with then("the pass is kept for the health page, every Agent but the live one"):
            kept = context.injector.get(AgentLeftoverReportRepository).latest("agent-farm")
            assert kept is not None
            assert_that(kept.ran_at, equal_to(now))
            assert_that(
                {UUID(entry["agent_id"]): (entry["verdict"], set(entry["kinds"])) for entry in kept.agents},
                equal_to(
                    {
                        deleted.id: ("leftover", {"deployment", "volume", "config_map"}),
                        gone.id: ("leftover", {"service"}),
                        bot.id: ("bot_of_running_parent", {"config_map", "secret"}),
                        unknown: ("no_proof", {"deployment"}),
                    }
                ),
            )

        with then("a live Agent's ConfigMap is never read, and nothing is removed"):
            read = [call.args[0] for call in k8s.get_config_map_metadata.call_args_list]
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
        k8s = _cluster_with_nothing_listed(context)
        k8s.get_config_map_metadata.side_effect = k8s.get_secret_metadata.side_effect = _by_name(bot.id)

        with when("the report runs"):
            report = _report(context).run(datetime.now(UTC) + _LATER)

        with then("the Bot's ConfigMap and Secret are leftovers"):
            assert_that(report.verdicts, equal_to({bot.id: Verdict.LEFTOVER}))


def test_a_bot_deleted_long_ago_is_still_looked_at():
    with given(_GIVEN) as context:
        there_is_an_agent(name="Parent", agent_type=AgentType.HERMES)(context)
        parent = context.agent
        there_is_an_agent(name="Bot", agent_type=AgentType.HERMES, parent_agent_id=parent.id, bot_slot=1)(context)
        bot = context.agent
        there_is_an_agent(name="Old agent")(context)
        old_agent = context.agent
        repository: AgentRepository = context.injector.get(AgentRepository)
        for row in (bot, old_agent):
            row.deleted_at = datetime.now(UTC) - timedelta(days=90)
            repository.save(row)
        k8s = _cluster_with_nothing_listed(context)
        k8s.get_config_map_metadata.side_effect = k8s.get_secret_metadata.side_effect = _by_name(bot.id, old_agent.id)

        with when("the report runs long after both were deleted"):
            report = _report(context).run(datetime.now(UTC) + _LATER)

        with then("the Bot's ConfigMap and Secret are found; the Agent's, past the lookback, are not looked for"):
            assert_that(report.verdicts, equal_to({bot.id: Verdict.LEFTOVER}))
            read = [call.args[0] for call in k8s.get_secret_metadata.call_args_list]
            assert f"agent-{old_agent.id}" not in read


def test_a_refused_read_fails_the_pass():
    with given(_GIVEN) as context:
        there_is_an_agent(name="Deleted", deleted=True)(context)
        k8s = _cluster_with_nothing_listed(context)
        k8s.get_secret_metadata.side_effect = ApiException(status=403)

        with when("the cluster refuses to read a Secret"):
            run = calling(_report(context).run).with_args()

        with then("the pass fails instead of reporting less"):
            assert_that(run, raises(ApiException))


class _AnyPayload(BaseModel):
    model_config = ConfigDict(extra="allow")


def _record(repository: OutboxMessageRepository, event_name: str, subject_id: UUID, occurred_at: datetime) -> None:
    registry = DomainEventRegistry()
    registry.register(
        DomainEventDefinition(event_name=event_name, schema_version=1, payload_model=_AnyPayload, handler_names=())
    )
    organization_id = uuid4()
    repository.create(
        registry.build_event(
            event_name=event_name,
            schema_version=1,
            occurred_at=occurred_at,
            organization_id=organization_id,
            actor=ActorIdentity(type=ActorIdentityType.SYSTEM, id="test"),
            subject=SubjectIdentity(type=SubjectIdentityType.AGENT, id=subject_id, organization_id=organization_id),
            correlation_id=uuid4(),
            payload={},
        ),
        registry,
    )


def test_the_proof_by_event_is_the_first_agent_deleted_of_each_agent():
    with given(_GIVEN) as context:
        repository: OutboxMessageRepository = context.injector.get(OutboxMessageRepository)
        twice, once, never = uuid4(), uuid4(), uuid4()
        first = datetime(2026, 12, 1, tzinfo=UTC)
        _record(repository, AGENT_DELETED, twice, first + timedelta(days=2))
        _record(repository, AGENT_DELETED, twice, first)
        _record(repository, AGENT_DELETED, once, first + timedelta(days=1))
        _record(repository, AGENT_STARTED, never, first)

        with when("the deletion events of three Agents are looked up"):
            found = context.injector.get(AgentRepository).deletion_events([twice, once, never])

        with then("each deleted Agent has its earliest deletion, and one never deleted has none"):
            assert_that(found, equal_to({twice: first, once: first + timedelta(days=1)}))


def test_one_pass_of_the_job_logs_its_summary(caplog):
    with given(_GIVEN) as context:
        _cluster_with_nothing_listed(context)

        with when("the job's entry point runs one pass"):
            with (
                patch("api.core.utils.create_injector", return_value=context.injector),
                caplog.at_level(logging.INFO, logger="api.domains.agents.leftover_report"),
            ):
                main()

        with then("it logs the one summary line"):
            assert_that(caplog.text, contains_string("Leftover report (read only): 0 agents with objects"))
