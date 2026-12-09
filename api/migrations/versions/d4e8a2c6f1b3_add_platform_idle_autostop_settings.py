"""Add idle autostop for the platform

Revision ID: d4e8a2c6f1b3
Revises: c7d2e4f8a1b6
Create Date: 2026-12-08

Platform Administrators turn idle autostop on or off for every Organization and set the
longest idle window an Organization may choose. No row follows AGENT_IDLE_AUTOSTOP_ENABLED /
AGENT_IDLE_AUTOSTOP_DAYS, so nothing changes until one is saved.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d4e8a2c6f1b3"
down_revision: str | Sequence[str] | None = "c7d2e4f8a1b6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "platform_idle_autostop_settings",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("max_idle_days", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by", sa.Uuid(), sa.ForeignKey("user.id", ondelete="SET NULL"), nullable=True),
        sa.CheckConstraint("id = 1", name="ck_platform_idle_autostop_settings_singleton"),
        sa.CheckConstraint(
            "max_idle_days BETWEEN 1 AND 90", name="ck_platform_idle_autostop_settings_max_idle_days_range"
        ),
    )


def downgrade() -> None:
    op.drop_table("platform_idle_autostop_settings")
