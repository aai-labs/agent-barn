"""Add live text to Communication Deliveries

Revision ID: 5f9b1bdba5cd
Revises: b3f1c7a2d940
Create Date: 2026-12-07

The answer a runtime is still writing for an inbound Web Chat turn. It is cleared when
the turn posts a reply or completes.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "5f9b1bdba5cd"
down_revision: str | Sequence[str] | None = "b3f1c7a2d940"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("communication_delivery", sa.Column("live_text", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("communication_delivery", "live_text")
