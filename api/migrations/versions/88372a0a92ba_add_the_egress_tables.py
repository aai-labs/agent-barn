"""Add the egress proxy's tables: modes, Agent tokens and destinations

Revision ID: 88372a0a92ba
Revises: aeea5171eb63
Create Date: 2026-12-29

No existing Organization gets a row, and no row means the mode is Off.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.schema import SchemaItem

revision: str = "88372a0a92ba"
down_revision: str | Sequence[str] | None = "aeea5171eb63"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_MODE_CHECK = "mode IN ('OFF', 'WATCH')"


def _base_columns() -> list[SchemaItem]:
    return [
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    ]


def _agent_columns(table: str) -> list[SchemaItem]:
    return [
        *_base_columns(),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("agent_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["agent_id", "organization_id"],
            ["agent.id", "agent.organization_id"],
            name=f"fk_{table}_agent_organization",
            ondelete="CASCADE",
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "organization_egress_settings",
        *_base_columns(),
        sa.Column("organization_id", sa.Uuid(), sa.ForeignKey("organization.id", ondelete="CASCADE"), nullable=False),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.UniqueConstraint("organization_id", name="uq_organization_egress_settings_organization"),
        sa.CheckConstraint(_MODE_CHECK, name="ck_organization_egress_settings_mode"),
    )
    op.create_table(
        "agent_egress_token",
        *_agent_columns("agent_egress_token"),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("generation", sa.Uuid(), nullable=False),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.UniqueConstraint("agent_id", name="uq_agent_egress_token_agent"),
        sa.UniqueConstraint("token_hash", name="uq_agent_egress_token_hash"),
        sa.CheckConstraint(_MODE_CHECK, name="ck_agent_egress_token_mode"),
    )
    op.create_table(
        "agent_egress_destination",
        *_agent_columns("agent_egress_destination"),
        sa.Column("host", sa.String(length=253), nullable=False),
        sa.Column("provider", sa.String(length=50), nullable=True),
        sa.Column("route", sa.String(length=16), nullable=False),
        sa.Column("outcome", sa.String(length=16), nullable=False),
        sa.Column("hour", sa.DateTime(timezone=True), nullable=False),
        sa.Column("connections", sa.BigInteger(), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "agent_id",
            "hour",
            "host",
            "provider",
            "route",
            "outcome",
            name="uq_agent_egress_destination_agent_hour",
            postgresql_nulls_not_distinct=True,
        ),
        sa.CheckConstraint("route IN ('PROXY', 'GATEWAY')", name="ck_agent_egress_destination_route"),
        sa.CheckConstraint("outcome IN ('ALLOWED', 'REFUSED')", name="ck_agent_egress_destination_outcome"),
        sa.CheckConstraint("connections > 0", name="ck_agent_egress_destination_connections_positive"),
    )
    op.create_index(
        "ix_agent_egress_destination_organization_hour", "agent_egress_destination", ["organization_id", "hour"]
    )


def downgrade() -> None:
    op.drop_table("agent_egress_destination")
    op.drop_table("agent_egress_token")
    op.drop_table("organization_egress_settings")
