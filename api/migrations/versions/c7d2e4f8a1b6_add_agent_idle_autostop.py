"""Add Agent idle autostop

Revision ID: c7d2e4f8a1b6
Revises: b3f1c7a2d940
Create Date: 2026-12-08

`agent.started_at`, when the Agent's current pod was started, and the Organization's own
idle autostop choices on `organization_agent_settings` (NULL follows the platform).

Every Agent running now is given `started_at = now()`: the start time of an Agent that
started before this column existed is not recorded anywhere, and counting from now gives
each of them a full idle window before the first sweep can stop it.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c7d2e4f8a1b6"
down_revision: str | Sequence[str] | None = "b3f1c7a2d940"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("agent", sa.Column("started_at", sa.DateTime(timezone=True), nullable=True))
    op.execute("UPDATE agent SET started_at = now() WHERE status = 'RUNNING' AND deleted_at IS NULL")
    op.add_column("organization_agent_settings", sa.Column("idle_autostop_enabled", sa.Boolean(), nullable=True))
    op.add_column("organization_agent_settings", sa.Column("idle_autostop_days", sa.Integer(), nullable=True))
    op.create_check_constraint(
        "check_idle_autostop_days_range",
        "organization_agent_settings",
        "idle_autostop_days IS NULL OR idle_autostop_days BETWEEN 1 AND 90",
    )


def downgrade() -> None:
    op.drop_constraint("check_idle_autostop_days_range", "organization_agent_settings", type_="check")
    op.drop_column("organization_agent_settings", "idle_autostop_days")
    op.drop_column("organization_agent_settings", "idle_autostop_enabled")
    op.drop_column("agent", "started_at")
