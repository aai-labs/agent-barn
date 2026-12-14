from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from api.domains.agents.models import AgentFilter, AgentRead, AgentStatus, AgentSummaryRead
from api.domains.agents.service import AgentService
from api.domains.inbound_mcp.host import current_context, mcp_tool, service
from api.infrastructure.shared.models import Pagination

MAX_PAGE_SIZE = 100


class AgentSummaryPage(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    page: int
    page_size: int
    total: int
    items: list[AgentSummaryRead]


@mcp_tool(read_only=True)
def list_agents(
    status: AgentStatus | None = None,
    page: Annotated[int, Field(ge=1)] = 1,
    page_size: Annotated[int, Field(ge=1, le=MAX_PAGE_SIZE)] = 20,
) -> AgentSummaryPage:
    """List the Agents you can see in this Organization, with their status, models and your allowed actions."""
    return AgentSummaryPage.model_validate(
        service(AgentService).list_agent_summaries(
            agent_filter=AgentFilter(status=status),
            pagination=Pagination(page=page, size=page_size),
            context=current_context(),
        )
    )


@mcp_tool(read_only=True)
def get_agent(agent_id: UUID) -> AgentRead:
    """Get one Agent's details: status, model, size, settings, connected platforms and your allowed actions."""
    return service(AgentService).get_agent(agent_id, current_context())
