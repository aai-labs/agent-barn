from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from fastapi_injector import Injected

from api.domains.auth.models import CurrentUserContext
from api.domains.auth.utils import require_platform_viewer
from api.domains.platform_admin.models import StatsWindow, get_stats_window
from api.domains.platform_usage.models import (
    PlatformUsageMonthlyRead,
    PlatformUsageOrganizationDetailRead,
    PlatformUsageRead,
)
from api.domains.platform_usage.service import PlatformUsageService

# Platform Oversight surface readable by Platform Viewers as well as Platform
# Administrators. Read-only: `require_platform_viewer` refuses anything but a read.
platform_usage_router = APIRouter(prefix="/platform/usage", tags=["platform-usage"])


@platform_usage_router.get("", response_model=PlatformUsageRead)
def get_platform_usage(
    _: Annotated[CurrentUserContext, Depends(require_platform_viewer())],
    service: Annotated[PlatformUsageService, Injected(PlatformUsageService)],
    window: Annotated[StatsWindow, Depends(get_stats_window)],
):
    return service.get_usage(window)


@platform_usage_router.get("/monthly", response_model=PlatformUsageMonthlyRead)
def get_platform_monthly_usage(
    _: Annotated[CurrentUserContext, Depends(require_platform_viewer())],
    service: Annotated[PlatformUsageService, Injected(PlatformUsageService)],
):
    return service.get_monthly()


@platform_usage_router.get("/organizations/{organization_id}", response_model=PlatformUsageOrganizationDetailRead)
def get_platform_organization_usage(
    organization_id: UUID,
    _: Annotated[CurrentUserContext, Depends(require_platform_viewer())],
    service: Annotated[PlatformUsageService, Injected(PlatformUsageService)],
    window: Annotated[StatsWindow, Depends(get_stats_window)],
):
    return service.get_organization(organization_id, window)
