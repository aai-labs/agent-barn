"""Join the workflows-from-Agents history with the staging head.

Revision ID: 52b9adb39b9c
Revises: 0278405162d2, c4e81d07a6f3

No schema or data operations: preserves both independently applied histories.
"""

revision = "52b9adb39b9c"
down_revision = ("0278405162d2", "c4e81d07a6f3")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
