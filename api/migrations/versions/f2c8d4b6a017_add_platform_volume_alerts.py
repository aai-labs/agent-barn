"""Alert Platform Administrators when platform storage is close to full

Revision ID: f2c8d4b6a017
Revises: d3a7c5e91f42
Create Date: 2026-12-10

AF-544. The level last alerted for each platform volume and node disk, and who has been
emailed for each delivery.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "f2c8d4b6a017"
down_revision: str | Sequence[str] | None = "d3a7c5e91f42"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "platform_volume_alert",
        sa.Column("key", sa.String(length=260), nullable=False),
        sa.Column("alerted_level", sa.String(length=16), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("key"),
    )
    op.create_table(
        "platform_volume_email_receipt",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("delivery_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("recipient_email", sa.String(length=320), nullable=False),
        sa.ForeignKeyConstraint(["delivery_id"], ["event_delivery.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "delivery_id", "recipient_email", name="uq_platform_volume_email_receipt_delivery_recipient"
        ),
    )


def downgrade() -> None:
    op.drop_table("platform_volume_email_receipt")
    op.drop_table("platform_volume_alert")
