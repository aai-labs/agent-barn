"""Let Organizations choose an Agent Storage Size

Revision ID: 9b4e2f6a1c83
Revises: 7d3c1b0e5a92
Create Date: 2026-11-30

AF-488. A Platform Administrator allows an Organization a set of storage sizes
(`organization_agent_storage_sizes`; no rows means it cannot choose, and the default is
always choosable without a row). An Agent records the storage size chosen for it
(`agent.agent_storage_size_id`, NULL following the platform default, which a Platform
Administrator's override marks with `agent_storage_size_set_by_platform`) and what its volume
asks for (`agent.provisioned_storage_bytes`, NULL until it is next read at a start).

Every existing Agent gets a NULL choice, so it keeps the seeded 1Gi default. Choosing a size
reuses `agent.size.manage`, so no Permission is added.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "9b4e2f6a1c83"
down_revision: str | Sequence[str] | None = "7d3c1b0e5a92"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "organization_agent_storage_sizes",
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("agent_storage_size_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(["organization_id"], ["organization.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["agent_storage_size_id"], ["agent_storage_sizes.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("organization_id", "agent_storage_size_id"),
    )
    # The primary key serves lookups by Organization; this serves "who allows this size".
    op.create_index(
        "ix_organization_agent_storage_sizes_agent_storage_size_id",
        "organization_agent_storage_sizes",
        ["agent_storage_size_id"],
    )

    op.add_column("agent", sa.Column("agent_storage_size_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "agent_agent_storage_size_id_fkey",
        "agent",
        "agent_storage_sizes",
        ["agent_storage_size_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    # Deleting a size asks whether any Agent references it.
    op.create_index("ix_agent_agent_storage_size_id", "agent", ["agent_storage_size_id"])
    op.add_column(
        "agent",
        sa.Column("agent_storage_size_set_by_platform", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("agent", sa.Column("provisioned_storage_bytes", sa.BigInteger(), nullable=True))


def downgrade() -> None:
    op.drop_column("agent", "provisioned_storage_bytes")
    op.drop_column("agent", "agent_storage_size_set_by_platform")
    op.drop_index("ix_agent_agent_storage_size_id", table_name="agent")
    op.drop_constraint("agent_agent_storage_size_id_fkey", "agent", type_="foreignkey")
    op.drop_column("agent", "agent_storage_size_id")

    op.drop_index(
        "ix_organization_agent_storage_sizes_agent_storage_size_id", table_name="organization_agent_storage_sizes"
    )
    op.drop_table("organization_agent_storage_sizes")
