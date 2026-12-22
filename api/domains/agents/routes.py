from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Body, Depends, Query, Response, status
from fastapi.responses import StreamingResponse
from fastapi_injector import Injected

from api.domains.agent_sizes.models import AgentSizeChoice
from api.domains.agent_storage_sizes.models import AgentStorageSizeChoice
from api.domains.agents.access_service import AgentAccessService
from api.domains.agents.browser import AgentBrowserChoice
from api.domains.agents.command_approvals import (
    AgentCommandApprovalRevoke,
    AgentCommandApprovalService,
    AgentCommandApprovalsRead,
)
from api.domains.agents.idle_autostop import AgentIdleAutostopRead, IdleAutostopService
from api.domains.agents.listen_in_tools import AgentListenInToolsChoice
from api.domains.agents.llm_budget import AgentLlmBudgetService
from api.domains.agents.log_stream import log_stream_events
from api.domains.agents.models import (
    AgentAccessRoleRead,
    AgentAccessSettingsRead,
    AgentAccessSettingsUpdate,
    AgentConfigurationRead,
    AgentCreate,
    AgentFilter,
    AgentHealthItemRead,
    AgentHealthRead,
    AgentLlmBudgetListItem,
    AgentLlmBudgetRead,
    AgentLlmBudgetUpdate,
    AgentLogHistoryRead,
    AgentLogsRead,
    AgentManagedUpdateRequest,
    AgentNameSuggestionRead,
    AgentRead,
    AgentRuntimeDiagnosticsRead,
    AgentSummaryRead,
    AgentTemplateOverrideDraftRead,
    AgentTemplateOverrideDraftUpdate,
    AgentTemplateOverridePublish,
    AgentTemplateOverrideVersionRead,
    AgentTemplateSelection,
    AgentUpdate,
    BotCreate,
    IntegrationIsolationUpdate,
    SecretProvider,
    get_agent_filter,
)
from api.domains.agents.service import AgentService
from api.domains.agents.storage_move import StorageMoveService
from api.domains.artifacts.provisioning import ArtifactBucketProvisioner
from api.domains.auth.models import CurrentUserContext
from api.domains.auth.utils import get_current_user
from api.domains.custom_api.service import CustomApiService
from api.domains.integrations.service import IntegrationIsolationService
from api.domains.templates.models import TemplateRead
from api.infrastructure.shared.models import PaginatedItems, Pagination

agents_router = APIRouter(prefix="/organizations/{organization_id}/agents", tags=["agents"])


@agents_router.put("/{agent_id}/integrations/{provider}/isolation", response_model=AgentRead)
def apply_integration_isolation(
    agent_id: UUID,
    provider: SecretProvider,
    data: IntegrationIsolationUpdate,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[IntegrationIsolationService, Injected(IntegrationIsolationService)],
) -> AgentRead:
    return service.apply(agent_id, provider, data, context)


@agents_router.post("", response_model=AgentRead, status_code=status.HTTP_201_CREATED)
def create_agent(
    data: AgentCreate,
    background_tasks: BackgroundTasks,
    storage: Annotated[ArtifactBucketProvisioner, Injected(ArtifactBucketProvisioner)],
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentService, Injected(AgentService)],
):
    agent = service.create_agent(data, context)
    background_tasks.add_task(storage.process_agent, agent.id, agent.organization_id)
    return agent


@agents_router.get("", response_model=PaginatedItems[AgentRead])
def list_agents(
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentService, Injected(AgentService)],
    agent_filter: Annotated[AgentFilter, Depends(get_agent_filter)],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1)] = 15,
):
    return service.list_agents(
        agent_filter=agent_filter,
        pagination=Pagination(page=page, size=page_size),
        context=context,
    )


@agents_router.get("/summaries", response_model=PaginatedItems[AgentSummaryRead])
def list_agent_summaries(
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentService, Injected(AgentService)],
    agent_filter: Annotated[AgentFilter, Depends(get_agent_filter)],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1)] = 15,
):
    """The Agents list with only what list screens show: identity, status, models,
    creator, activity and the viewer's permissions. Fetch a single Agent for the rest.
    Declared before the `/{agent_id}` routes so the path is never read as an Agent id."""
    return service.list_agent_summaries(
        agent_filter=agent_filter,
        pagination=Pagination(page=page, size=page_size),
        context=context,
    )


@agents_router.get("/name-suggestion", response_model=AgentNameSuggestionRead)
def suggest_agent_name(
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentService, Injected(AgentService)],
) -> AgentNameSuggestionRead:
    return service.suggest_agent_name(context)


@agents_router.get("/models")
def list_models(
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentService, Injected(AgentService)],
    catalog: Annotated[bool, Query()] = False,
):
    return service.list_models(context, catalog=catalog)


@agents_router.get("/llm-budgets", response_model=list[AgentLlmBudgetListItem])
def list_agent_llm_budgets(
    organization_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentLlmBudgetService, Injected(AgentLlmBudgetService)],
):
    """Every Agent's spend limit and where it comes from. Declared before the
    `/{agent_id}` routes so the path is never read as an Agent id."""
    return service.list_llm_budgets(organization_id, context)


@agents_router.get("/health", response_model=list[AgentHealthItemRead])
def get_agents_health(
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentService, Injected(AgentService)],
    agent_ids: Annotated[list[UUID], Query(min_length=1, max_length=100)],
):
    """The health of the Agents a list page shows, in one request instead of one per Agent.

    Pass each Agent as its own ``agent_ids`` parameter, at most 100 (a page of the Team or
    Usage list). Agents the viewer may not read activity for, and Agents that are not
    running, are left out.
    """
    return service.agents_health(agent_ids, context)


@agents_router.get("/share-roles", response_model=list[AgentAccessRoleRead])
def list_agent_share_roles(
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentAccessService, Injected(AgentAccessService)],
):
    return service.list_roles(context)


@agents_router.get("/{agent_id}/share", response_model=AgentAccessSettingsRead)
def get_agent_share_settings(
    agent_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentAccessService, Injected(AgentAccessService)],
):
    return service.get_access_settings(agent_id, context)


@agents_router.put("/{agent_id}/share", response_model=AgentAccessSettingsRead)
def replace_agent_share_settings(
    agent_id: UUID,
    data: AgentAccessSettingsUpdate,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentAccessService, Injected(AgentAccessService)],
):
    return service.replace_access_settings(agent_id, data, context)


@agents_router.get("/{agent_id}/logs/stream")
def stream_agent_logs(
    agent_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentService, Injected(AgentService)],
    tail_lines: Annotated[int, Query(ge=0, le=1000)] = 0,
):
    lines = service.stream_agent_logs(agent_id, context, tail_lines=tail_lines)
    return StreamingResponse(
        log_stream_events(lines),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@agents_router.get("/{agent_id}/logs/history", response_model=AgentLogHistoryRead)
def get_agent_log_history(
    agent_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentService, Injected(AgentService)],
    snapshot_id: Annotated[UUID | None, Query()] = None,
):
    return service.get_log_history(agent_id, context, snapshot_id=snapshot_id)


@agents_router.get("/{agent_id}/logs", response_model=AgentLogsRead)
def get_agent_logs(
    agent_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentService, Injected(AgentService)],
    tail_lines: Annotated[int, Query(ge=1, le=10000)] = 100,
):
    return service.get_agent_logs(agent_id, context, tail_lines=tail_lines)


@agents_router.get("/{agent_id}", response_model=AgentRead)
def get_agent(
    agent_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentService, Injected(AgentService)],
):
    return service.get_agent(agent_id, context)


@agents_router.post("/{agent_id}/bots", response_model=AgentRead, status_code=status.HTTP_201_CREATED)
def create_agent_bot(
    agent_id: UUID,
    data: BotCreate,
    background_tasks: BackgroundTasks,
    storage: Annotated[ArtifactBucketProvisioner, Injected(ArtifactBucketProvisioner)],
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentService, Injected(AgentService)],
):
    bot = service.create_bot(agent_id, data, context)
    background_tasks.add_task(storage.process_agent, bot.id, bot.organization_id)
    return bot


@agents_router.get("/{agent_id}/bots", response_model=list[AgentRead])
def list_agent_bots(
    agent_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentService, Injected(AgentService)],
):
    return service.list_bots(agent_id, context)


@agents_router.get("/{agent_id}/llm-budget", response_model=AgentLlmBudgetRead)
def get_agent_llm_budget(
    agent_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentLlmBudgetService, Injected(AgentLlmBudgetService)],
):
    """The Agent's spend limit and its spend against it."""
    return service.get_llm_budget(agent_id, context)


@agents_router.put("/{agent_id}/llm-budget", response_model=AgentLlmBudgetRead)
def set_agent_llm_budget(
    agent_id: UUID,
    budget: AgentLlmBudgetUpdate,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentLlmBudgetService, Injected(AgentLlmBudgetService)],
):
    """Set the Agent's own spend limit, or clear it to follow the default."""
    return service.set_llm_budget(agent_id, budget.budget_usd, context)


@agents_router.put("/{agent_id}/agent-size", response_model=AgentRead)
def set_agent_size(
    agent_id: UUID,
    choice: AgentSizeChoice,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentService, Injected(AgentService)],
):
    """Choose the size the Agent starts on next, or null to follow the platform default.

    Separate from the Agent update so it is accepted while the Agent runs; the change
    applies at the next start, and `pending_size` says so until then.
    """
    return service.set_agent_size(agent_id, choice.agent_size_id, context)


@agents_router.put("/{agent_id}/browser", response_model=AgentRead)
def set_agent_browser(
    agent_id: UUID,
    choice: AgentBrowserChoice,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentService, Injected(AgentService)],
):
    """Turn Browser on or off for the Agent's next start.

    Accepted while the Agent runs; `pending_browser` says a restart is needed. Turning it on
    needs a size with at least 2 GiB of memory and, for an OpenClaw Agent, at least 2 GiB of
    storage (409 otherwise).
    """
    return service.set_agent_browser(agent_id, choice.enabled, context)


@agents_router.put("/{agent_id}/listen-in-tools", response_model=AgentRead)
def set_agent_listen_in_tools(
    agent_id: UUID,
    choice: AgentListenInToolsChoice,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentService, Injected(AgentService)],
):
    """Set the tools the Agent may use on listen-in turns, from its next start.

    `allowed_tools: null` allows all of its tools; a list allows only those, plus the tool the
    Agent posts with. Accepted while the Agent runs; `pending_listen_in_tools` says a restart is
    needed. Organization Owners and Admins only (`agent.listen_in.manage`); refused for a Bot.
    """
    return service.set_listen_in_tools(agent_id, choice.allowed_tools, context)


@agents_router.put(
    "/{agent_id}/agent-storage-size",
    response_model=AgentRead,
    responses={status.HTTP_202_ACCEPTED: {"model": AgentRead, "description": "The Agent's files are being moved."}},
)
def set_agent_storage_size(
    agent_id: UUID,
    choice: AgentStorageSizeChoice,
    response: Response,
    background_tasks: BackgroundTasks,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentService, Injected(AgentService)],
    storage_moves: Annotated[StorageMoveService, Injected(StorageMoveService)],
):
    """Choose the storage size the Agent gets, or null to follow the platform default.

    A size smaller than the Agent's volume moves its files to a new volume, stopping the Agent
    while they move. Without `move_data` that is refused (409, code STORAGE_MOVE_REQUIRED, with
    what the volume holds and what the files last took); with it the move is scheduled (202)
    and `storage_move` follows it.
    """
    moves: list[bool] = []

    def schedule(*args) -> None:
        moves.append(True)
        background_tasks.add_task(storage_moves.run, *args)

    read = service.set_agent_storage_size(
        agent_id, choice.agent_storage_size_id, context, move_data=choice.move_data, schedule_move=schedule
    )
    if moves:
        response.status_code = status.HTTP_202_ACCEPTED
    return read


@agents_router.post("/{agent_id}/storage-move/finish", response_model=AgentRead, status_code=status.HTTP_202_ACCEPTED)
def finish_storage_move(
    agent_id: UUID,
    background_tasks: BackgroundTasks,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentService, Injected(AgentService)],
    storage_moves: Annotated[StorageMoveService, Injected(StorageMoveService)],
):
    """Carry an interrupted storage move on from where it stopped. 409 when none is interrupted."""
    return service.finish_storage_move(
        agent_id, context, lambda *args: background_tasks.add_task(storage_moves.run, *args)
    )


@agents_router.get("/{agent_id}/configuration", response_model=AgentConfigurationRead)
def get_agent_configuration(
    agent_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentService, Injected(AgentService)],
):
    return service.get_agent_configuration(agent_id, context)


@agents_router.post(
    "/{agent_id}/configuration/draft",
    response_model=AgentTemplateOverrideDraftRead,
    status_code=status.HTTP_201_CREATED,
)
def start_agent_override_draft(
    agent_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentService, Injected(AgentService)],
):
    return service.start_agent_override_draft(agent_id, context)


@agents_router.patch(
    "/{agent_id}/configuration/draft",
    response_model=AgentTemplateOverrideDraftRead,
)
def update_agent_override_draft(
    agent_id: UUID,
    data: AgentTemplateOverrideDraftUpdate,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentService, Injected(AgentService)],
):
    return service.update_agent_override_draft(agent_id, data, context)


@agents_router.post(
    "/{agent_id}/configuration/draft/publish",
    response_model=AgentTemplateOverrideVersionRead,
    status_code=status.HTTP_201_CREATED,
)
def publish_agent_override(
    agent_id: UUID,
    data: AgentTemplateOverridePublish,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentService, Injected(AgentService)],
):
    return service.publish_agent_override(agent_id, data, context)


@agents_router.post("/{agent_id}/configuration/select", response_model=AgentRead)
def select_agent_template(
    agent_id: UUID,
    data: AgentTemplateSelection,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentService, Injected(AgentService)],
):
    return service.select_agent_template(agent_id, data, context)


@agents_router.get("/{agent_id}/template/{version}", response_model=TemplateRead)
def get_agent_template(
    agent_id: UUID,
    version: int,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentService, Injected(AgentService)],
):
    return service.get_agent_template(agent_id, version, context)


@agents_router.patch("/{agent_id}", response_model=AgentRead)
def update_agent(
    agent_id: UUID,
    data: AgentUpdate,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentService, Injected(AgentService)],
    custom_api: Annotated[CustomApiService, Injected(CustomApiService)],
):
    return service.update_agent(agent_id, data, context, custom_api=custom_api)


@agents_router.delete("/{agent_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_agent(
    agent_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentService, Injected(AgentService)],
):
    service.delete_agent(agent_id, context)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@agents_router.post("/{agent_id}/start", response_model=AgentRead)
def start_agent(
    agent_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentService, Injected(AgentService)],
):
    return service.start_agent(agent_id, context)


@agents_router.post("/{agent_id}/stop", response_model=AgentRead)
def stop_agent(
    agent_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentService, Injected(AgentService)],
):
    return service.stop_agent(agent_id, context)


@agents_router.post(
    "/{agent_id}/managed-update",
    response_model=AgentRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def managed_update(
    agent_id: UUID,
    background_tasks: BackgroundTasks,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentService, Injected(AgentService)],
    # Optional: a bare POST still means "take the backup, and stop if it fails".
    payload: Annotated[AgentManagedUpdateRequest | None, Body()] = None,
):
    """Stop, capture, start on the new image, roll back if it never comes up.

    The orchestration is scheduled, not awaited: the 202 means "accepted",
    and the Agent's own status plus its restore points tell the story.
    """
    skip_backup = payload.skip_backup if payload else False
    return service.managed_update(agent_id, context, background_tasks.add_task, skip_backup=skip_backup)


@agents_router.get("/{agent_id}/diagnostics", response_model=AgentRuntimeDiagnosticsRead)
def get_runtime_diagnostics(
    agent_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentService, Injected(AgentService)],
):
    return service.get_runtime_diagnostics(agent_id, context)


@agents_router.get("/{agent_id}/healthz", response_model=AgentHealthRead)
def get_agent_healthz(
    agent_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentService, Injected(AgentService)],
):
    return service.get_agent_health(agent_id, context)


@agents_router.get("/{agent_id}/idle-autostop", response_model=AgentIdleAutostopRead)
def get_agent_idle_autostop(
    agent_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[IdleAutostopService, Injected(IdleAutostopService)],
):
    """When the Agent would be stopped for being idle if nobody uses it from now on."""
    return service.forecast(agent_id, context)


@agents_router.get("/{agent_id}/command-approvals", response_model=AgentCommandApprovalsRead)
def list_agent_command_approvals(
    agent_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentCommandApprovalService, Injected(AgentCommandApprovalService)],
):
    """The commands a running Hermes Agent runs without asking, because someone answered "Always"."""
    return service.list(agent_id, context)


@agents_router.post("/{agent_id}/command-approvals/revoke", status_code=status.HTTP_204_NO_CONTENT)
def revoke_agent_command_approval(
    agent_id: UUID,
    data: AgentCommandApprovalRevoke,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentCommandApprovalService, Injected(AgentCommandApprovalService)],
):
    """Stop always allowing one command. The Agent restarts, since it keeps the list in memory."""
    service.revoke(agent_id, data.pattern, context)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@agents_router.post("/{agent_id}/integrations/{provider}/validate")
def validate_integration(
    agent_id: UUID,
    provider: SecretProvider,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentService, Injected(AgentService)],
):
    return service.validate_integration(agent_id, provider, context)
