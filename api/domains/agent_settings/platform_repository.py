from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

import sqlalchemy as sa
from injector import inject, singleton
from sqlmodel import Session, select

from api.domains.agent_settings.models import PlatformAgentSettings, PlatformDefaultModelRead
from api.domains.events import ActorIdentity, ActorIdentityType, EventDelivery, SubjectIdentity, SubjectIdentityType
from api.domains.events.catalog import EVENT_REGISTRY, PLATFORM_DEFAULT_MODEL_CHANGED
from api.domains.events.repository import OutboxMessageRepository
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate

PLATFORM_DEFAULT_MODEL_LOCK = "platform_default_model"


@inject
@singleton
@dataclass
class PlatformAgentSettingsRepository:
    delegate: PostgresRepositoryDelegate
    outbox: OutboxMessageRepository

    def read(self, fallback: str) -> PlatformDefaultModelRead:
        with Session(self.delegate.engine) as session:
            row = session.get(PlatformAgentSettings, 1)
            return (
                PlatformDefaultModelRead(model=row.model, updated_at=row.updated_at)
                if row
                else PlatformDefaultModelRead(model=fallback)
            )

    def hold_platform_default(self, session: Session, fallback: str) -> str:
        """The platform default model, the saved one else `fallback`, read in the caller's transaction
        after taking the platform default lock shared, so no save can commit until it ends."""
        session.connection().execute(
            sa.text("SELECT pg_advisory_xact_lock_shared(hashtextextended(:key, 0))"),
            {"key": PLATFORM_DEFAULT_MODEL_LOCK},
        )
        row = session.get(PlatformAgentSettings, 1)
        return row.model if row else fallback

    def set_model(
        self,
        model: str,
        fallback: str,
        actor_id: UUID,
        actor_display: str,
        in_transaction: Callable[[Session], None],
    ) -> tuple[PlatformDefaultModelRead, list[UUID]]:
        """Persist the platform default model and its audit event under the platform default lock,
        after `in_transaction` runs in the same transaction; saving the current model records nothing."""
        with Session(self.delegate.engine) as session:
            session.connection().execute(
                sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                {"key": PLATFORM_DEFAULT_MODEL_LOCK},
            )
            row = session.get(PlatformAgentSettings, 1)
            previous = row.model if row else fallback
            if row and previous == model:
                return PlatformDefaultModelRead(model=row.model, updated_at=row.updated_at), []
            in_transaction(session)
            now = datetime.now(UTC)
            session.merge(PlatformAgentSettings(id=1, model=model, updated_at=now, updated_by=actor_id))
            event = EVENT_REGISTRY.build_event(
                event_name=PLATFORM_DEFAULT_MODEL_CHANGED,
                schema_version=1,
                occurred_at=now,
                organization_id=None,
                actor=ActorIdentity(type=ActorIdentityType.USER, id=actor_id),
                subject=SubjectIdentity(type=SubjectIdentityType.SYSTEM, id="platform-default-model"),
                correlation_id=uuid4(),
                payload={
                    "previous": previous,
                    "current": model,
                    "actor_display": actor_display,
                    "subject_display": "Default model",
                },
            )
            self.outbox.stage(session=session, registry=EVENT_REGISTRY, event=event)
            ids = list(session.exec(select(EventDelivery.id).where(EventDelivery.event_id == event.event_id)))
            session.commit()
            return PlatformDefaultModelRead(model=model, updated_at=now), ids
