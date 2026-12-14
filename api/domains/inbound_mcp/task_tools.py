from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from api.domains.agent_tasks.models import AgentTaskDetail, AgentTaskFilter, AgentTaskStatus, AgentTaskSummary
from api.domains.agent_tasks.service import AgentTaskService
from api.domains.inbound_mcp.host import current_context, mcp_tool, service
from api.infrastructure.shared.models import Pagination

MAX_PAGE_SIZE = 100


class AgentTaskPage(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    page: int
    page_size: int
    total: int
    items: list[AgentTaskSummary]


@mcp_tool(read_only=True)
def list_agent_tasks(
    agent_id: UUID,
    status: AgentTaskStatus | None = None,
    page: Annotated[int, Field(ge=1)] = 1,
    page_size: Annotated[int, Field(ge=1, le=MAX_PAGE_SIZE)] = 20,
) -> AgentTaskPage:
    """List an Agent's Tasks, most recently changed first."""
    return AgentTaskPage.model_validate(
        service(AgentTaskService).list_agent_tasks(
            agent_id, current_context(), AgentTaskFilter(status=status), Pagination(page=page, size=page_size)
        )
    )


@mcp_tool(read_only=True)
def get_agent_task(agent_id: UUID, task_id: UUID) -> AgentTaskDetail:
    """Get one of an Agent's Tasks with its notes and files."""
    return service(AgentTaskService).get_task(agent_id, task_id, current_context())
