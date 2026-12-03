"""Add acknowledging and resolving flagged activity

Revision ID: fb090be5dbcb
Revises: 870d30e44441
Create Date: 2026-11-27

Owners and Admins acknowledge and resolve Anomalies with a note; a resolution says
whether the activity was expected or a problem. Who did it is kept by id and by the
name they had, so the history still reads once they leave. The Organization's list of
all its Agents' flagged activity reads by Organization, newest first.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "fb090be5dbcb"
down_revision: str | Sequence[str] | None = "870d30e44441"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("agent_anomaly", sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "agent_anomaly",
        sa.Column("acknowledged_by_user_id", sa.Uuid(), sa.ForeignKey("user.id", ondelete="SET NULL"), nullable=True),
    )
    op.add_column("agent_anomaly", sa.Column("acknowledged_by_display", sa.Text(), nullable=True))
    op.add_column("agent_anomaly", sa.Column("acknowledgement_note", sa.Text(), nullable=True))
    op.add_column("agent_anomaly", sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "agent_anomaly",
        sa.Column("resolved_by_user_id", sa.Uuid(), sa.ForeignKey("user.id", ondelete="SET NULL"), nullable=True),
    )
    op.add_column("agent_anomaly", sa.Column("resolved_by_display", sa.Text(), nullable=True))
    op.add_column("agent_anomaly", sa.Column("resolution_outcome", sa.String(length=16), nullable=True))
    op.add_column("agent_anomaly", sa.Column("resolution_note", sa.Text(), nullable=True))
    op.create_check_constraint(
        "check_agent_anomaly_resolution_outcome",
        "agent_anomaly",
        "resolution_outcome IN ('EXPECTED', 'PROBLEM')",
    )
    op.create_check_constraint(
        "check_agent_anomaly_resolution_complete",
        "agent_anomaly",
        "(resolved_at IS NULL) = (resolution_outcome IS NULL)",
    )
    op.create_index("ix_agent_anomaly_organization_started", "agent_anomaly", ["organization_id", "started_at"])


def downgrade() -> None:
    op.drop_index("ix_agent_anomaly_organization_started", table_name="agent_anomaly")
    op.drop_constraint("check_agent_anomaly_resolution_complete", "agent_anomaly", type_="check")
    op.drop_constraint("check_agent_anomaly_resolution_outcome", "agent_anomaly", type_="check")
    for column in (
        "resolution_note",
        "resolution_outcome",
        "resolved_by_display",
        "resolved_by_user_id",
        "resolved_at",
        "acknowledgement_note",
        "acknowledged_by_display",
        "acknowledged_by_user_id",
        "acknowledged_at",
    ):
        op.drop_column("agent_anomaly", column)
