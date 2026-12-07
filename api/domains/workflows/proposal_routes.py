"""A Member's own Workflow Proposals: what an Agent proposed for them in chat, confirmed or cancelled
here, signed in."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from fastapi_injector import Injected

from api.domains.workflows.proposal_models import WorkflowProposalRead
from api.domains.workflows.proposal_service import WorkflowProposalService
from api.domains.workflows.routes import Context


def _organization(organization_id: UUID) -> None:
    """Declares the path's Organization, which the request context authorizes, in the API description."""


router = APIRouter(
    prefix="/organizations/{organization_id}/workflow-proposals",
    tags=["workflows"],
    dependencies=[Depends(_organization)],
)
Service = Annotated[WorkflowProposalService, Injected(WorkflowProposalService)]


@router.get("/{proposal_id}", response_model=WorkflowProposalRead)
def get_proposal(organization_id: UUID, proposal_id: UUID, context: Context, service: Service):
    return service.get(organization_id, proposal_id, context)


@router.post("/{proposal_id}/confirm", response_model=WorkflowProposalRead)
def confirm_proposal(organization_id: UUID, proposal_id: UUID, context: Context, service: Service):
    return service.confirm(organization_id, proposal_id, context)


@router.post("/{proposal_id}/cancel", response_model=WorkflowProposalRead)
def cancel_proposal(organization_id: UUID, proposal_id: UUID, context: Context, service: Service):
    return service.cancel(organization_id, proposal_id, context)
