"""add template_check_dismissal table

Revision ID: c4e9a1d7b635
Revises: b2b51d970845
Create Date: 2026-12-15

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "c4e9a1d7b635"
down_revision: str | None = "b2b51d970845"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "template_check_dismissal",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("template_key", sa.String(length=255), nullable=False),
        sa.Column("file", sa.String(length=64), nullable=False),
        sa.Column("rule_id", sa.String(length=64), nullable=False),
        sa.Column("quote", sa.Text(), nullable=False),
        sa.Column("dismissed_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["organization_id"], ["organization.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["dismissed_by"], ["user.id"], ondelete="SET NULL"),
    )
    op.create_index(
        "ix_template_check_dismissal_template",
        "template_check_dismissal",
        ["organization_id", "template_key"],
    )


def downgrade() -> None:
    op.drop_index("ix_template_check_dismissal_template", table_name="template_check_dismissal")
    op.drop_table("template_check_dismissal")
