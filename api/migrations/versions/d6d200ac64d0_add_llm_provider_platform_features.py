"""Add platform features to LLM provider connections

Revision ID: d6d200ac64d0
Revises: 58be5b1ae52e
Create Date: 2026-12-03

`llm_provider_connection.platform_features` says whether decisions, Agent Memory and Playbook
extraction may use the connection for every Organization, apart from its Provider Access. It is
off for a new connection, and turned on for OpenRouter and for every connection open to all
Organizations, the connections those features could use before.

The downgrade drops it.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d6d200ac64d0"
down_revision: str | Sequence[str] | None = "58be5b1ae52e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "llm_provider_connection"


def upgrade() -> None:
    op.add_column(_TABLE, sa.Column("platform_features", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.execute(f"UPDATE {_TABLE} SET platform_features = true WHERE organization_access = 'all' OR slug = 'openrouter'")


def downgrade() -> None:
    op.drop_column(_TABLE, "platform_features")
