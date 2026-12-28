from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi_injector import Injected

from api.domains.auth.models import CurrentUserContext
from api.domains.auth.utils import require_platform_admin
from api.domains.environment_health.models import (
    AgentsHealthRead,
    EnvironmentHealthRead,
    EnvironmentStatusRead,
    StorageHealthRead,
    WorkloadsHealthRead,
)
from api.domains.environment_health.service import EnvironmentHealthService

# Platform Oversight surface: no Active Organization is resolved. Read-only: there is no
# route here that deletes, restarts or changes anything in the cluster.
platform_environment_health_router = APIRouter(
    prefix="/platform/environment-health", tags=["platform-environment-health"]
)


PlatformAdmin = Annotated[CurrentUserContext, Depends(require_platform_admin())]
Service = Annotated[EnvironmentHealthService, Injected(EnvironmentHealthService)]


@platform_environment_health_router.get("", response_model=EnvironmentHealthRead)
def get_environment_health(context: PlatformAdmin, service: Service):
    return service.get_overview()


@platform_environment_health_router.get("/status", response_model=EnvironmentStatusRead)
def get_environment_status(context: PlatformAdmin, service: Service):
    return service.get_status()


@platform_environment_health_router.get("/agents", response_model=AgentsHealthRead)
def get_agents_health(context: PlatformAdmin, service: Service):
    return service.get_agents()


@platform_environment_health_router.get("/workloads", response_model=WorkloadsHealthRead)
def get_workloads_health(context: PlatformAdmin, service: Service):
    return service.get_workloads()


@platform_environment_health_router.get("/storage", response_model=StorageHealthRead)
def get_storage_health(context: PlatformAdmin, service: Service):
    return service.get_storage()
