"""join AF-493 agents md length with staging head

Revision ID: af2362d94b30
Revises: 5c2e8f1a7d34, e5cf3c9a7c31
Create Date: 2026-11-30 18:48:28.071504

"""

from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "af2362d94b30"
down_revision: str | tuple[str, ...] | None = ("5c2e8f1a7d34", "e5cf3c9a7c31")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
