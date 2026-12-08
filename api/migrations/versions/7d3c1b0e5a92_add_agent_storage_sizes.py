"""Add the Agent Storage Size catalog, seeded with the volume every Agent has today

Revision ID: 7d3c1b0e5a92
Revises: c5a1e7d3b9f2
Create Date: 2026-11-29

AF-488: a platform-managed catalog of the volume sizes an Agent can get, apart from Agent
Sizes. One row is seeded, "Standard", as the default, at the 1Gi the builder hard-coded until
now, so every Agent keeps the volume it has. A size is whole gibibytes, so a claim requests
exactly it. The database keeps the catalog usable on its own: positive whole-gibibyte sizes,
unique names, at most one default (a partial unique index), and a default that is always
enabled.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "7d3c1b0e5a92"
down_revision: str | Sequence[str] | None = "c5a1e7d3b9f2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "agent_storage_sizes"
_STANDARD_ID = "00000000-0000-7000-8000-00000000d15c"
_GIB = 1024**3


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("storage_bytes", sa.BigInteger(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.CheckConstraint("storage_bytes > 0", name="ck_agent_storage_sizes_storage_positive"),
        sa.CheckConstraint(f"storage_bytes % {_GIB} = 0", name="ck_agent_storage_sizes_whole_gibibytes"),
        sa.CheckConstraint("enabled OR NOT is_default", name="ck_agent_storage_sizes_default_enabled"),
    )
    # Names are unique whatever their case, so two saves at once can't add "Large" and "large".
    op.create_index("uq_agent_storage_sizes_name_lower", _TABLE, [sa.text("lower(name)")], unique=True)
    op.create_index(
        "uq_agent_storage_sizes_default",
        _TABLE,
        ["is_default"],
        unique=True,
        postgresql_where=sa.text("is_default"),
    )
    op.execute(
        sa.text(
            f"""
            INSERT INTO {_TABLE} (id, created_at, updated_at, name, storage_bytes, enabled, is_default, sort_order)
            VALUES ('{_STANDARD_ID}', now(), now(), 'Standard', {1 * _GIB}, true, true, 0)
            """
        )
    )


def downgrade() -> None:
    op.drop_index("uq_agent_storage_sizes_default", table_name=_TABLE)
    op.drop_index("uq_agent_storage_sizes_name_lower", table_name=_TABLE)
    op.drop_table(_TABLE)
