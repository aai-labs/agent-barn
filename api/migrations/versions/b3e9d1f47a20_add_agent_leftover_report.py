"""Keep the last leftover report of each namespace

Revision ID: b3e9d1f47a20
Revises: a7d3c9e2f150
Create Date: 2026-12-30

The environment health page shows the ConfigMaps and Secrets the daily leftover report found,
since it may not list them itself; see docs/features/agents.md#leftover-report.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "b3e9d1f47a20"
down_revision: str | None = "a7d3c9e2f150"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "agent_leftover_report",
        sa.Column("namespace", sa.String(length=63), nullable=False),
        sa.Column("ran_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("agents", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.PrimaryKeyConstraint("namespace"),
    )


def downgrade() -> None:
    op.drop_table("agent_leftover_report")
