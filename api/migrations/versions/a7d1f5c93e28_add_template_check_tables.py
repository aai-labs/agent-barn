"""add template_check and template_check_key tables

Revision ID: a7d1f5c93e28
Revises: d3f8b1a6c274
Create Date: 2026-12-14

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a7d1f5c93e28"
down_revision: str | None = "d3f8b1a6c274"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

template_check_status_enum = postgresql.ENUM(
    "QUEUED",
    "RUNNING",
    "SUCCEEDED",
    "FAILED",
    name="templatecheckstatus",
    create_type=False,
)


def upgrade() -> None:
    template_check_status_enum.create(op.get_bind(), checkfirst=True)

    op.create_table(
        "template_check",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("template_key", sa.String(length=255), nullable=False),
        sa.Column("input_hash", sa.String(length=64), nullable=False),
        sa.Column("status", template_check_status_enum, server_default="QUEUED", nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column(
            "conflicts",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("model", sa.String(length=200), nullable=True),
        sa.Column("cost_usd", sa.Numeric(20, 12), nullable=True),
        sa.Column("queued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["organization_id"], ["organization.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "organization_id",
            "template_key",
            "input_hash",
            name="uq_template_check_input",
            postgresql_nulls_not_distinct=True,
        ),
    )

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
    op.drop_table("template_check")
    template_check_status_enum.drop(op.get_bind(), checkfirst=True)
