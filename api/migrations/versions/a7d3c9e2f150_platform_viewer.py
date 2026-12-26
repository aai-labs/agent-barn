"""platform viewer

Revision ID: a7d3c9e2f150
Revises: c5e81f3a7d42
Create Date: 2026-12-26 00:00:00.000000

A Platform Viewer reads the Platform Usage page and nothing else on the platform; see
docs/adr/2026-12-26-platform-viewers-read-usage-without-administering.md.
"""

import sqlalchemy as sa
from alembic import op

revision: str = "a7d3c9e2f150"
down_revision: str | None = "c5e81f3a7d42"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column(
        "user",
        sa.Column("is_platform_viewer", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("user", "is_platform_viewer")
