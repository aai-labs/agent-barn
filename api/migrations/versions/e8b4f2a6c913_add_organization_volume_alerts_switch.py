"""Let an Organization turn off the emails about its Agents' storage

Revision ID: e8b4f2a6c913
Revises: d3a7c5e91f42
Create Date: 2026-12-10

AF-543. NULL is on: every existing Organization keeps getting the emails until it turns them
off in Agent Settings.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e8b4f2a6c913"
down_revision: str | Sequence[str] | None = "d3a7c5e91f42"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("organization_agent_settings", sa.Column("volume_alerts_enabled", sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column("organization_agent_settings", "volume_alerts_enabled")
