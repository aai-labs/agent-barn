from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from fastapi_injector import Injected

from api.domains.auth.models import CurrentUserContext
from api.domains.auth.utils import get_current_user, require_platform_admin
from api.domains.template_checks.models import TemplateCheckRead, TemplateCheckSource
from api.domains.template_checks.service import TemplateCheckService

template_checks_router = APIRouter(prefix="/organizations/{organization_id}/templates", tags=["templates"])
platform_template_checks_router = APIRouter(prefix="/platform/templates", tags=["platform-templates"])


@platform_template_checks_router.get("/{template_key}/check", response_model=TemplateCheckRead)
def read_template_check(
    template_key: str,
    source: Annotated[TemplateCheckSource, Query()],
    _: Annotated[CurrentUserContext, Depends(require_platform_admin())],
    service: Annotated[TemplateCheckService, Injected(TemplateCheckService)],
):
    return service.read(template_key, source)


@platform_template_checks_router.post(
    "/{template_key}/check", response_model=TemplateCheckRead, status_code=status.HTTP_202_ACCEPTED
)
def start_template_check(
    template_key: str,
    source: Annotated[TemplateCheckSource, Query()],
    _: Annotated[CurrentUserContext, Depends(require_platform_admin())],
    service: Annotated[TemplateCheckService, Injected(TemplateCheckService)],
):
    return service.start(template_key, source)


@template_checks_router.get("/{template_key}/check", response_model=TemplateCheckRead)
def read_organization_template_check(
    template_key: str,
    source: Annotated[TemplateCheckSource, Query()],
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[TemplateCheckService, Injected(TemplateCheckService)],
):
    return service.read_for_organization(template_key, source, context)


@template_checks_router.post(
    "/{template_key}/check", response_model=TemplateCheckRead, status_code=status.HTTP_202_ACCEPTED
)
def start_organization_template_check(
    template_key: str,
    source: Annotated[TemplateCheckSource, Query()],
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[TemplateCheckService, Injected(TemplateCheckService)],
):
    return service.start_for_organization(template_key, source, context)
