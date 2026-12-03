"""Add quarantining an Agent for critical unusual activity

Revision ID: 0e7a4c9bfd8d
Revises: fb090be5dbcb
Create Date: 2026-11-27

An Agent with critical unusual activity is stopped and can't start until an Owner or
Admin resolves the activity and releases it. Kept apart from suspension, so a
quarantined Agent keeps its place in the Agent Limit and a tier hold and a quarantine
never lift each other.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0e7a4c9bfd8d"
down_revision: str | Sequence[str] | None = "fb090be5dbcb"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("agent", sa.Column("quarantined_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("agent", sa.Column("quarantined_by_anomaly_id", sa.Uuid(), nullable=True))


def downgrade() -> None:
    op.drop_column("agent", "quarantined_by_anomaly_id")
    op.drop_column("agent", "quarantined_at")
