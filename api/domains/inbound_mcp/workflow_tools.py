from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from api.domains.inbound_mcp.host import current_context, mcp_tool, service
from api.domains.workflows.models import Name, WorkflowRead, WorkflowSummaryRead
from api.domains.workflows.run_models import InputValue, WorkflowRunCreate, WorkflowRunRead
from api.domains.workflows.run_service import WorkflowRunService
from api.domains.workflows.service import WorkflowService

MAX_PAGE_SIZE = 100
MAX_INPUTS = 30

type Page = Annotated[int, Field(ge=1)]
type PageSize = Annotated[int, Field(ge=1, le=MAX_PAGE_SIZE)]


class WorkflowPage(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    page: int
    page_size: int
    total: int
    items: list[WorkflowSummaryRead]


class WorkflowRunPage(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    page: int
    page_size: int
    total: int
    items: list[WorkflowRunRead]


def _organization_id() -> UUID:
    return current_context().require_current_user_organization().organization_id


@mcp_tool(read_only=True)
def list_workflows(
    archived: bool | None = None,
    created_by_me: bool = False,
    page: Page = 1,
    page_size: PageSize = 20,
) -> WorkflowPage:
    """List the Organization's Workflows with their latest version."""
    return WorkflowPage.model_validate(
        service(WorkflowService).list_workflows(
            _organization_id(), current_context(), page, page_size, created_by_me=created_by_me, archived=archived
        )
    )


@mcp_tool(read_only=True)
def get_workflow(workflow_id: UUID) -> WorkflowRead:
    """Get a Workflow with its latest version: steps and the inputs a run needs."""
    return service(WorkflowService).get(_organization_id(), workflow_id, current_context())


@mcp_tool(read_only=False)
def start_workflow_run(
    workflow_id: UUID,
    agent_id: UUID,
    client_request_id: UUID,
    inputs: Annotated[dict[str, InputValue], Field(max_length=MAX_INPUTS)] | None = None,
    title: Name | None = None,
    version_id: UUID | None = None,
) -> WorkflowRunRead:
    """Start a run of a Workflow on an Agent, with the inputs its version asks for (see get_workflow).

    client_request_id is a UUID you generate once per run: retrying with the same one returns the same run
    instead of starting another. version_id defaults to the version that run started with, else the Workflow's
    latest version.
    """
    context = current_context()
    if version_id is None:
        started = service(WorkflowRunService).existing_start_version(workflow_id, agent_id, client_request_id, context)
        version_id = started or service(WorkflowService).get(_organization_id(), workflow_id, context).version.id
    return service(WorkflowRunService).start(
        WorkflowRunCreate(
            workflow_id=workflow_id,
            agent_id=agent_id,
            version_id=version_id,
            title=title,
            client_request_id=client_request_id,
            inputs=inputs or {},
        ),
        context,
    )


@mcp_tool(read_only=True)
def list_workflow_runs(
    workflow_id: UUID | None = None,
    agent_id: UUID | None = None,
    status: Literal["active", "settled"] | None = None,
    awaiting_decision: bool = False,
    page: Page = 1,
    page_size: PageSize = 20,
) -> WorkflowRunPage:
    """List Workflow runs on the Agents you can read, optionally by Workflow, Agent or status."""
    return WorkflowRunPage.model_validate(
        service(WorkflowRunService).list_runs(
            current_context(), page, page_size, workflow_id, agent_id, awaiting_decision, status
        )
    )


@mcp_tool(read_only=True)
def get_workflow_run(run_id: UUID) -> WorkflowRunRead:
    """Get a Workflow run: its state, each step's progress and, once settled, its summary and outputs."""
    return service(WorkflowRunService).get(run_id, current_context())
