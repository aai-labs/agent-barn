"""add agent failure and crash state

Revision ID: b5d1f7c3e092
Revises: e7b2d4f8a916
Create Date: 2026-12-16

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b5d1f7c3e092"
down_revision: str | None = "e7b2d4f8a916"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("agent", sa.Column("failure_emailed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "agent",
        sa.Column("exits_seen_until", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.add_column("agent", sa.Column("unready_since", sa.DateTime(timezone=True), nullable=True))
    op.add_column("agent", sa.Column("crashed_since", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    for column in (
        "crashed_since",
        "unready_since",
        "exits_seen_until",
        "failure_emailed_at",
    ):
        op.drop_column("agent", column)
