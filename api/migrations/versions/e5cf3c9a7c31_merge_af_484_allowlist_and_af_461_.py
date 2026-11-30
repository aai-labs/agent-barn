"""merge AF-484 allowlist and AF-461 workflow settings heads

Revision ID: e5cf3c9a7c31
Revises: 463f987cd60d, e5c2a9d4b7f1
Create Date: 2026-11-30 09:04:58.583346

"""

from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "e5cf3c9a7c31"
down_revision: str | tuple[str, ...] | None = ("463f987cd60d", "e5c2a9d4b7f1")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
