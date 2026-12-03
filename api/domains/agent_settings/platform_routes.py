from functools import partial
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends
from fastapi_injector import Injected

from api.domains.agent_settings.models import PlatformDefaultModelRead
from api.domains.agent_settings.platform_models import PlatformDefaultModelUpdate
from api.domains.agent_settings.platform_service import PlatformDefaultModelService
from api.domains.agents.model_cutoff import AgentModelCutoffService
from api.domains.auth.models import CurrentUserContext
from api.domains.auth.utils import require_platform_admin
from api.domains.events import resolve_actor_identity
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
    background_tasks: BackgroundTasks,
    context: Annotated[CurrentUserContext, Depends(require_platform_admin())],
    service: Annotated[PlatformDefaultModelService, Injected(PlatformDefaultModelService)],
    cutoff: Annotated[AgentModelCutoffService, Injected(AgentModelCutoffService)],
):
    default_model = service.update(data, context)
    background_tasks.add_task(cutoff.stop_cut_off, None, partial(resolve_actor_identity, context), True)
    return default_model
