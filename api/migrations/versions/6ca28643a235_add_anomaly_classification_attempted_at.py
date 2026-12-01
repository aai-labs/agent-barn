"""Add when a check finished trying to classify each Anomaly

Revision ID: 6ca28643a235
Revises: 4010f1f2d1f1
Create Date: 2026-11-30

An alert waits until the check has finished trying to classify what it flagged, rather
than for a fixed time. Every existing Anomaly comes from a check that has long finished,
so each is marked as tried.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "6ca28643a235"
down_revision: str | Sequence[str] | None = "4010f1f2d1f1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("agent_anomaly", sa.Column("classification_attempted_at", sa.DateTime(timezone=True), nullable=True))
    op.execute("UPDATE agent_anomaly SET classification_attempted_at = updated_at")


def downgrade() -> None:
    op.drop_column("agent_anomaly", "classification_attempted_at")
