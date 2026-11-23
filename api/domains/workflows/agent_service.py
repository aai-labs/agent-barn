"""Workflows an Agent drives for the Member it is chatting with.

Every call acts with that Member's own authority through the ordinary workflow services, so
Membership, the authoring gate, the Tier and Agent Access are checked exactly as they are for the
Member on the web. A run started here always runs as the Agent being chatted with, and nothing here
decides an approval.
"""

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from injector import inject, singleton

from api.core.config import Config
from api.domains.auth.models import CurrentUserContext
from api.domains.chat_grants.contract import ChattingMember
from api.domains.workflows.models import AgentWorkflowCreate, WorkflowCreate, WorkflowRead, WorkflowSummaryRead
from api.domains.workflows.run_models import (
    DECIDABLE_APPROVAL_STATES,
    AgentWorkflowRunCreate,
    AgentWorkflowRunRead,
    AgentWorkflowStepRead,
    ChatStart,
    WorkflowRunCreate,
    WorkflowRunRead,
)
from api.domains.workflows.run_repository import WorkflowRunRepository
from api.domains.workflows.run_service import WorkflowRunService
from api.domains.workflows.service import WorkflowService
from api.infrastructure.shared.models import PaginatedItems


def run_page_path(organization_id: UUID, run_id: UUID) -> str:
    """The web page where a person follows a run and decides what it waits for."""
    return f"/dashboard/{organization_id}/workflows?workflowRun={run_id}"


@inject
@singleton
@dataclass
class AgentWorkflowService:
    workflows: WorkflowService
    runs: WorkflowRunService
    repository: WorkflowRunRepository
    config: Config

    @staticmethod
    def _context(member: ChattingMember) -> CurrentUserContext:
        """The Member's context, which must be for the Agent's own Organization."""
        if member.context.require_current_user_organization().organization_id != member.agent.organization_id:
            raise HTTPException(403, "The chatting Member does not belong to this Agent's Organization")
        return member.context

    def list_workflows(
        self, member: ChattingMember, page: int, size: int, archived: bool = False
    ) -> PaginatedItems[WorkflowSummaryRead]:
        return self.workflows.list_workflows(
            member.agent.organization_id, self._context(member), page, size, archived=archived
        )

    def get_workflow(self, member: ChattingMember, workflow_id: UUID) -> WorkflowRead:
        return self.workflows.get(member.agent.organization_id, workflow_id, self._context(member))

    def create_workflow(self, member: ChattingMember, payload: AgentWorkflowCreate) -> WorkflowRead:
        """Saved as the Member's own workflow, with the Agent being chatted with as its default Agent."""
        return self.workflows.create(
            member.agent.organization_id,
            WorkflowCreate(draft=payload.draft, default_agent_id=member.agent.id),
            self._context(member),
        )

    def start_run(self, member: ChattingMember, payload: AgentWorkflowRunCreate) -> AgentWorkflowRunRead:
        context = self._context(member)
        start = WorkflowRunCreate(
            workflow_id=payload.workflow_id,
            agent_id=member.agent.id,
            version_id=payload.version_id,
            title=payload.title,
            client_request_id=payload.client_request_id,
            inputs=payload.inputs,
        )
        origin = ChatStart(
            connection_id=member.origin.connection_id,
            location=member.origin.location,
            thread=member.origin.thread,
            membership_id=context.require_current_user_organization().id,
        )
        return self._read(member, self.runs.start(start, context, chat_start=origin))

    def list_runs(
        self,
        member: ChattingMember,
        page: int,
        size: int,
        workflow_id: UUID | None = None,
        awaiting_decision: bool = False,
        status: Literal["active", "settled"] | None = None,
    ) -> PaginatedItems[AgentWorkflowRunRead]:
        """This Agent's runs that the Member can read."""
        found = self.runs.list_runs(
            self._context(member), page, size, workflow_id, member.agent.id, awaiting_decision, status
        )
        chat = self.repository.started_from_chat(run.id for run in found.items)
        return PaginatedItems(
            found.page, found.page_size, found.total, [self._read(member, run, run.id in chat) for run in found.items]
        )

    def get_run(self, member: ChattingMember, run_id: UUID) -> AgentWorkflowRunRead:
        run = self.runs.get(run_id, self._context(member))
        # Another Agent's run is not this conversation's to report on.
        if run.agent_id != member.agent.id:
            raise HTTPException(404, "Workflow run not found")
        return self._read(member, run)

    def _read(
        self, member: ChattingMember, run: WorkflowRunRead, from_chat: bool | None = None
    ) -> AgentWorkflowRunRead:
        if from_chat is None:
            from_chat = bool(self.repository.started_from_chat([run.id]))
        waiting_for: Literal["command_approval", "approval_step"] | None = None
        if run.step_approval is not None and run.step_approval.state == "WAITING":
            waiting_for = "approval_step"
        elif run.approval is not None and run.approval.state in DECIDABLE_APPROVAL_STATES:
            waiting_for = "command_approval"
        return AgentWorkflowRunRead(
            id=run.id,
            workflow_id=run.workflow_id,
            version_id=run.version_id,
            version_number=run.version_number,
            name=run.name,
            title=run.title,
            agent_id=run.agent_id,
            state=run.state,
            reason=run.reason,
            steps=[
                AgentWorkflowStepRead(
                    id=step["id"], name=step["name"], type=step["type"], state=step["state"], summary=step["summary"]
                )
                for step in run.steps
            ],
            final_summary=run.final_summary,
            final_artifacts=run.final_artifacts,
            created_at=run.created_at,
            settled_at=run.settled_at,
            awaiting_decision=waiting_for is not None,
            waiting_for=waiting_for,
            run_page_path=run_page_path(member.agent.organization_id, run.id),
            run_page_url=self.config.web_app_url.rstrip("/") + run_page_path(member.agent.organization_id, run.id),
            started_from_chat=from_chat,
        )
