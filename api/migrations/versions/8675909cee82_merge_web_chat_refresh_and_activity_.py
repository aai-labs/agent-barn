"""Join the Web Chat refresh history and staging's activity review history.

Revision ID: 8675909cee82
Revises: 3d7a9e2c5b14, c5a1e7d3b9f2

No schema or data operations: preserves both independently applied histories.
"""

revision = "8675909cee82"
down_revision = ("3d7a9e2c5b14", "c5a1e7d3b9f2")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
