"""Keep the applied runtime change IDs alongside the image during rolling upgrades."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "e7193a28bf04"
down_revision = "c936d6bf47a1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("agent", sa.Column("running_runtime_manifest", JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("agent", "running_runtime_manifest")
