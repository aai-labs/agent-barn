"""Record the image and configuration version used at Agent start.

Revision ID: c936d6bf47a1
Revises: b7e4c19a2d58
"""

import sqlalchemy as sa
from alembic import op

revision: str = "c936d6bf47a1"
down_revision: str | None = "b7e4c19a2d58"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # A digest cannot identify the image or version. Leave old pods unknown and
    # keep the existing column for older API processes during rolling deploys.
    op.add_column("agent", sa.Column("running_runtime_image", sa.String(), nullable=True))
    op.add_column("agent", sa.Column("running_config_version", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("agent", "running_config_version")
    op.drop_column("agent", "running_runtime_image")
