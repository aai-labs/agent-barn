"""Workflows an Agent drives for the Member it is chatting with.

Every call acts with that Member's own authority through the ordinary workflow services, so
Membership, the Tier and Agent Access are checked exactly as they are for the
Member on the web. Creating a workflow or starting a run only proposes it: it happens once the
Member confirms it themselves (see `proposal_service`). A run started that way always runs as the
Agent being chatted with. The only decision
taken here is one a linked Member gave in Slack, in their own reply to the run's news there, which
Agent Barn reads from Slack itself; the Agent cannot decide anything.
"""

import html
import re
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from injector import inject, singleton
from pydantic import ValidationError

from api.core.config import Config
from api.domains.auth.models import CurrentUserContext
from api.domains.chat_grants.contract import ChattingMember
from api.domains.slack_links.service import SlackLinkService
from api.domains.workflows.models import (
    AgentWorkflowCreate,
    AgentWorkflowRead,
    WorkflowRead,
    WorkflowSummaryRead,
)
from api.domains.workflows.proposal_models import AgentWorkflowProposalRead
from api.domains.workflows.proposal_service import WorkflowProposalService
from api.domains.workflows.run_models import (
    DECIDABLE_APPROVAL_STATES,
    AgentStepDecisionCreate,
    AgentWorkflowRunCreate,
    AgentWorkflowRunRead,
    AgentWorkflowStepRead,
    StepApprovalDecisionCreate,
    WorkflowRunRead,
)
from api.domains.workflows.run_repository import WorkflowRunRepository
from api.domains.workflows.run_service import WorkflowRunService
from api.domains.workflows.service import WorkflowService
from api.infrastructure.shared.models import PaginatedItems

_MENTION = re.compile(r"<[@!][^>]*>")
# How a person says a decision in Slack: the first words of their reply, the rest being the note.
_SAID = (
    ("request changes", "request_changes"),
    ("changes", "request_changes"),
    ("change", "request_changes"),
    ("approved", "approve"),
    ("approve", "approve"),
    ("rejected", "reject"),
    ("reject", "reject"),
)
DECISION_WORDS = {"approve": "approve", "request_changes": "changes", "reject": "reject"}


def decision_in(text: str) -> tuple[str, str | None] | None:
    """The decision a Slack reply gives and its note, or None when it gives none.

    Only the reply's first words count ("approve", "reject <why>", "changes <what to fix>"), after
    any mentions; Slack's escaping is undone in the note.
    """
    said = html.unescape(_MENTION.sub(" ", text)).strip()
    for words, decision in _SAID:
        # The word must stand alone: "approve-ish" or "approves" say nothing.
        found = re.match(rf"{re.escape(words)}(?=$|[\s:,.;!])[\s:,.;!\-–—]*", said, re.IGNORECASE)
        if found:
            return decision, said[found.end() :].strip() or None
    return None


def workflow_page_path(organization_id: UUID, workflow_id: UUID) -> str:
    """The web page where a person sees a workflow and its runs."""
    return f"/dashboard/{organization_id}/workflows?workflow={workflow_id}"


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
    slack_links: SlackLinkService
    proposals: WorkflowProposalService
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

    def get_workflow(self, member: ChattingMember, workflow_id: UUID) -> AgentWorkflowRead:
        return self._workflow_read(
            member, self.workflows.get(member.agent.organization_id, workflow_id, self._context(member))
        )

    def propose_workflow(self, member: ChattingMember, payload: AgentWorkflowCreate) -> AgentWorkflowProposalRead:
        """Saved as the Member's own workflow, with the Agent being chatted with as its default Agent,
        once the Member confirms it."""
        self._context(member)
        return self.proposals.propose_workflow(member, payload.draft, payload.client_request_id)

    def _workflow_read(self, member: ChattingMember, workflow: WorkflowRead) -> AgentWorkflowRead:
        path = workflow_page_path(member.agent.organization_id, workflow.id)
        return AgentWorkflowRead(
            **workflow.model_dump(), page_path=path, page_url=self.config.web_app_url.rstrip("/") + path
        )

    def propose_run(self, member: ChattingMember, payload: AgentWorkflowRunCreate) -> AgentWorkflowProposalRead:
        """Started as the Agent being chatted with, from this conversation, once the Member confirms it."""
        self._context(member)
        return self.proposals.propose_run(
            member, payload.workflow_id, payload.version_id, payload.title, payload.inputs, payload.client_request_id
        )

    def get_proposal(self, member: ChattingMember, proposal_id: UUID) -> AgentWorkflowProposalRead:
        self._context(member)
        return self.proposals.get_for_agent(member, proposal_id)

    def confirm_proposal(self, member: ChattingMember, proposal_id: UUID) -> AgentWorkflowProposalRead:
        """Slack only: the Member's own `confirm` reply, which Agent Barn reads from Slack."""
        self._context(member)
        return self.proposals.confirm_from_slack(member, proposal_id)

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

    def decide(self, member: ChattingMember, run_id: UUID, payload: AgentStepDecisionCreate) -> AgentWorkflowRunRead:
        """The decision the Member gave in Slack at the run's waiting Approval step.

        Taken only from the Member's own reply in the Slack conversation the run was started from,
        written after the step started waiting, whose first words say this decision; Agent Barn
        reads that reply from Slack. Anywhere else the Member decides on the run page.
        """
        context = self._context(member)
        run = self.runs.get(run_id, context)
        if run.agent_id != member.agent.id:
            raise HTTPException(404, "Workflow run not found")
        page = self.config.web_app_url.rstrip("/") + run_page_path(member.agent.organization_id, run.id)
        waiting = run.step_approval
        if waiting is None or waiting.state != "WAITING":
            raise HTTPException(409, "This run is not waiting for a decision at an Approval step")
        origin = self.repository.chat_origin(run.id)
        here = member.origin
        if (
            origin is None
            or origin.connection_id != here.connection_id
            or origin.location != here.location
            # A run started in a thread is decided in that thread; in a direct message, anywhere in it.
            or (origin.thread is not None and origin.thread != here.thread)
        ):
            raise HTTPException(
                403, f"Decide in the Slack conversation this run was started from, or on the run page: {page}"
            )
        if len(set(self.repository.waiting_in_conversation(here.connection_id, here.location, here.thread))) > 1:
            raise HTTPException(
                409, f"Several runs wait for a decision in this conversation; decide on the run page: {page}"
            )
        membership_id = context.require_current_user_organization().id
        message = (
            self.slack_links.member_message(
                member.agent.id, here.connection_id, membership_id, here.location, member.message_id, here.thread
            )
            if member.message_id
            else None
        )
        if message is None:
            raise HTTPException(
                403, f"Only the person's own reply in Slack can decide; otherwise decide on the run page: {page}"
            )
        if float(message.ts) <= waiting.created_at.timestamp():
            raise HTTPException(403, "Their reply came before the run started waiting; ask them to reply again")
        said = decision_in(message.text)
        if said is None or said[0] != payload.decision:
            raise HTTPException(
                403,
                f"Their reply does not say to {DECISION_WORDS[payload.decision]}. Ask them to reply with approve, "
                "reject <why> or changes <what to fix>",
            )
        try:
            decision = StepApprovalDecisionCreate(decision=payload.decision, note=said[1])
        except ValidationError:
            raise HTTPException(422, "Say what should change after “changes”") from None
        return self._read(member, self.runs.decide_step(run.id, waiting.id, decision, context))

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
