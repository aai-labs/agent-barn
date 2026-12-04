"""Workflow Proposals: a workflow to create or a run to start that an Agent proposed in chat for the
Member it is chatting with. Nothing happens until that Member confirms it themselves."""

from datetime import datetime, timedelta
from typing import Any, Literal
from uuid import UUID

import sqlalchemy as sa
from pydantic import BaseModel as DTO
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field as SqlField

from api.domains.workflows.models import WorkflowDraft
from api.infrastructure.postgres.models import BaseModel

ProposalKind = Literal["create_workflow", "start_run"]
# A pending proposal past its expiry reads as LAPSED; it is never stored that way.
ProposalState = Literal["PENDING", "CONFIRMED", "CANCELLED", "REPLACED", "LAPSED"]
ConfirmedIn = Literal["web", "slack"]
# As long as a Member's message lends the Agent their authority (the chat grant's message window).
PROPOSAL_LIFETIME = timedelta(minutes=30)


class WorkflowProposal(BaseModel, table=True):
    """What an Agent proposed for the Member it is chatting with, and where.

    A conversation (Connection, location and thread) holds one pending proposal at a time: a newer
    one replaces it. The Connection belongs to the Agent, and the Membership and any workflow to
    the Agent's Organization; PostgreSQL checks both and keeps what was proposed from changing.
    """

    __tablename__: str = "workflow_proposal"
    __table_args__ = (
        sa.UniqueConstraint("agent_id", "client_request_id", name="uq_workflow_proposal_request"),
        sa.CheckConstraint("kind IN ('create_workflow','start_run')", name="ck_workflow_proposal_kind"),
        sa.CheckConstraint(
            "state IN ('PENDING','CONFIRMED','CANCELLED','REPLACED')", name="ck_workflow_proposal_state"
        ),
        sa.CheckConstraint(
            "kind = 'create_workflow' OR (workflow_id IS NOT NULL AND version_id IS NOT NULL)",
            name="ck_workflow_proposal_start",
        ),
        sa.CheckConstraint(
            "(state = 'CONFIRMED') = (confirmed_in IS NOT NULL) AND (state = 'PENDING') = (decided_at IS NULL)",
            name="ck_workflow_proposal_decision",
        ),
        sa.CheckConstraint("confirmed_in IN ('web','slack')", name="ck_workflow_proposal_confirmed_in"),
        sa.Index(
            "uq_workflow_proposal_pending",
            "connection_id",
            "location",
            sa.text("coalesce(thread, '')"),
            unique=True,
            postgresql_where=sa.text("state = 'PENDING'"),
        ),
    )
    agent_id: UUID = SqlField(foreign_key="agent.id", ondelete="CASCADE", index=True)
    # The Member it was proposed for: the only one who can confirm it.
    membership_id: UUID = SqlField(foreign_key="user_organization.id", ondelete="CASCADE", index=True)
    # The conversation it was proposed in, where Agent Barn posts it.
    connection_id: UUID = SqlField(foreign_key="communication_connection.id", ondelete="CASCADE")
    location: str
    thread: str | None = None
    kind: str
    # The Agent's id for this proposal: asking again with it returns the same proposal.
    client_request_id: UUID
    request_hash: str
    # A new workflow's draft, or a run's title and inputs.
    payload: dict[str, Any] = SqlField(sa_column=sa.Column(JSONB, nullable=False))
    # A run's workflow and version; a new workflow once it is created.
    workflow_id: UUID | None = SqlField(default=None, foreign_key="workflow.id", ondelete="CASCADE")
    version_id: UUID | None = SqlField(default=None, foreign_key="workflow_version.id", ondelete="CASCADE")
    # The run started when it was confirmed.
    run_id: UUID | None = SqlField(default=None, foreign_key="workflow_run.id", ondelete="SET NULL")
    state: str = "PENDING"
    expires_at: datetime = SqlField(sa_column=sa.Column(sa.DateTime(timezone=True), nullable=False))
    decided_at: datetime | None = SqlField(default=None, sa_column=sa.Column(sa.DateTime(timezone=True)))
    confirmed_in: str | None = None
    # Agent Barn's own Slack message that posted it; a confirming reply must come after it.
    slack_ts: str | None = None


class ProposalInputRead(DTO):
    key: str
    label: str
    type: str
    value: Any


class WorkflowProposalRead(DTO):
    """What the Member confirms: exactly what will be created or started."""

    id: UUID
    kind: ProposalKind
    state: ProposalState
    agent_id: UUID
    agent_name: str
    created_at: datetime
    expires_at: datetime
    decided_at: datetime | None
    confirmed_in: ConfirmedIn | None
    # The workflow to run, or the workflow created once confirmed.
    workflow_id: UUID | None
    version_id: UUID | None
    version_number: int | None
    # The workflow's name.
    name: str
    # A run's title, when one was given.
    title: str | None
    # A run's inputs, in the workflow's order.
    inputs: list[ProposalInputRead]
    # A new workflow's steps and inputs.
    draft: WorkflowDraft | None
    # The run started when it was confirmed.
    run_id: UUID | None
    # /dashboard/{organization_id}/workflows?workflowProposal={id}, where the Member confirms it.
    page_path: str


class AgentWorkflowProposalRead(WorkflowProposalRead):
    """A proposal as the Agent reads it: nothing happens until the Member confirms."""

    # The proposal's page under WEB_APP_URL.
    page_url: str
    # Once confirmed: the new workflow's page, or the run's.
    result_url: str | None
