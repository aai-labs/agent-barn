"""OpenClaw approval mode off

Revision ID: c5e81f3a7d42
Revises: b7d2e4f9a136
Create Date: 2026-12-22 00:00:00.000000

"""

import sqlalchemy as sa
from alembic import op

revision: str = "c5e81f3a7d42"
down_revision: str | None = "b7d2e4f9a136"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.execute(sa.text("UPDATE agent SET approval_mode = 'off' WHERE agent_type = 'openclaw'"))


def downgrade() -> None:
    op.execute(sa.text("UPDATE agent SET approval_mode = 'auto' WHERE agent_type = 'openclaw'"))
