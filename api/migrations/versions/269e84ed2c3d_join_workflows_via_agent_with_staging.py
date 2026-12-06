"""Join the workflows-via-Agent history with staging's.

Revision ID: 269e84ed2c3d
Revises: 035c4a6f2c07, 463f987cd60d

No schema or data operations: preserves both independently applied histories.
"""

revision = "269e84ed2c3d"
down_revision = ("035c4a6f2c07", "463f987cd60d")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
