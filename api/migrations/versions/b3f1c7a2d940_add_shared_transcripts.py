"""Add Shared Transcripts

Revision ID: b3f1c7a2d940
Revises: 58be5b1ae52e
Create Date: 2026-12-03

Shared Transcripts and their copied messages, and the `shared_transcript.manage`
Permission, which Owners and Admins hold to list, rename and revoke any of the
Organization's Shared Transcripts.
"""

from collections.abc import Sequence
from uuid import UUID

import sqlalchemy as sa
from alembic import op

revision: str = "b3f1c7a2d940"
down_revision: str | Sequence[str] | None = "58be5b1ae52e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen here rather than imported: a migration must keep meaning what it meant when it
# shipped, whatever the catalogue in code says later.
SHARED_TRANSCRIPT_MANAGE_ID = UUID("81c2b029-90f8-406e-b4eb-2f1d5a0c3c18")
SHARED_TRANSCRIPT_MANAGE_KEY = "shared_transcript.manage"


def _with_catalogue_unlocked(statement: sa.TextClause, **params: object) -> None:
    """The Permission catalogue is immutable by trigger; a migration is the one place
    allowed to change it, and it locks it again in the same transaction."""
    op.execute("ALTER TABLE permissions DISABLE TRIGGER trg_permission_catalogue_immutability")
    op.get_bind().execute(statement, params)
    op.execute("ALTER TABLE permissions ENABLE TRIGGER trg_permission_catalogue_immutability")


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

    _with_catalogue_unlocked(
        sa.text(
            "INSERT INTO permissions (id, created_at, updated_at, key) "
            "VALUES (:id, now(), now(), :key) ON CONFLICT DO NOTHING"
        ),
        id=SHARED_TRANSCRIPT_MANAGE_ID,
        key=SHARED_TRANSCRIPT_MANAGE_KEY,
    )


def downgrade() -> None:
    _with_catalogue_unlocked(sa.text("DELETE FROM permissions WHERE id = :id"), id=SHARED_TRANSCRIPT_MANAGE_ID)
    op.drop_table("shared_transcript_message")
    op.drop_index("ix_shared_transcript_organization_created", table_name="shared_transcript")
    op.drop_index("ix_shared_transcript_agent", table_name="shared_transcript")
    op.drop_table("shared_transcript")
