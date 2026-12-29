"""Slack bot access open by default

Revision ID: f4a61c8e27d3
Revises: e7193a28bf04
Create Date: 2026-12-21 00:00:00.000000

"""

import sqlalchemy as sa
from alembic import op

revision: str = "f4a61c8e27d3"
down_revision: str | None = "e7193a28bf04"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            UPDATE communication_connection
            SET settings = (
                    (settings::jsonb) || jsonb_build_object(
                        'bot_policy',
                        CASE
                            WHEN jsonb_array_length(COALESCE((settings::jsonb)->'allowed_bot_ids', '[]'::jsonb)) > 0
                            THEN 'allowlist'
                            ELSE 'open'
                        END
                    )
                )::json
            WHERE platform_key = 'slack' AND (settings::jsonb)->>'bot_policy' IS NULL
            """
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            """
            UPDATE communication_connection
            SET settings = ((settings::jsonb) - 'bot_policy')::json
            WHERE platform_key = 'slack' AND (settings::jsonb)->>'bot_policy' IN ('off', 'open')
            """
        )
    )
