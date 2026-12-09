"""Count how often the resume sweep has taken over an Agent's storage move

Revision ID: b6e1d4a8c372
Revises: 8c5d3e1f9a24
Create Date: 2026-12-08

AF-500. A storage move whose process died is finished by a CronJob sweep rather than waiting for
someone to press Finish. The sweep tries a move a few times, then leaves it: this counts its
tries. Every existing move starts at 0.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b6e1d4a8c372"
down_revision: str | Sequence[str] | None = "8c5d3e1f9a24"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "agent",
        sa.Column("storage_move_auto_resumes", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("agent", "storage_move_auto_resumes")
