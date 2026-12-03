"""merge heads

Revision ID: 583bde2f03d1
Revises: c0080b8aab42, ccf1daffb6a9
Create Date: 2026-12-02 08:58:18.871781

"""

from collections.abc import Sequence

revision: str = "583bde2f03d1"
down_revision: str | Sequence[str] | None = ("c0080b8aab42", "ccf1daffb6a9")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
