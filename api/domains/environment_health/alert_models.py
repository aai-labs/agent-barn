"""Platform volume alerts (AF-544): what was last alerted for each platform volume and node
disk, and who has been emailed already."""

from datetime import datetime
from uuid import UUID

import sqlalchemy as sa
from sqlmodel import Field as SqlField
from sqlmodel import SQLModel

from api.infrastructure.postgres.models import BaseModel

# "volume:<claim>" or "node:<node>": a claim name and a node name are each at most 253 characters.
ALERT_KEY_MAX_LENGTH = 260


class PlatformVolumeAlert(SQLModel, table=True):
    """The level last alerted for one platform volume or node disk. No row: none since it was
    last under the warning level, or ever."""

    __tablename__: str = "platform_volume_alert"
    key: str = SqlField(primary_key=True, max_length=ALERT_KEY_MAX_LENGTH)
    alerted_level: str = SqlField(max_length=16)
    updated_at: datetime = SqlField(sa_column=sa.Column(sa.DateTime(timezone=True), nullable=False))


class PlatformVolumeEmailReceipt(BaseModel, table=True):
    """Idempotency record: a Platform Administrator has already been emailed for an Event
    Delivery, so a retry re-notifies only those it failed for."""

    __tablename__: str = "platform_volume_email_receipt"
    __table_args__ = (
        sa.UniqueConstraint(
            "delivery_id", "recipient_email", name="uq_platform_volume_email_receipt_delivery_recipient"
        ),
    )

    delivery_id: UUID = SqlField(foreign_key="event_delivery.id", nullable=False, ondelete="CASCADE")
    recipient_email: str = SqlField(nullable=False, max_length=320)
