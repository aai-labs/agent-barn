"""Slack bot access

Revision ID: b7e4c19a2d58
Revises: 3022bd9fb384
Create Date: 2026-12-18 00:00:00.000000

"""

import sqlalchemy as sa
from alembic import op

revision: str = "b7e4c19a2d58"
down_revision: str | None = "3022bd9fb384"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            UPDATE communication_connection
            SET settings = CASE
                    WHEN jsonb_array_length(COALESCE((settings::jsonb)->'allowed_bot_ids', '[]'::jsonb)) > 0
                    THEN ((settings::jsonb) || '{"bot_policy": "allowlist"}'::jsonb)::json
                    ELSE settings
                END,
                schema_version = 3
            WHERE platform_key = 'slack'
            """
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            """
            UPDATE communication_connection AS connection
            SET settings = CASE
                    WHEN (connection.settings::jsonb)->>'bot_policy' = 'allowlist'
                     AND agent.agent_type = 'hermes'
                     AND agent.parent_agent_id IS NULL
                    THEN ((connection.settings::jsonb) - 'bot_policy')::json
                    ELSE ((connection.settings::jsonb) - 'bot_policy' - 'allowed_bot_ids')::json
                END,
                schema_version = 2
            FROM agent
            WHERE connection.platform_key = 'slack' AND agent.id = connection.agent_id
            """
        )
    )
