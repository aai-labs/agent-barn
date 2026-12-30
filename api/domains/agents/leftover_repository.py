"""Where the leftover report keeps its last pass of each namespace."""

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from injector import inject, singleton
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import Session

from api.domains.agents.leftover_models import AgentLeftoverReport
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate


@inject
@singleton
@dataclass
class AgentLeftoverReportRepository:
    delegate: PostgresRepositoryDelegate

    def save(self, namespace: str, ran_at: datetime, agents: list[dict[str, Any]]) -> None:
        """Replace the namespace's last pass with this one."""
        with Session(self.delegate.engine) as session:
            session.exec(
                insert(AgentLeftoverReport)
                .values(namespace=namespace, ran_at=ran_at, agents=agents)
                .on_conflict_do_update(index_elements=["namespace"], set_={"ran_at": ran_at, "agents": agents})
            )
            session.commit()

    def latest(self, namespace: str) -> AgentLeftoverReport | None:
        with Session(self.delegate.engine) as session:
            return session.get(AgentLeftoverReport, namespace)
