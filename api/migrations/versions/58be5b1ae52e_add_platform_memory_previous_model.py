"""Add the previous Agent Memory model

Revision ID: 58be5b1ae52e
Revises: 583bde2f03d1
Create Date: 2026-12-02
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "58be5b1ae52e"
down_revision: str | Sequence[str] | None = "583bde2f03d1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("platform_memory_settings", sa.Column("previous_model", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("platform_memory_settings", "previous_model")
