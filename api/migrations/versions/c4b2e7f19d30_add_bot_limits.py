"""Add the Bot Limit: how many Bots each Parent Agent may hold.

Revision ID: c4b2e7f19d30
Revises: a7c3e9f41b28
Create Date: 2026-12-10

Set like the Agent Limit: an Organization's own `bot_limit`, else its Tier's, else the
platform's `default_bot_limit`. Every layer starts at the 5 Bots a Parent Agent could hold
until now, except the none Tier, which grants nothing. A Bot's slot may now reach 10, the
most the pod's port layout serves: trigger ports 8101-8110 below the live ports 8111-8120.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c4b2e7f19d30"
down_revision: str | Sequence[str] | None = "a7c3e9f41b28"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("organization", sa.Column("bot_limit", sa.Integer(), nullable=True))
    op.create_check_constraint(
        "check_bot_limit_in_range", "organization", "bot_limit IS NULL OR bot_limit BETWEEN 0 AND 10"
    )

    op.add_column("tier", sa.Column("bot_limit", sa.Integer(), nullable=False, server_default="5"))
    op.create_check_constraint("ck_tier_bot_limit_in_range", "tier", "bot_limit BETWEEN 0 AND 10")
    op.execute("UPDATE tier SET bot_limit = 0 WHERE activation = 'none'")

    op.add_column(
        "platform_organization_settings",
        sa.Column("default_bot_limit", sa.Integer(), nullable=False, server_default="5"),
    )
    op.create_check_constraint(
        "ck_platform_organization_settings_default_bot_limit_in_range",
        "platform_organization_settings",
        "default_bot_limit BETWEEN 0 AND 10",
    )

    op.drop_constraint("ck_agent_bot_slot_range", "agent", type_="check")
    op.create_check_constraint("ck_agent_bot_slot_range", "agent", "bot_slot IS NULL OR bot_slot BETWEEN 1 AND 10")


def downgrade() -> None:
    op.drop_constraint("ck_agent_bot_slot_range", "agent", type_="check")
    op.create_check_constraint("ck_agent_bot_slot_range", "agent", "bot_slot IS NULL OR bot_slot BETWEEN 1 AND 5")
    op.drop_constraint(
        "ck_platform_organization_settings_default_bot_limit_in_range", "platform_organization_settings", type_="check"
    )
    op.drop_column("platform_organization_settings", "default_bot_limit")
    op.drop_constraint("ck_tier_bot_limit_in_range", "tier", type_="check")
    op.drop_column("tier", "bot_limit")
    op.drop_constraint("check_bot_limit_in_range", "organization", type_="check")
    op.drop_column("organization", "bot_limit")
