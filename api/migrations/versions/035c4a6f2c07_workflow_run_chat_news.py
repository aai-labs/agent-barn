"""Workflow run chat news: which news of a run has been posted to Slack, so it goes out once.

Revision ID: 035c4a6f2c07
Revises: 89c5ac64845c
"""

import sqlalchemy as sa
from alembic import op

revision: str = "035c4a6f2c07"
down_revision: str | None = "89c5ac64845c"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "workflow_run_chat_news",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("run_id", sa.Uuid(), sa.ForeignKey("workflow_run.id", ondelete="CASCADE"), nullable=False),
        sa.Column("key", sa.String(length=128), nullable=False),
        sa.UniqueConstraint("run_id", "key", name="uq_workflow_run_chat_news_key"),
    )


def downgrade() -> None:
    op.drop_table("workflow_run_chat_news")
