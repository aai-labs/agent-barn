"""Join the workflows-via-Agent history with staging's latest head.

Revision ID: 2f13caf07d0d
Revises: 269e84ed2c3d, e5cf3c9a7c31

No schema or data operations: preserves both independently applied histories.
"""

revision = "2f13caf07d0d"
down_revision = ("269e84ed2c3d", "e5cf3c9a7c31")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
