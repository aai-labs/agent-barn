"""Join the approval notices for steps and initiators history with staging.

Revision ID: a4b5b3f75e2e
Revises: e4b7c2a91d53, e5cf3c9a7c31

No schema or data operations: preserves both independently applied histories.
"""

revision = "a4b5b3f75e2e"
down_revision = ("e4b7c2a91d53", "e5cf3c9a7c31")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
