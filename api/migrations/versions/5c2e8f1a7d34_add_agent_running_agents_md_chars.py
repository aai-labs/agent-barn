"""Record the length of the AGENTS.md each running Agent was started with.

Revision ID: 5c2e8f1a7d34
Revises: 463f987cd60d
"""

import sqlalchemy as sa
from alembic import op

revision: str = "5c2e8f1a7d34"
down_revision: str | None = "463f987cd60d"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # Empty for Agents already running; it is recorded at their next start.
    op.add_column("agent", sa.Column("running_agents_md_chars", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("agent", "running_agents_md_chars")
