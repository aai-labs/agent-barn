"""Keep the last schedules read from each Agent's pod

Revision ID: 45d01cdfea6f
Revises: 3d87eabae790
Create Date: 2026-12-16

An Agent's native schedules live only in its runtime's job store. Each read through its trigger
server is kept here, one row per Agent, so a read within 15 seconds is served from it and a
stopped Agent still shows its schedules. The table is new, so there is no data to migrate.
See docs/features/agent-schedules.md.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "45d01cdfea6f"
down_revision: str | Sequence[str] | None = "3d87eabae790"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "agent_schedule_snapshot",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("agent_id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("schedules", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(
            ["agent_id", "organization_id"],
            ["agent.id", "agent.organization_id"],
            name="fk_agent_schedule_snapshot_agent_organization",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("agent_id", name="uq_agent_schedule_snapshot_agent"),
    )


def downgrade() -> None:
    op.drop_table("agent_schedule_snapshot")
