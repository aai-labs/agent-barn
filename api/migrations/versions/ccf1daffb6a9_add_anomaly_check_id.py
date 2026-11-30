"""Add the check that started each Anomaly

Revision ID: ccf1daffb6a9
Revises: 6ca28643a235
Create Date: 2026-11-30

The alert Event names the check rather than listing each Anomaly, so its payload stays
small however much one check finds. Existing Anomalies predate alerts and have no check.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "ccf1daffb6a9"
down_revision: str | Sequence[str] | None = "6ca28643a235"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("agent_anomaly", sa.Column("check_id", sa.Uuid(), nullable=True))
    op.create_index("ix_agent_anomaly_check_id", "agent_anomaly", ["check_id"])


def downgrade() -> None:
    op.drop_index("ix_agent_anomaly_check_id", table_name="agent_anomaly")
    op.drop_column("agent_anomaly", "check_id")
