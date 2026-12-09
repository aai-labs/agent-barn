"""make the Agent Webhook delivery platform optional ("No channel post")

Revision ID: 674049c8fbbd
Revises: 95f22af4c8b3
Create Date: 2026-12-09
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "674049c8fbbd"
down_revision: str | Sequence[str] | None = "95f22af4c8b3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column("agent_webhook", "delivery_platform", existing_type=sa.String(length=16), nullable=True)


def downgrade() -> None:
    # The old schema would need a platform, and choosing one would start posting results. Never guess.
    connection = op.get_bind()
    if connection.execute(sa.text("SELECT 1 FROM agent_webhook WHERE delivery_platform IS NULL LIMIT 1")).first():
        raise RuntimeError(
            'Agent Webhooks with "No channel post" exist (active or retired). Retire them and delete their '
            "agent_webhook rows before downgrading; the previous schema cannot represent them."
        )
    op.alter_column("agent_webhook", "delivery_platform", existing_type=sa.String(length=16), nullable=False)
