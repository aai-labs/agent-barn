"""template checks and their keys belong to an organization or the platform

Revision ID: a7d1f5c93e28
Revises: f4c8e2d7a913
Create Date: 2026-12-14

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a7d1f5c93e28"
down_revision: str | None = "f4c8e2d7a913"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("template_check", sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key(
        "fk_template_check_organization_id",
        "template_check",
        "organization",
        ["organization_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.drop_constraint("uq_template_check_input", "template_check", type_="unique")
    op.create_unique_constraint(
        "uq_template_check_input",
        "template_check",
        ["organization_id", "template_key", "input_hash"],
        postgresql_nulls_not_distinct=True,
    )

    op.drop_table("template_check_key")
    op.create_table(
        "template_check_key",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("key_encrypted", sa.String(), nullable=False),
        sa.Column("key_hash", sa.String(length=64), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["organization_id"], ["organization.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "organization_id", name="uq_template_check_key_organization", postgresql_nulls_not_distinct=True
        ),
    )


def downgrade() -> None:
    op.drop_table("template_check_key")
    op.create_table(
        "template_check_key",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("key_encrypted", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("id = 1", name="ck_template_check_key_singleton"),
    )

    op.execute("DELETE FROM template_check WHERE organization_id IS NOT NULL")
    op.drop_constraint("uq_template_check_input", "template_check", type_="unique")
    op.create_unique_constraint("uq_template_check_input", "template_check", ["template_key", "input_hash"])
    op.drop_constraint("fk_template_check_organization_id", "template_check", type_="foreignkey")
    op.drop_column("template_check", "organization_id")
