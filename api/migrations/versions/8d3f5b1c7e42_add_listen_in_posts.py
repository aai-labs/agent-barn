"""Add the posts Agents make on listening turns

Revision ID: 8d3f5b1c7e42
Revises: 88372a0a92ba
Create Date: 2026-12-31
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "8d3f5b1c7e42"
down_revision: str | Sequence[str] | None = "88372a0a92ba"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "listen_in_post",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("agent_id", sa.Uuid(), nullable=False),
        sa.Column("platform_key", sa.String(length=64), nullable=False),
        sa.Column("room_id", sa.String(length=255), nullable=False),
        sa.Column("conversation_id", sa.String(length=255), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["agent_id", "organization_id"],
            ["agent.id", "agent.organization_id"],
            name="fk_listen_in_post_agent_organization",
            ondelete="CASCADE",
        ),
    )
    op.create_index(
        "ix_listen_in_post_conversation_created",
        "listen_in_post",
        ["organization_id", "platform_key", "room_id", "conversation_id", "created_at"],
    )
    op.create_index("ix_listen_in_post_created", "listen_in_post", ["created_at"])


def downgrade() -> None:
    op.drop_table("listen_in_post")
