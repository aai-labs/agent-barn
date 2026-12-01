from dataclasses import dataclass

from injector import inject, singleton
from sqlmodel import Session

from api.domains.agent_settings.models import PlatformAgentSettings, PlatformDefaultModelRead
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate


@inject
@singleton
@dataclass
class PlatformAgentSettingsRepository:
    delegate: PostgresRepositoryDelegate

    def read(self, fallback: str) -> PlatformDefaultModelRead:
        with Session(self.delegate.engine) as session:
            row = session.get(PlatformAgentSettings, 1)
            return (
                PlatformDefaultModelRead(model=row.model, updated_at=row.updated_at)
                if row
                else PlatformDefaultModelRead(model=fallback)
            )
