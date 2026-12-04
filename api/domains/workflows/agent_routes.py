"""Workflow routes an Agent calls for the Member it is chatting with, served by the ingest app.

The Agent authenticates with its ingest key and acts only with a chat grant for one message from a
known Member; the Agent and its Organization come from the key, never from the request.
"""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from fastapi_injector import Injected

from api.domains.chat_grants.contract import ChattingMember, chatting_member
from api.domains.workflows.agent_service import AgentWorkflowService
from api.domains.workflows.models import AgentWorkflowCreate, AgentWorkflowRead, WorkflowSummaryRead
from api.domains.workflows.proposal_models import AgentWorkflowProposalRead
from api.domains.workflows.run_models import AgentStepDecisionCreate, AgentWorkflowRunCreate, AgentWorkflowRunRead
from api.infrastructure.shared.models import PaginatedItems

agent_workflow_router = APIRouter(prefix="/agents", tags=["agent-workflows"])
Member = Annotated[ChattingMember, Depends(chatting_member)]
Service = Annotated[AgentWorkflowService, Injected(AgentWorkflowService)]
Page = Annotated[int, Query(ge=1)]
Size = Annotated[int, Query(ge=1, le=100)]


@agent_workflow_router.get("/{agent_id}/workflows", response_model=PaginatedItems[WorkflowSummaryRead])
def list_workflows(member: Member, service: Service, page: Page = 1, page_size: Size = 20, archived: bool = False):
    return service.list_workflows(member, page, page_size, archived)


@agent_workflow_router.post(
    "/{agent_id}/workflows", response_model=AgentWorkflowProposalRead, status_code=status.HTTP_202_ACCEPTED
)
def propose_workflow(member: Member, payload: AgentWorkflowCreate, service: Service):
    """Proposes the workflow; it is created once the Member confirms it."""
    return service.propose_workflow(member, payload)


@agent_workflow_router.get("/{agent_id}/workflows/{workflow_id}", response_model=AgentWorkflowRead)
def get_workflow(member: Member, workflow_id: UUID, service: Service):
    return service.get_workflow(member, workflow_id)


@agent_workflow_router.post(
    "/{agent_id}/workflow-runs", response_model=AgentWorkflowProposalRead, status_code=status.HTTP_202_ACCEPTED
)
def propose_run(member: Member, payload: AgentWorkflowRunCreate, service: Service):
    """Proposes the run; it starts once the Member confirms it."""
    return service.propose_run(member, payload)


@agent_workflow_router.get("/{agent_id}/workflow-proposals/{proposal_id}", response_model=AgentWorkflowProposalRead)
def get_proposal(member: Member, proposal_id: UUID, service: Service):
    return service.get_proposal(member, proposal_id)


@agent_workflow_router.post(
    "/{agent_id}/workflow-proposals/{proposal_id}/confirmation", response_model=AgentWorkflowProposalRead
)
def confirm_proposal(member: Member, proposal_id: UUID, service: Service):
    """A confirmation a linked Member gave in their own Slack reply; Agent Barn reads that reply itself."""
    return service.confirm_proposal(member, proposal_id)


@agent_workflow_router.get("/{agent_id}/workflow-runs", response_model=PaginatedItems[AgentWorkflowRunRead])
def list_runs(
    member: Member,
    service: Service,
    page: Page = 1,
    page_size: Size = 20,
    workflow_id: UUID | None = None,
    awaiting_decision: bool = False,
    run_status: Annotated[Literal["active", "settled"] | None, Query(alias="status")] = None,
):
    return service.list_runs(member, page, page_size, workflow_id, awaiting_decision, run_status)


@agent_workflow_router.get("/{agent_id}/workflow-runs/{run_id}", response_model=AgentWorkflowRunRead)
def get_run(member: Member, run_id: UUID, service: Service):
    return service.get_run(member, run_id)


@agent_workflow_router.post("/{agent_id}/workflow-runs/{run_id}/decision", response_model=AgentWorkflowRunRead)
def decide(member: Member, run_id: UUID, payload: AgentStepDecisionCreate, service: Service):
    """A decision a linked Member gave in their own Slack reply; Agent Barn reads that reply itself."""
    return service.decide(member, run_id, payload)
