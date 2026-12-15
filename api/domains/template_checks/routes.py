from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from fastapi_injector import Injected

from api.domains.auth.models import CurrentUserContext
from api.domains.auth.utils import get_current_user, require_platform_admin
from api.domains.template_checks.models import TemplateCheckRead, TemplateCheckSource, TemplateOwner
from api.domains.template_checks.service import TemplateCheckService

template_checks_router = APIRouter(prefix="/organizations/{organization_id}/templates", tags=["templates"])
platform_template_checks_router = APIRouter(prefix="/platform/templates", tags=["platform-templates"])
agent_template_checks_router = APIRouter(
    prefix="/organizations/{organization_id}/agents/{agent_id}/configuration/draft/check", tags=["agents"]
)


@platform_template_checks_router.get("/{template_key}/check", response_model=TemplateCheckRead)
def read_template_check(
    template_key: str,
    source: Annotated[TemplateCheckSource, Query()],
    _: Annotated[CurrentUserContext, Depends(require_platform_admin())],
    service: Annotated[TemplateCheckService, Injected(TemplateCheckService)],
):
    return service.read(TemplateOwner(None, template_key), source)


@platform_template_checks_router.post(
    "/{template_key}/check", response_model=TemplateCheckRead, status_code=status.HTTP_202_ACCEPTED
)
def start_template_check(
    template_key: str,
    source: Annotated[TemplateCheckSource, Query()],
    _: Annotated[CurrentUserContext, Depends(require_platform_admin())],
    service: Annotated[TemplateCheckService, Injected(TemplateCheckService)],
):
    return service.start(TemplateOwner(None, template_key), source)


@template_checks_router.get("/{template_key}/check", response_model=TemplateCheckRead)
def read_organization_template_check(
    template_key: str,
    source: Annotated[TemplateCheckSource, Query()],
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[TemplateCheckService, Injected(TemplateCheckService)],
):
    return service.read(service.managed_by_organization(template_key, context), source)


@template_checks_router.post(
    "/{template_key}/check", response_model=TemplateCheckRead, status_code=status.HTTP_202_ACCEPTED
)
def start_organization_template_check(
    template_key: str,
    source: Annotated[TemplateCheckSource, Query()],
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[TemplateCheckService, Injected(TemplateCheckService)],
):
    return service.start(service.managed_by_organization(template_key, context), source)


@platform_template_checks_router.post(
    "/{template_key}/check/dismissals/{conflict_id}", status_code=status.HTTP_204_NO_CONTENT
)
def dismiss_template_conflict(
    template_key: str,
    conflict_id: str,
    source: Annotated[TemplateCheckSource, Query()],
    context: Annotated[CurrentUserContext, Depends(require_platform_admin())],
    service: Annotated[TemplateCheckService, Injected(TemplateCheckService)],
):
    service.dismiss(TemplateOwner(None, template_key), source, conflict_id, context)


@template_checks_router.post("/{template_key}/check/dismissals/{conflict_id}", status_code=status.HTTP_204_NO_CONTENT)
def dismiss_organization_template_conflict(
    template_key: str,
    conflict_id: str,
    source: Annotated[TemplateCheckSource, Query()],
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[TemplateCheckService, Injected(TemplateCheckService)],
):
    service.dismiss(service.managed_by_organization(template_key, context), source, conflict_id, context)


@platform_template_checks_router.delete(
    "/{template_key}/check/dismissals/{conflict_id}", status_code=status.HTTP_204_NO_CONTENT
)
def undo_template_conflict_dismissal(
    template_key: str,
    conflict_id: str,
    source: Annotated[TemplateCheckSource, Query()],
    _: Annotated[CurrentUserContext, Depends(require_platform_admin())],
    service: Annotated[TemplateCheckService, Injected(TemplateCheckService)],
):
    service.undo_dismissal(TemplateOwner(None, template_key), source, conflict_id)


@template_checks_router.delete("/{template_key}/check/dismissals/{conflict_id}", status_code=status.HTTP_204_NO_CONTENT)
def undo_organization_template_conflict_dismissal(
    template_key: str,
    conflict_id: str,
    source: Annotated[TemplateCheckSource, Query()],
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[TemplateCheckService, Injected(TemplateCheckService)],
):
    service.undo_dismissal(service.managed_by_organization(template_key, context), source, conflict_id)


@agent_template_checks_router.get("", response_model=TemplateCheckRead)
def read_agent_template_check(
    agent_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[TemplateCheckService, Injected(TemplateCheckService)],
):
    return service.read(service.managed_by_agent(agent_id, context), TemplateCheckSource.DRAFT)


@agent_template_checks_router.post("", response_model=TemplateCheckRead, status_code=status.HTTP_202_ACCEPTED)
def start_agent_template_check(
    agent_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[TemplateCheckService, Injected(TemplateCheckService)],
):
    return service.start(service.managed_by_agent(agent_id, context), TemplateCheckSource.DRAFT)


@agent_template_checks_router.post("/dismissals/{conflict_id}", status_code=status.HTTP_204_NO_CONTENT)
def dismiss_agent_template_conflict(
    agent_id: UUID,
    conflict_id: str,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[TemplateCheckService, Injected(TemplateCheckService)],
):
    service.dismiss(service.managed_by_agent(agent_id, context), TemplateCheckSource.DRAFT, conflict_id, context)


@agent_template_checks_router.delete("/dismissals/{conflict_id}", status_code=status.HTTP_204_NO_CONTENT)
def undo_agent_template_conflict_dismissal(
    agent_id: UUID,
    conflict_id: str,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[TemplateCheckService, Injected(TemplateCheckService)],
):
    service.undo_dismissal(service.managed_by_agent(agent_id, context), TemplateCheckSource.DRAFT, conflict_id)
