"""Join the approval notices for steps and initiators history with the workflows-via-Agent head.

Revision ID: cedffd50dc9e
Revises: e4b7c2a91d53, 2f13caf07d0d

No schema or data operations: preserves both independently applied histories.
"""

revision = "cedffd50dc9e"
down_revision = ("e4b7c2a91d53", "2f13caf07d0d")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
