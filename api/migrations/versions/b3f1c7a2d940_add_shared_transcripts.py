"""Add Shared Transcripts

Revision ID: b3f1c7a2d940
Revises: 0e7a4c9bfd8d
Create Date: 2026-12-03

Shared Transcripts and their copied messages, the `shared_transcript.manage`
Permission, which Owners and Admins hold to list, rename and revoke any of the
Organization's Shared Transcripts, and the Agent Permission `agent.conversation.share`,
granted to the locked Agent Owner role, to share from an Agent's Conversations.
"""

from collections.abc import Sequence
from uuid import UUID

import sqlalchemy as sa
from alembic import op

revision: str = "b3f1c7a2d940"
down_revision: str | Sequence[str] | None = "0e7a4c9bfd8d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen here rather than imported: a migration must keep meaning what it meant when it
# shipped, whatever the catalogue in code says later.
SHARED_TRANSCRIPT_MANAGE_ID = UUID("81c2b029-90f8-406e-b4eb-2f1d5a0c3c18")
SHARED_TRANSCRIPT_MANAGE_KEY = "shared_transcript.manage"
AGENT_CONVERSATION_SHARE_ID = UUID("57b4d22d-71f3-4e49-9fd1-4330c6cd33e3")
AGENT_CONVERSATION_SHARE_KEY = "agent.conversation.share"
AGENT_OWNER_ROLE_ID = UUID("8f2a47ff-7caf-5ded-9027-4a16b85620b3")


def _with_catalogue_unlocked(*statements: sa.TextClause) -> None:
    """The Permission catalogue and the locked roles' grants are immutable by trigger; a
    migration is the one place allowed to change them, and it locks them again in the
    same transaction."""
    op.execute("ALTER TABLE permissions DISABLE TRIGGER trg_permission_catalogue_immutability")
    op.execute("ALTER TABLE agent_access_role_permissions DISABLE TRIGGER trg_system_agent_role_grant_immutability")
    for statement in statements:
        op.get_bind().execute(statement)
    op.execute("ALTER TABLE agent_access_role_permissions ENABLE TRIGGER trg_system_agent_role_grant_immutability")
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
        sa.Column("token_encrypted", sa.Text(), nullable=False),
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
        sa.Column("taken_down_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.Column("thread", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["shared_transcript_id"], ["shared_transcript.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("shared_transcript_id", "position", name="uq_shared_transcript_message_position"),
    )

    insert_permission = "INSERT INTO permissions (id, created_at, updated_at, key) VALUES (:id, now(), now(), :key) ON CONFLICT DO NOTHING"
    _with_catalogue_unlocked(
        sa.text(insert_permission).bindparams(id=SHARED_TRANSCRIPT_MANAGE_ID, key=SHARED_TRANSCRIPT_MANAGE_KEY),
        sa.text(insert_permission).bindparams(id=AGENT_CONVERSATION_SHARE_ID, key=AGENT_CONVERSATION_SHARE_KEY),
        sa.text(
            "INSERT INTO agent_access_role_permissions (role_id, permission_id) "
            "VALUES (:role_id, :permission_id) ON CONFLICT DO NOTHING"
        ).bindparams(role_id=AGENT_OWNER_ROLE_ID, permission_id=AGENT_CONVERSATION_SHARE_ID),
    )


def downgrade() -> None:
    _with_catalogue_unlocked(
        # Custom Agent Access Roles may also hold it; drop every grant of it.
        sa.text("DELETE FROM agent_access_role_permissions WHERE permission_id = :id").bindparams(
            id=AGENT_CONVERSATION_SHARE_ID
        ),
        sa.text("DELETE FROM permissions WHERE id IN (:manage, :share)").bindparams(
            manage=SHARED_TRANSCRIPT_MANAGE_ID, share=AGENT_CONVERSATION_SHARE_ID
        ),
    )
    op.drop_table("shared_transcript_message")
    op.drop_index("ix_shared_transcript_organization_created", table_name="shared_transcript")
    op.drop_index("ix_shared_transcript_agent", table_name="shared_transcript")
    op.drop_table("shared_transcript")
