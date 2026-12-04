"""Persist the platform default model chosen by Platform Administrators.

Revision ID: c0080b8aab42
Revises: e5cf3c9a7c31
"""

import sqlalchemy as sa
from alembic import op

revision: str = "c0080b8aab42"
down_revision: str | None = "e5cf3c9a7c31"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "platform_agent_settings",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("model", sa.String(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by", sa.Uuid(), sa.ForeignKey("user.id", ondelete="SET NULL"), nullable=True),
        sa.CheckConstraint("id = 1", name="ck_platform_agent_settings_singleton"),
    )


def downgrade() -> None:
    op.drop_table("platform_agent_settings")
