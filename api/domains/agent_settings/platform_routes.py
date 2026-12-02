from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi_injector import Injected

from api.domains.agent_settings.models import PlatformDefaultModelRead
from api.domains.agent_settings.platform_models import PlatformDefaultModelUpdate
from api.domains.agent_settings.platform_service import PlatformDefaultModelService
from api.domains.auth.models import CurrentUserContext
from api.domains.auth.utils import require_platform_admin
from api.domains.llm_providers.platform_pool import PlatformModelOption

platform_default_model_router = APIRouter(prefix="/platform/settings/default-model", tags=["platform-settings"])


@platform_default_model_router.get("", response_model=PlatformDefaultModelRead)
def read_default_model(
    context: Annotated[CurrentUserContext, Depends(require_platform_admin())],
    service: Annotated[PlatformDefaultModelService, Injected(PlatformDefaultModelService)],
):
    return service.read(context)


@platform_default_model_router.get("/models", response_model=list[PlatformModelOption])
def list_default_models(
    context: Annotated[CurrentUserContext, Depends(require_platform_admin())],
    service: Annotated[PlatformDefaultModelService, Injected(PlatformDefaultModelService)],
):
    return service.models(context)


@platform_default_model_router.put("", response_model=PlatformDefaultModelRead)
def update_default_model(
    data: PlatformDefaultModelUpdate,
    context: Annotated[CurrentUserContext, Depends(require_platform_admin())],
    service: Annotated[PlatformDefaultModelService, Injected(PlatformDefaultModelService)],
):
    return service.update(data, context)
