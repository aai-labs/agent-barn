"""add Agent Webhook authentication mode

Revision ID: 95f22af4c8b3
Revises: a7c3e9f41b28
Create Date: 2026-12-09
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "95f22af4c8b3"
down_revision: str | Sequence[str] | None = "a7c3e9f41b28"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Existing webhooks become signed, which is their current behaviour.
    op.add_column(
        "agent_webhook",
        sa.Column("auth_mode", sa.String(length=16), server_default="signed", nullable=False),
    )
    op.create_check_constraint("ck_agent_webhook_auth_mode", "agent_webhook", "auth_mode IN ('signed', 'token')")


def downgrade() -> None:
    # The old schema would treat a bearer token as an HMAC signing secret. Never convert it silently.
    connection = op.get_bind()
    if connection.execute(sa.text("SELECT 1 FROM agent_webhook WHERE auth_mode = 'token' LIMIT 1")).first():
        raise RuntimeError(
            "Token-authenticated Agent Webhooks exist (active or retired). Retire them and delete their "
            "agent_webhook rows before downgrading; the previous schema cannot represent them."
        )
    op.drop_constraint("ck_agent_webhook_auth_mode", "agent_webhook", type_="check")
    op.drop_column("agent_webhook", "auth_mode")
