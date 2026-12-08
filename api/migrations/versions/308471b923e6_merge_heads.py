"""Join the Web Chat history and staging's Agent Storage Size history.

Revision ID: 308471b923e6
Revises: 8675909cee82, 9b4e2f6a1c83

No schema or data operations: preserves both independently applied histories.
"""

revision = "308471b923e6"
down_revision = ("8675909cee82", "9b4e2f6a1c83")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
