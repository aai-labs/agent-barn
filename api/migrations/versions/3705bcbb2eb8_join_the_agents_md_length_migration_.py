"""join the AGENTS.md length migration with staging head

Revision ID: 3705bcbb2eb8
Revises: af2362d94b30, c4e81d07a6f3
Create Date: 2026-12-04 16:58:24.421476

"""

from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "3705bcbb2eb8"
down_revision: str | tuple[str, ...] | None = ("af2362d94b30", "c4e81d07a6f3")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
