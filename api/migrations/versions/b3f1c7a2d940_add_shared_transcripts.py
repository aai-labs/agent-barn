"""Add Shared Transcripts

Revision ID: b3f1c7a2d940
Revises: 58be5b1ae52e
Create Date: 2026-12-03
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b3f1c7a2d940"
down_revision: str | Sequence[str] | None = "58be5b1ae52e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "shared_transcript",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("agent_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("agent_name", sa.String(length=255), nullable=False),
        sa.Column("platform_key", sa.String(length=64), nullable=False),
        sa.Column("source_kind", sa.String(length=32), nullable=False),
        sa.Column("source_connection_id", sa.Uuid(), nullable=True),
        sa.Column("source_channel_id", sa.String(length=512), nullable=False),
        sa.Column("source_thread_id", sa.String(length=512), nullable=True),
        sa.Column("message_count", sa.Integer(), nullable=False),
        sa.Column("view_count", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("shared_by_user_id", sa.Uuid(), nullable=False),
        sa.Column("shared_by_display", sa.String(length=320), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_by_user_id", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(["agent_id"], ["agent.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["organization_id"], ["organization.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash", name="uq_shared_transcript_token_hash"),
    )
    op.create_index("ix_shared_transcript_agent", "shared_transcript", ["agent_id"])
    op.create_index("ix_shared_transcript_organization_created", "shared_transcript", ["organization_id", "created_at"])
    op.create_table(
        "shared_transcript_message",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("shared_transcript_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("from_agent", sa.Boolean(), nullable=False),
        sa.Column("sender_label", sa.String(length=320), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["shared_transcript_id"], ["shared_transcript.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("shared_transcript_id", "position", name="uq_shared_transcript_message_position"),
    )


def downgrade() -> None:
    op.drop_table("shared_transcript_message")
    op.drop_index("ix_shared_transcript_organization_created", table_name="shared_transcript")
    op.drop_index("ix_shared_transcript_agent", table_name="shared_transcript")
    op.drop_table("shared_transcript")
