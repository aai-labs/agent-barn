from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

import sqlalchemy as sa
from injector import inject, singleton
from sqlmodel import Session, col, or_, select

from api.domains.agents.models import Agent
from api.domains.workflows.models import WorkflowVersion
from api.domains.workflows.run_models import (
    WorkflowApprovalNotice,
    WorkflowApprovalRequest,
    WorkflowRun,
    WorkflowStepApproval,
)
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate

# The request and round states a notice can show; a released request was approved.
SHOWN_STATE = {"RELEASED": "APPROVED"}


def shown_state(request_state: str) -> str:
    return SHOWN_STATE.get(request_state, request_state)


@dataclass(frozen=True)
class ApprovalNoticeView:
    """What a notice shows, read under its lock: never the command."""

    notice_id: UUID
    state: str
    shown_state: str | None
    recipient: str
    membership_id: UUID | None
    slack_user_id: str | None
    slack_team_id: str | None
    connection_id: UUID | None
    channel_id: str | None
    message_ts: str | None
    # A command's approval request, or a round at an Approval step.
    subject: Literal["command", "step"]
    request_state: str
    # Only a command request is answered live, until this moment.
    live_until: datetime | None
    step_number: int
    step_name: str
    run_id: UUID
    organization_id: UUID
    agent_id: UUID
    agent_name: str
    workflow_name: str


@inject
@singleton
@dataclass
class WorkflowApprovalNoticeRepository:
    """Background work for the event worker: it is never reachable from a router, and reads only
    the persisted run, request and notice an event names."""

    delegate: PostgresRepositoryDelegate

    def due(self, run_id: UUID) -> list[UUID]:
        """Notices of the run still to be sent, or whose message shows an earlier request or round state."""
        with Session(self.delegate.engine) as session:
            subject_state = sa.func.coalesce(col(WorkflowApprovalRequest.state), col(WorkflowStepApproval.state))
            shown = sa.case(
                *((subject_state == raw, value) for raw, value in SHOWN_STATE.items()),
                else_=subject_state,
            )
            return list(
                session.exec(
                    select(WorkflowApprovalNotice.id)
                    .outerjoin(
                        WorkflowApprovalRequest,
                        col(WorkflowApprovalRequest.id) == col(WorkflowApprovalNotice.request_id),
                    )
                    .outerjoin(
                        WorkflowStepApproval,
                        col(WorkflowStepApproval.id) == col(WorkflowApprovalNotice.step_approval_id),
                    )
                    .where(
                        col(WorkflowApprovalNotice.run_id) == run_id,
                        or_(
                            col(WorkflowApprovalNotice.state) == "PENDING",
                            sa.and_(
                                col(WorkflowApprovalNotice.state) == "SENT",
                                col(WorkflowApprovalNotice.shown_state).is_distinct_from(shown),
                            ),
                        ),
                    )
                    .order_by(col(WorkflowApprovalNotice.created_at))
                ).all()
            )

    def under_lock(self, notice_id: UUID, work: Callable[[ApprovalNoticeView], dict[str, Any] | None]) -> None:
        """Runs `work` on the notice's current state, one at a time per notice, and records the
        notice fields it returns.

        The lock is a transaction-level advisory lock, not a row lock, so deciding the request on
        the web never waits for Slack.
        """
        with Session(self.delegate.engine) as session:
            session.connection().execute(
                sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                {"key": f"workflow-approval-notice:{notice_id}"},
            )
            view = self._view(session, notice_id)
            if view is None:
                return
            change = work(view)
            if change:
                notice = session.get_one(WorkflowApprovalNotice, notice_id)
                for name, value in change.items():
                    setattr(notice, name, value)
                session.add(notice)
            session.commit()

    @staticmethod
    def _view(session: Session, notice_id: UUID) -> ApprovalNoticeView | None:
        row = session.exec(
            select(WorkflowApprovalNotice, WorkflowRun, Agent)
            .join(WorkflowRun, col(WorkflowRun.id) == col(WorkflowApprovalNotice.run_id))
            .join(Agent, col(Agent.id) == col(WorkflowRun.agent_id))
            .where(col(WorkflowApprovalNotice.id) == notice_id)
        ).one_or_none()
        if row is None:
            return None
        notice, run, agent = row
        version = session.get_one(WorkflowVersion, run.version_id)
        subject: Literal["command", "step"]
        if notice.request_id is not None:
            request = session.get_one(WorkflowApprovalRequest, notice.request_id)
            subject, state, live_until, step_index = "command", request.state, request.live_until, request.step_index
        else:
            round_ = session.get_one(WorkflowStepApproval, notice.step_approval_id)
            subject, state, live_until, step_index = "step", round_.state, None, round_.step_index
        steps = version.snapshot.get("steps") or []
        step_name = str(steps[step_index].get("name") or "") if step_index < len(steps) else ""
        return ApprovalNoticeView(
            notice_id=notice.id,
            state=notice.state,
            shown_state=notice.shown_state,
            recipient=notice.recipient,
            membership_id=notice.membership_id,
            slack_user_id=notice.slack_user_id,
            slack_team_id=notice.slack_team_id,
            connection_id=notice.connection_id,
            channel_id=notice.channel_id,
            message_ts=notice.message_ts,
            subject=subject,
            request_state=state,
            live_until=live_until,
            step_number=step_index + 1,
            step_name=step_name,
            run_id=run.id,
            organization_id=agent.organization_id,
            agent_id=agent.id,
            agent_name=agent.name,
            workflow_name=str(version.snapshot.get("name") or "Workflow"),
        )
