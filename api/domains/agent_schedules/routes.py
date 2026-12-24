from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Response, status
from fastapi_injector import Injected

from api.domains.agent_schedules.models import (
    SCHEDULE_ID_PATTERN,
    AgentSchedulesRead,
    AgentSkillsRead,
    AgentToolsRead,
    ScheduleAction,
    ScheduleEdit,
)
from api.domains.agent_schedules.service import AgentScheduleService
from api.domains.auth.models import CurrentUserContext
from api.domains.auth.utils import get_current_user

agent_schedules_router = APIRouter(
    prefix="/organizations/{organization_id}/agents/{agent_id}/schedules",
    tags=["agent-schedules"],
)

ScheduleId = Annotated[str, Path(pattern=SCHEDULE_ID_PATTERN)]


@agent_schedules_router.get("", response_model=AgentSchedulesRead)
def list_agent_schedules(
    agent_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentScheduleService, Injected(AgentScheduleService)],
):
    """The Agent's scheduled jobs, and its Bots' on a Parent Agent, read from its pod."""
    return service.list_schedules(agent_id, context)


@agent_schedules_router.get("/skills", response_model=AgentSkillsRead)
def list_agent_schedule_skills(
    agent_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentScheduleService, Injected(AgentScheduleService)],
):
    """The skills one of the Agent's jobs can attach; none when its runtime has no per-job skills."""
    return service.installed_skills(agent_id, context)


@agent_schedules_router.get("/tools", response_model=AgentToolsRead)
def list_agent_schedule_tools(
    agent_id: UUID,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentScheduleService, Injected(AgentScheduleService)],
):
    """The tools one of the Agent's jobs can be limited to; none when its runtime has no per-job tools."""
    return service.installed_tools(agent_id, context)


@agent_schedules_router.post("/{schedule_id}/pause", status_code=status.HTTP_204_NO_CONTENT)
def pause_agent_schedule(
    agent_id: UUID,
    schedule_id: ScheduleId,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentScheduleService, Injected(AgentScheduleService)],
):
    service.change(agent_id, schedule_id, ScheduleAction.PAUSE, context)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@agent_schedules_router.post("/{schedule_id}/resume", status_code=status.HTTP_204_NO_CONTENT)
def resume_agent_schedule(
    agent_id: UUID,
    schedule_id: ScheduleId,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentScheduleService, Injected(AgentScheduleService)],
):
    service.change(agent_id, schedule_id, ScheduleAction.RESUME, context)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@agent_schedules_router.patch("/{schedule_id}", status_code=status.HTTP_204_NO_CONTENT)
def edit_agent_schedule(
    agent_id: UUID,
    schedule_id: ScheduleId,
    edit: ScheduleEdit,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentScheduleService, Injected(AgentScheduleService)],
):
    """Change the job's schedule, prompt, attached skills (Hermes) or tool limit (OpenClaw)."""
    service.edit(agent_id, schedule_id, edit, context)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@agent_schedules_router.delete("/{schedule_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_agent_schedule(
    agent_id: UUID,
    schedule_id: ScheduleId,
    context: Annotated[CurrentUserContext, Depends(get_current_user())],
    service: Annotated[AgentScheduleService, Injected(AgentScheduleService)],
):
    """Remove the job. The Agent is told not to create it again."""
    service.change(agent_id, schedule_id, ScheduleAction.REMOVE, context)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
