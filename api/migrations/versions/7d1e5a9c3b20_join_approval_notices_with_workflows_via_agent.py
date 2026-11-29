"""Join the workflow approval notices history with the workflows-via-Agent history.

Revision ID: 7d1e5a9c3b20
Revises: 269e84ed2c3d, cb14de9a231b

No schema or data operations: preserves both independently applied histories.
"""

revision = "7d1e5a9c3b20"
down_revision = ("269e84ed2c3d", "cb14de9a231b")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
