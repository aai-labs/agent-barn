"""Record how much a restore point's files take once restored

Revision ID: 4f1a8c2d6e07
Revises: 308471b923e6
Create Date: 2026-12-03

AF-500. The capture Job now reports, beside the compressed archive size, what extracting the
archive writes to a volume (`content_bytes`). Moving an Agent to a smaller volume reads it to
tell whether its files fit. Restore points captured before this have no measurement and stay
NULL.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "4f1a8c2d6e07"
down_revision: str | Sequence[str] | None = "308471b923e6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("agent_restore_point", sa.Column("content_bytes", sa.BigInteger(), nullable=True))


def downgrade() -> None:
    op.drop_column("agent_restore_point", "content_bytes")
