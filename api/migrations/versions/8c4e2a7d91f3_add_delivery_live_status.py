"""Add live status to Communication Deliveries

Revision ID: 8c4e2a7d91f3
Revises: 5f9b1bdba5cd
Create Date: 2026-12-07

What a runtime is doing for an inbound Web Chat turn while it is not writing the answer.
It is cleared when the turn completes.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "8c4e2a7d91f3"
down_revision: str | Sequence[str] | None = "5f9b1bdba5cd"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("communication_delivery", sa.Column("live_status", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("communication_delivery", "live_status")
