"""Add the platform-wide anomaly detection switch.

Revision ID: a71c3e5d9b24
Revises: 0e7a4c9bfd8d

Anomaly detection runs only while a Platform Administrator has it on, so it is off on
every environment until they turn it on. An Organization's own setting now counts as on
unless it was turned off, so `organization_anomaly_settings.enabled` defaults to true.
"""

import sqlalchemy as sa
from alembic import op

revision = "a71c3e5d9b24"
down_revision = "0e7a4c9bfd8d"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "platform_anomaly_settings",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by", sa.Uuid(), sa.ForeignKey("user.id", ondelete="SET NULL"), nullable=True),
        sa.CheckConstraint("id = 1", name="ck_platform_anomaly_settings_singleton"),
    )


def downgrade():
    op.drop_table("platform_anomaly_settings")
