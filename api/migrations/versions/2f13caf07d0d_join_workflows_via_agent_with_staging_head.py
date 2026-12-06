"""Join the run chat origin migration with the workflows-via-Agent history, which follows Slack Links.

Revision ID: 2f13caf07d0d
Revises: 269e84ed2c3d, 8f8ee3274532

No schema or data operations: preserves both independently applied histories.
"""

revision = "2f13caf07d0d"
down_revision = ("269e84ed2c3d", "8f8ee3274532")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
