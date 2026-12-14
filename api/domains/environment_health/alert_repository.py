"""Platform volume alerts' own records (AF-544): the level last alerted for each platform volume
and node disk, and the email receipts."""

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

import sqlalchemy as sa
from injector import inject, singleton
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import Session, col, select

from api.domains.environment_health.alert_models import (
    PlatformVolumeAlert,
    PlatformVolumeEmailReceipt,
)
from api.domains.events import ActorIdentity, ActorIdentityType, SubjectIdentity, SubjectIdentityType
from api.domains.events.catalog import EVENT_REGISTRY, PLATFORM_VOLUME_NEARLY_FULL
from api.domains.events.repository import OutboxMessageRepository
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate


@inject
@singleton
@dataclass
class PlatformVolumeAlertRepository:
    delegate: PostgresRepositoryDelegate
    outbox: OutboxMessageRepository

    # --- what was last alerted ------------------------------------------------

    def alerted_levels(self) -> dict[str, str]:
        with Session(self.delegate.engine) as session:
            return {row.key: row.alerted_level for row in session.exec(select(PlatformVolumeAlert))}

    def forget_alerted_levels(self, keys: set[str]) -> None:
        """Forget the levels alerted for `keys`, back under the warning level or gone."""
        with Session(self.delegate.engine) as session:
            session.exec(sa.delete(PlatformVolumeAlert).where(col(PlatformVolumeAlert.key).in_(keys)))
            session.commit()

    def stage_alert(self, *, key: str, level: str, payload: dict[str, object]) -> list[UUID]:
        """Stage the alert's Event and record `level` as alerted for `key` in one transaction,
        so neither is kept without the other. Returns the deliveries, to dispatch once committed."""
        now = datetime.now(UTC)
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            event = EVENT_REGISTRY.build_event(
                event_name=PLATFORM_VOLUME_NEARLY_FULL,
                schema_version=1,
                occurred_at=now,
                organization_id=None,
                actor=ActorIdentity(type=ActorIdentityType.SYSTEM, id="volume-alerts"),
                subject=SubjectIdentity(type=SubjectIdentityType.SYSTEM, id=key),
                correlation_id=uuid4(),
                payload=payload,
            )
            self.outbox.stage(session=session, registry=EVENT_REGISTRY, event=event)
            session.exec(
                insert(PlatformVolumeAlert)
                .values(key=key, alerted_level=level, updated_at=now)
                .on_conflict_do_update(index_elements=["key"], set_={"alerted_level": level, "updated_at": now})
            )
            delivery_ids = self.outbox.delivery_ids_for_event(session, event.event_id)
            session.commit()
        return delivery_ids

    # --- who has been emailed for a delivery ----------------------------------

    def find_notified_recipients(self, delivery_id: UUID) -> set[str]:
        with Session(self.delegate.engine) as session:
            return set(
                session.exec(
                    select(PlatformVolumeEmailReceipt.recipient_email).where(
                        col(PlatformVolumeEmailReceipt.delivery_id) == delivery_id
                    )
                ).all()
            )

    def record_notified_recipient(self, delivery_id: UUID, recipient_email: str) -> None:
        with Session(self.delegate.engine) as session:
            session.add(PlatformVolumeEmailReceipt(delivery_id=delivery_id, recipient_email=recipient_email))
            session.commit()
