from typing import Annotated
from uuid import UUID

from fastapi import HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from api.domains.agents.models import (
    MAX_TURNS_MAX,
    MAX_TURNS_MIN,
    AgentCreate,
    AgentRead,
    AgentType,
    AgentUpdate,
    CommandApprovalMode,
)
from api.domains.agents.service import CONFIRM_NAME_MISMATCH_DETAIL, AgentService
from api.domains.artifacts.provisioning import ArtifactBucketProvisioner
from api.domains.custom_api.service import CustomApiService
from api.domains.inbound_mcp.host import current_context, mcp_tool, service
from api.domains.templates.models import TemplateFilter, TemplateSource
from api.domains.templates.service import TemplateService
from api.infrastructure.shared.models import Pagination

MAX_PAGE_SIZE = 100

type MaxTurns = Annotated[int, Field(ge=MAX_TURNS_MIN, le=MAX_TURNS_MAX)]
type AgentName = Annotated[str, Field(min_length=1, max_length=255)]


class TemplateSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    template_key: str
    template_name: str
    template_source: TemplateSource
    version: int
    description: str | None


class TemplatePage(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    page: int
    page_size: int
    total: int
    items: list[TemplateSummary]


@mcp_tool(read_only=False)
def start_agent(agent_id: UUID) -> AgentRead:
    """Start a stopped Agent."""
    return service(AgentService).start_agent(agent_id, current_context())


@mcp_tool(read_only=False)
def stop_agent(agent_id: UUID) -> AgentRead:
    """Stop a running Agent. Its volume and Connections are kept, so start_agent brings it back."""
    return service(AgentService).stop_agent(agent_id, current_context())


@mcp_tool(read_only=False)
def update_agent(
    agent_id: UUID,
    name: AgentName | None = None,
    model: str | None = None,
    approval_mode: CommandApprovalMode | None = None,
    verbose_mode: bool | None = None,
    max_turns: MaxTurns | None = None,
    reset_model: bool = False,
    reset_max_turns: bool = False,
    restart: bool = False,
) -> AgentRead:
    """Change an Agent's name, model, command approval mode, verbose mode or turn limit.

    Only the fields you pass change. reset_model and reset_max_turns return the model or turn limit to the
    default instead. A running Agent refuses changes unless restart is true, which stops it, saves them and starts
    it again.
    """
    if (reset_model and model is not None) or (reset_max_turns and max_turns is not None):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Pass a value or its reset flag, not both",
        )
    fields = {"name": name, "model": model, "approval_mode": approval_mode, "verbose_mode": verbose_mode}
    changes = {key: value for key, value in {**fields, "max_turns": max_turns}.items() if value is not None}
    resets = {key: None for key, reset in {"model": reset_model, "max_turns": reset_max_turns}.items() if reset}
    return service(AgentService).update_agent(
        agent_id,
        AgentUpdate.model_validate({**changes, **resets, "restart": restart}),
        current_context(),
        custom_api=service(CustomApiService),
    )


@mcp_tool(read_only=True)
def list_templates(
    search: str | None = None,
    page: Annotated[int, Field(ge=1)] = 1,
    page_size: Annotated[int, Field(ge=1, le=MAX_PAGE_SIZE)] = 20,
) -> TemplatePage:
    """List the templates a new Agent can be created from, latest version of each."""
    return TemplatePage.model_validate(
        service(TemplateService).list_templates(
            TemplateFilter(search=search), Pagination(page=page, size=page_size), current_context()
        )
    )


@mcp_tool(read_only=False)
def create_agent(
    name: AgentName,
    template_key: Annotated[str, Field(min_length=1, max_length=255)],
    template_version: int | None = None,
    agent_type: AgentType = AgentType.OPENCLAW,
    model: str | None = None,
    approval_mode: CommandApprovalMode = CommandApprovalMode.AUTO,
    verbose_mode: bool = False,
    max_turns: MaxTurns | None = None,
) -> AgentRead:
    """Create a stopped Agent from a template in list_templates. Start it with start_agent.

    template_version defaults to the template's latest version and model to the Organization's default.
    """
    agent = service(AgentService).create_agent(
        AgentCreate(
            name=name,
            template_key=template_key,
            template_version=template_version,
            agent_type=agent_type,
            model=model,
            approval_mode=approval_mode,
            verbose_mode=verbose_mode,
            max_turns=max_turns,
        ),
        current_context(),
    )
    service(ArtifactBucketProvisioner).process_agent(agent.id, agent.organization_id)
    return agent


@mcp_tool(read_only=False, destructive=True)
def delete_agent(agent_id: UUID, confirm_name: str) -> str:
    """Delete an Agent for good: its volume, Connections and Tasks are removed.

    confirm_name must be the Agent's exact name.
    """
    context = current_context()
    agent = service(AgentService).get_agent(agent_id, context)
    if confirm_name != agent.name:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=CONFIRM_NAME_MISMATCH_DETAIL)
    service(AgentService).delete_agent(agent_id, context, confirm_name=confirm_name)
    return f"Deleted {agent.name}."
