from datetime import datetime
from threading import Event
from unittest.mock import Mock
from uuid import uuid4

from api.domains.agent_settings.lookup import AgentSettingsLookupService
from api.domains.agents.authorization import AgentAuthorization
from api.domains.agents.models import Agent, AgentStatus
from api.domains.agents.repository import AgentRepository
from api.domains.auth.models import CurrentUserContext
from api.domains.costs.service import CostService
from api.domains.platform_admin.models import resolve_stats_window
from api.domains.rbac.catalog import PermissionKey
from api.domains.rbac.policy import AuthorizationScope
from api.domains.resource_usage.models import ResourceUsageAvailability
from api.domains.resource_usage.repository import ResourceUsageRepository
from api.domains.resource_usage.service import AgentOverviewService
from api.infrastructure.prometheus.client import PrometheusClient, PrometheusError, PrometheusSample


def test_overview_can_return_both_readings_when_prometheus_serves_them_concurrently():
    organization_id = uuid4()
    agent = Agent(name="Alpha", organization_id=organization_id, status=AgentStatus.RUNNING)
    agents = Mock(spec=AgentRepository)
    agents.find_all_active.return_value = ([agent], 1)
    authorization = Mock(spec=AgentAuthorization)
    authorization.require_collection_scope.return_value = AuthorizationScope(organization_id=organization_id)
    authorization.allowed_actions.return_value = {agent.id: [PermissionKey.AGENT_READ, PermissionKey.ACTIVITY_READ]}
    settings = Mock(spec=AgentSettingsLookupService)
    settings.resolve_default_model.return_value = "default-model"
    costs = Mock(spec=CostService)
    costs.spend_for_agents.return_value = {}

    requests_started = Event()

    def query(promql: str, at: datetime) -> list[PrometheusSample]:
        labels = {"app": f"agent-{agent.id}"}
        if '"app", "$1", "pod"' in promql:
            requests_started.set()
            return [PrometheusSample({**labels, "resource": "cpu"}, 0.1)]
        # Model a reading that misses its deadline if the requests read has to wait in line.
        if not requests_started.wait(timeout=2):
            raise PrometheusError("Pod requests did not start before the current readings timed out")
        return [PrometheusSample({**labels, "usage_field": "cpu_cores"}, 0.25)]

    prometheus = Mock(spec=PrometheusClient, is_configured=True)
    prometheus.query.side_effect = query
    service = AgentOverviewService(agents, authorization, settings, costs, ResourceUsageRepository(prometheus))

    overview = service.get_overview(Mock(spec=CurrentUserContext), resolve_stats_window())

    assert overview.resource_usage_availability == ResourceUsageAvailability.AVAILABLE
    snapshot = overview.items[0].resource_usage
    assert snapshot is not None
    assert snapshot.cpu_cores == 0.25
    assert snapshot.cpu_request_cores == 0.1
