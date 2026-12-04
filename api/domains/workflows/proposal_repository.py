from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from injector import inject, singleton
from sqlmodel import Session, col, select, update

from api.domains.agents.models import Agent
from api.domains.workflows.models import WorkflowVersion
from api.domains.workflows.proposal_models import WorkflowProposal
from api.domains.workflows.repository import WorkflowConflict
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate


@dataclass(frozen=True)
class ProposalView:
    """A proposal with what its read shows: the Agent, and a run's version."""

    proposal: WorkflowProposal
    organization_id: UUID
    agent_name: str
    version_number: int | None
    # A run's version snapshot: its name and inputs.
    snapshot: dict[str, Any] | None


@inject
@singleton
@dataclass
class WorkflowProposalRepository:
    delegate: PostgresRepositoryDelegate

    def propose(self, proposal: WorkflowProposal) -> tuple[WorkflowProposal, bool, list[UUID]]:
        """Saves a pending proposal, replacing the conversation's pending one.

        Returns the proposal, whether it is new, and the ids of the proposals it replaced. Asking
        again with the same client request id returns the proposal already made, whatever became
        of it; with different contents it is a conflict.
        """
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            _lock_conversation(session, proposal)
            existing = session.exec(
                select(WorkflowProposal).where(
                    col(WorkflowProposal.agent_id) == proposal.agent_id,
                    col(WorkflowProposal.client_request_id) == proposal.client_request_id,
                )
            ).one_or_none()
            if existing is not None:
                if existing.request_hash != proposal.request_hash:
                    raise WorkflowConflict("This request id was already used for a different proposal")
                return existing, False, []
            replaced = (
                session.exec(
                    update(WorkflowProposal)
                    .where(*_pending_in_conversation(proposal))
                    .values(state="REPLACED", decided_at=proposal.created_at, updated_at=proposal.created_at)
                    .returning(col(WorkflowProposal.id))
                )
                .scalars()
                .all()
            )
            session.add(proposal)
            session.commit()
            return proposal, True, list(replaced)

    def get(self, proposal_id: UUID) -> WorkflowProposal | None:
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            return session.get(WorkflowProposal, proposal_id)

    def view(self, proposal_id: UUID, agent_id: UUID | None = None) -> ProposalView | None:
        """A proposal and what its read shows; with `agent_id`, only that Agent's."""
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            query = (
                select(WorkflowProposal, Agent)
                .join(Agent, col(Agent.id) == col(WorkflowProposal.agent_id))
                .where(col(WorkflowProposal.id) == proposal_id)
            )
            if agent_id is not None:
                query = query.where(col(WorkflowProposal.agent_id) == agent_id)
            row = session.exec(query).one_or_none()
            if row is None:
                return None
            proposal, agent = row
            version = session.get(WorkflowVersion, proposal.version_id) if proposal.version_id else None
            return ProposalView(
                proposal=proposal,
                organization_id=agent.organization_id,
                agent_name=agent.name,
                version_number=version.number if version else None,
                snapshot=version.snapshot if version else None,
            )

    def claim(self, proposal_id: UUID, confirmed_in: str, now: datetime) -> bool:
        """Marks a pending, unexpired proposal confirmed; False when it was not pending or has lapsed."""
        return self._decide(proposal_id, now, state="CONFIRMED", confirmed_in=confirmed_in)

    def cancel(self, proposal_id: UUID, now: datetime) -> bool:
        """Cancels a pending proposal, lapsed or not; False when it was already decided."""
        with Session(self.delegate.engine) as session:
            changed = session.exec(
                update(WorkflowProposal)
                .where(col(WorkflowProposal.id) == proposal_id, col(WorkflowProposal.state) == "PENDING")
                .values(state="CANCELLED", decided_at=now, updated_at=now)
                .returning(col(WorkflowProposal.id))
            ).first()
            session.commit()
            return changed is not None

    def release(self, proposal_id: UUID) -> str | None:
        """Undoes a claim whose work failed, so the Member can confirm again while it lasts.

        A newer proposal made in the conversation meanwhile stays the pending one, and this one is
        replaced instead. Returns the state it was left in, or None when there was no claim to undo.
        """
        with Session(self.delegate.engine) as session:
            proposal = session.get(WorkflowProposal, proposal_id)
            if proposal is None:
                return None
            _lock_conversation(session, proposal)
            newer = session.exec(
                select(col(WorkflowProposal.id)).where(
                    *_pending_in_conversation(proposal), col(WorkflowProposal.id) != proposal_id
                )
            ).first()
            values: dict[str, Any] = (
                {"state": "REPLACED", "decided_at": sa.func.now(), "confirmed_in": None}
                if newer is not None
                else {"state": "PENDING", "decided_at": None, "confirmed_in": None}
            )
            released = session.exec(
                update(WorkflowProposal)
                .where(
                    col(WorkflowProposal.id) == proposal_id,
                    col(WorkflowProposal.state) == "CONFIRMED",
                    col(WorkflowProposal.run_id).is_(None),
                )
                .values(updated_at=sa.func.now(), **values)
                .returning(col(WorkflowProposal.state))
            ).scalar()
            session.commit()
            return released

    def record_result(self, proposal_id: UUID, *, workflow_id: UUID | None = None, run_id: UUID | None = None) -> None:
        """Records the workflow created or the run started on confirmation."""
        values: dict[str, Any] = {"updated_at": sa.func.now()}
        if workflow_id is not None:
            values["workflow_id"] = workflow_id
        if run_id is not None:
            values["run_id"] = run_id
        with Session(self.delegate.engine) as session:
            session.exec(update(WorkflowProposal).where(col(WorkflowProposal.id) == proposal_id).values(**values))
            session.commit()

    def record_slack_message(self, proposal_id: UUID, ts: str) -> None:
        with Session(self.delegate.engine) as session:
            session.exec(
                update(WorkflowProposal)
                .where(col(WorkflowProposal.id) == proposal_id)
                .values(slack_ts=ts, updated_at=sa.func.now())
            )
            session.commit()

    def _decide(self, proposal_id: UUID, now: datetime, **values: Any) -> bool:
        with Session(self.delegate.engine) as session:
            changed = session.exec(
                update(WorkflowProposal)
                .where(
                    col(WorkflowProposal.id) == proposal_id,
                    col(WorkflowProposal.state) == "PENDING",
                    col(WorkflowProposal.expires_at) > now,
                )
                .values(decided_at=now, updated_at=now, **values)
                .returning(col(WorkflowProposal.id))
            ).first()
            session.commit()
            return changed is not None


def _lock_conversation(session: Session, proposal: WorkflowProposal) -> None:
    """Holds the conversation's proposals until the transaction ends, so only one is ever pending."""
    session.connection().execute(
        sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"workflow-proposal:{proposal.connection_id}:{proposal.location}:{proposal.thread or ''}"},
    )


def _pending_in_conversation(proposal: WorkflowProposal) -> list[Any]:
    return [
        col(WorkflowProposal.connection_id) == proposal.connection_id,
        col(WorkflowProposal.location) == proposal.location,
        sa.func.coalesce(col(WorkflowProposal.thread), "") == (proposal.thread or ""),
        col(WorkflowProposal.state) == "PENDING",
    ]
