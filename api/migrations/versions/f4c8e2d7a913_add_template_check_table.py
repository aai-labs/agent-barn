"""add template_check and template_check_key tables

Revision ID: f4c8e2d7a913
Revises: d3f8b1a6c274
Create Date: 2026-12-14

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "f4c8e2d7a913"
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
        sa.UniqueConstraint("template_key", "input_hash", name="uq_template_check_input"),
    )

    op.create_table(
        "template_check_key",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("key_encrypted", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("id = 1", name="ck_template_check_key_singleton"),
    )


def downgrade() -> None:
    op.drop_table("template_check_key")
    op.drop_table("template_check")
    template_check_status_enum.drop(op.get_bind(), checkfirst=True)
