"""Add the state of an Agent's storage move

Revision ID: 8c5d3e1f9a24
Revises: 4f1a8c2d6e07
Create Date: 2026-12-04

AF-500. A smaller storage size moves the Agent's data to a new volume: the Agent is stopped,
its files are captured as a restore point (origin PRE_STORAGE_MOVE), the volume is created
again at the new size and the files restored onto it. The move runs in the background and
records its heartbeat, the step it has reached, the size it is for and how it ended on the
Agent, as a managed update does. Every existing Agent has no move.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "8c5d3e1f9a24"
down_revision: str | Sequence[str] | None = "4f1a8c2d6e07"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(sa.text("ALTER TYPE restorepointorigin ADD VALUE IF NOT EXISTS 'PRE_STORAGE_MOVE'"))

    op.add_column("agent", sa.Column("storage_move_heartbeat_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("agent", sa.Column("storage_move_step", sa.String(20), nullable=True))
    op.add_column("agent", sa.Column("storage_move_target_size_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "agent_storage_move_target_size_id_fkey",
        "agent",
        "agent_storage_sizes",
        ["storage_move_target_size_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.add_column(
        "agent",
        sa.Column("storage_move_by_platform", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "agent",
        sa.Column("storage_move_restart", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("agent", sa.Column("storage_move_outcome", sa.String(20), nullable=True))
    op.add_column("agent", sa.Column("storage_move_restore_point_id", sa.Uuid(), nullable=True))
    op.add_column("agent", sa.Column("storage_move_failure_reason", sa.String(500), nullable=True))


def downgrade() -> None:
    op.drop_column("agent", "storage_move_failure_reason")
    op.drop_column("agent", "storage_move_restore_point_id")
    op.drop_column("agent", "storage_move_outcome")
    op.drop_column("agent", "storage_move_restart")
    op.drop_column("agent", "storage_move_by_platform")
    op.drop_constraint("agent_storage_move_target_size_id_fkey", "agent", type_="foreignkey")
    op.drop_column("agent", "storage_move_target_size_id")
    op.drop_column("agent", "storage_move_step")
    op.drop_column("agent", "storage_move_heartbeat_at")
    # PostgreSQL has no DROP VALUE, so 'PRE_STORAGE_MOVE' stays on restorepointorigin.
