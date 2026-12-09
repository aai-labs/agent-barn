"""Drop the Agent's start time

Revision ID: e5a9c3d7b2f4
Revises: d4e8a2c6f1b3
Create Date: 2026-12-08

Idle autostop now counts only an Agent's last activity, the "Last active" its card shows (a
Conversation Message either way or a successful model call), else when it was created. A start,
by a person or by the platform, is no longer use, so nothing reads `agent.started_at`.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e5a9c3d7b2f4"
down_revision: str | Sequence[str] | None = "d4e8a2c6f1b3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_column("agent", "started_at")


def downgrade() -> None:
    op.add_column("agent", sa.Column("started_at", sa.DateTime(timezone=True), nullable=True))
