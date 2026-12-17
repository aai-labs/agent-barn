"""Record when restore points move from their volumes into Garage

Revision ID: 45251a33fdb6
Revises: 14f9f177f487
Create Date: 2026-12-04

The retry backoff of a failed transfer counts from when it was last tried, and a moved
restore point keeps its old volume for a grace period counted from when it moved.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "45251a33fdb6"
down_revision: str | Sequence[str] | None = "14f9f177f487"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("agent_restore_point", sa.Column("transfer_attempted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("agent_restore_point", sa.Column("transferred_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    if bind.execute(
        sa.text(
            "SELECT 1 FROM agent_restore_point WHERE transfer_job_name IS NOT NULL "
            "OR (transferred_at IS NOT NULL AND pvc_name IS NOT NULL) LIMIT 1"
        )
    ).first():
        raise RuntimeError(
            "Restore points are being moved into Garage or still hold their old volumes; "
            "wait for the transfers and the volume grace period first"
        )
    op.drop_column("agent_restore_point", "transferred_at")
    op.drop_column("agent_restore_point", "transfer_attempted_at")
