"""Record how full each Agent's volume is and the level last alerted

Revision ID: d3a7c5e91f42
Revises: a7c3e9f41b28
Create Date: 2026-12-10

AF-543. The volume alerts CronJob records each Agent's volume figures for its storage tile and
notice, and the highest level alerted so each level is emailed once. Every existing Agent
starts unmeasured and unalerted.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d3a7c5e91f42"
down_revision: str | Sequence[str] | None = "a7c3e9f41b28"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("agent", sa.Column("volume_used_bytes", sa.BigInteger(), nullable=True))
    op.add_column("agent", sa.Column("volume_available_bytes", sa.BigInteger(), nullable=True))
    op.add_column("agent", sa.Column("volume_measured_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("agent", sa.Column("volume_not_measured", sa.String(length=32), nullable=True))
    op.add_column("agent", sa.Column("volume_alerted_level", sa.String(length=16), nullable=True))


def downgrade() -> None:
    for column in (
        "volume_alerted_level",
        "volume_not_measured",
        "volume_measured_at",
        "volume_available_bytes",
        "volume_used_bytes",
    ):
        op.drop_column("agent", column)
