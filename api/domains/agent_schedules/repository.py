from datetime import datetime
from typing import Any
from uuid import UUID, uuid7

from injector import inject, singleton
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import Session, col, select

from api.domains.agent_schedules.models import AgentScheduleSnapshot
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate


@inject
@singleton
class AgentScheduleRepository:
    def __init__(self, delegate: PostgresRepositoryDelegate):
        self.delegate = delegate

    def find_snapshots(self, organization_id: UUID, agent_ids: list[UUID]) -> dict[UUID, AgentScheduleSnapshot]:
        if not agent_ids:
            return {}
        with Session(self.delegate.engine) as session:
            rows = session.exec(
                select(AgentScheduleSnapshot).where(
                    col(AgentScheduleSnapshot.organization_id) == organization_id,
                    col(AgentScheduleSnapshot.agent_id).in_(agent_ids),
                )
            ).all()
        return {row.agent_id: row for row in rows}

    def save_snapshot(
        self, agent_id: UUID, organization_id: UUID, schedules: list[dict[str, Any]], captured_at: datetime
    ) -> None:
        """One snapshot per Agent: a newer read replaces the older one."""
        statement = (
            insert(AgentScheduleSnapshot)
            .values(
                id=uuid7(),
                agent_id=agent_id,
                organization_id=organization_id,
                captured_at=captured_at,
                schedules=schedules,
                created_at=captured_at,
                updated_at=captured_at,
            )
            .on_conflict_do_update(
                index_elements=[col(AgentScheduleSnapshot.agent_id)],
                set_={"captured_at": captured_at, "schedules": schedules, "updated_at": captured_at},
            )
        )
        with Session(self.delegate.engine) as session:
            session.exec(statement)
            session.commit()
