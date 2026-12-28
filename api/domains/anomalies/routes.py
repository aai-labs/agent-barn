from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from fastapi_injector import Injected

from api.domains.anomalies.models import (
    AgentAnomalyOverrideRead,
    AgentAnomalyOverrideUpdate,
    AgentAnomalyRead,
    AgentNormalBehaviourRead,
    AnomalyAcknowledge,
    AnomalyActivityDetailRead,
    AnomalyDetectionSettingsRead,
    AnomalyDetectionSettingsUpdate,
    AnomalyResolve,
    OrganizationAnomalyRead,
    PlatformAnomalySettingsRead,
    PlatformAnomalySettingsUpdate,
    ReviewStatus,
    SeverityLevel,
)
from api.domains.anomalies.service import AnomalyService
from api.domains.auth.models import CurrentUserContext
from api.domains.auth.utils import get_current_user, require_platform_admin
from api.infrastructure.shared.models import PaginatedItems, Pagination

anomalies_router = APIRouter(prefix="/organizations/{organization_id}", tags=["anomalies"])
platform_anomalies_router = APIRouter(prefix="/platform/settings/anomaly-detection", tags=["platform-settings"])


@platform_anomalies_router.get("", response_model=PlatformAnomalySettingsRead)
def get_platform_anomaly_detection(
    context: Annotated[CurrentUserContext, Depends(require_platform_admin())],
    service: Annotated[AnomalyService, Injected(AnomalyService)],
):
    """Whether anomaly detection is on for the platform."""
    return service.get_platform_settings(context)


@platform_anomalies_router.put("", response_model=PlatformAnomalySettingsRead)
def update_platform_anomaly_detection(
    data: PlatformAnomalySettingsUpdate,
    context: Annotated[CurrentUserContext, Depends(require_platform_admin())],
    service: Annotated[AnomalyService, Injected(AnomalyService)],
):
    """Turn anomaly detection on or off for the platform."""
    return service.update_platform_settings(data, context)


@anomalies_router.get("/anomaly-detection", response_model=AnomalyDetectionSettingsRead)
def get_anomaly_detection(
    organization_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AnomalyService, Injected(AnomalyService)],
):
    """Whether the Organization checks its Agents for unusual activity."""
    return service.get_settings(organization_id, context)


@anomalies_router.put("/anomaly-detection", response_model=AnomalyDetectionSettingsRead)
def update_anomaly_detection(
    organization_id: UUID,
    data: AnomalyDetectionSettingsUpdate,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AnomalyService, Injected(AnomalyService)],
):
    """Turn anomaly detection on or off for the Organization."""
    return service.update_settings(organization_id, data, context)


@anomalies_router.put("/agents/{agent_id}/anomaly-override", response_model=AgentAnomalyOverrideRead)
def set_anomaly_override(
    agent_id: UUID,
    data: AgentAnomalyOverrideUpdate,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AnomalyService, Injected(AnomalyService)],
):
    """Replace the Agent's sensitivity and hard caps."""
    return service.set_override(agent_id, data, context)


@anomalies_router.get("/agents/{agent_id}/anomalies", response_model=PaginatedItems[AgentAnomalyRead])
def list_anomalies(
    agent_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AnomalyService, Injected(AnomalyService)],
    status: Annotated[list[ReviewStatus] | None, Query()] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
):
    """What was unusual about the Agent's activity, most recent first; `status` may repeat."""
    return service.list_anomalies(agent_id, context, Pagination(page=page, size=page_size), statuses=status or ())


@anomalies_router.get("/anomalies", response_model=PaginatedItems[OrganizationAnomalyRead])
def list_organization_anomalies(
    organization_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AnomalyService, Injected(AnomalyService)],
    agent_id: UUID | None = None,
    status: Annotated[list[ReviewStatus] | None, Query()] = None,
    severity: SeverityLevel | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
):
    """Every Agent's flagged activity, most recent first; `status` may repeat."""
    return service.list_organization_anomalies(
        organization_id,
        context,
        Pagination(page=page, size=page_size),
        agent_id=agent_id,
        statuses=status or (),
        severity=severity,
    )


@anomalies_router.get("/agents/{agent_id}/anomalies/{anomaly_id}/activity", response_model=AnomalyActivityDetailRead)
def get_anomaly_activity(
    agent_id: UUID,
    anomaly_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AnomalyService, Injected(AnomalyService)],
):
    """The tool call or message the flagged activity was, in full, and what came before it."""
    return service.activity_detail(agent_id, anomaly_id, context)


@anomalies_router.post("/agents/{agent_id}/anomalies/{anomaly_id}/acknowledge", response_model=AgentAnomalyRead)
def acknowledge_anomaly(
    agent_id: UUID,
    anomaly_id: UUID,
    data: AnomalyAcknowledge,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AnomalyService, Injected(AnomalyService)],
):
    """Say someone is looking at the flagged activity, with an optional note."""
    return service.acknowledge(agent_id, anomaly_id, data, context)


@anomalies_router.post("/agents/{agent_id}/anomalies/{anomaly_id}/resolve", response_model=AgentAnomalyRead)
def resolve_anomaly(
    agent_id: UUID,
    anomaly_id: UUID,
    data: AnomalyResolve,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AnomalyService, Injected(AnomalyService)],
):
    """Close the flagged activity as expected or a problem, with an optional note."""
    return service.resolve(agent_id, anomaly_id, data, context)


@anomalies_router.post("/agents/{agent_id}/quarantine/release", status_code=status.HTTP_204_NO_CONTENT)
def release_quarantine(
    agent_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AnomalyService, Injected(AnomalyService)],
):
    """Let an Agent stopped for critical unusual activity start again, once that activity is
    resolved. It stays stopped until someone starts it."""
    service.release_quarantine(agent_id, context)


@anomalies_router.get("/agents/{agent_id}/normal-behaviour", response_model=AgentNormalBehaviourRead)
def get_normal_behaviour(
    agent_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AnomalyService, Injected(AnomalyService)],
):
    """The Agent's learned normal, what it used in its baseline window, and its override."""
    return service.normal_behaviour(agent_id, context)
