"""add agent_id to template_check and template_check_dismissal

Revision ID: e7b2d4f8a916
Revises: c4e9a1d7b635
Create Date: 2026-12-15

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "e7b2d4f8a916"
down_revision: str | None = "c4e9a1d7b635"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("template_check", "template_check_dismissal")


def upgrade() -> None:
    for table in TABLES:
        op.add_column(table, sa.Column("agent_id", postgresql.UUID(as_uuid=True), nullable=True))
        op.create_foreign_key(f"fk_{table}_agent", table, "agent", ["agent_id"], ["id"], ondelete="CASCADE")
        op.create_index(f"ix_{table}_agent", table, ["agent_id"])
    op.drop_constraint("uq_template_check_input", "template_check", type_="unique")
    op.create_unique_constraint(
        "uq_template_check_input",
        "template_check",
        ["organization_id", "template_key", "input_hash", "agent_id"],
        postgresql_nulls_not_distinct=True,
    )


def downgrade() -> None:
    for table in TABLES:
        op.execute(sa.text(f"DELETE FROM {table} WHERE agent_id IS NOT NULL"))
    op.drop_constraint("uq_template_check_input", "template_check", type_="unique")
    op.create_unique_constraint(
        "uq_template_check_input",
        "template_check",
        ["organization_id", "template_key", "input_hash"],
        postgresql_nulls_not_distinct=True,
    )
    for table in TABLES:
        op.drop_index(f"ix_{table}_agent", table_name=table)
        op.drop_constraint(f"fk_{table}_agent", table, type_="foreignkey")
        op.drop_column(table, "agent_id")
