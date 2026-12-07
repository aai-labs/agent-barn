"""Add generated titles to Web Chat threads

Revision ID: 3d7a9e2c5b14
Revises: 8c4e2a7d91f3
Create Date: 2026-12-07

A chat started after this revision is marked for a generated title when its first message
is sent; the title is requested once the Agent has replied, and a custom name still wins.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "3d7a9e2c5b14"
down_revision: str | Sequence[str] | None = "8c4e2a7d91f3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("web_chat_thread", sa.Column("title_wanted", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("web_chat_thread", sa.Column("title_requested_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("web_chat_thread", sa.Column("generated_title", sa.String(length=255), nullable=True))


def downgrade() -> None:
    op.drop_column("web_chat_thread", "generated_title")
    op.drop_column("web_chat_thread", "title_requested_at")
    op.drop_column("web_chat_thread", "title_wanted")
