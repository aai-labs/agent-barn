"""Slack Links: which Member a Slack user is in a workspace, and the one-time links that link them.

Revision ID: 89c5ac64845c
Revises: 8f8ee3274532
"""

import sqlalchemy as sa
from alembic import op

revision: str = "89c5ac64845c"
down_revision: str | None = "8f8ee3274532"
branch_labels: str | None = None
depends_on: str | None = None


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    ]


def upgrade() -> None:
    op.add_column("communication_connection", sa.Column("external_workspace_id", sa.String(length=64), nullable=True))
    op.create_table(
        "slack_link",
        *_timestamps(),
        sa.Column("organization_id", sa.Uuid(), sa.ForeignKey("organization.id", ondelete="CASCADE"), nullable=False),
        sa.Column("membership_id", sa.Uuid(), nullable=False),
        sa.Column("slack_team_id", sa.String(length=64), nullable=False),
        sa.Column("slack_team_name", sa.String(length=255), nullable=True),
        sa.Column("slack_user_id", sa.String(length=64), nullable=False),
        sa.Column("slack_user_name", sa.String(length=255), nullable=True),
        sa.Column("method", sa.String(length=16), nullable=False),
        sa.Column("unlinked_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["membership_id", "organization_id"],
            ["user_organization.id", "user_organization.organization_id"],
            name="fk_slack_link_membership_organization",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("method IN ('EMAIL','COMMAND')", name="ck_slack_link_method"),
    )
    op.create_index(
        "uq_slack_link_active_slack_user",
        "slack_link",
        ["organization_id", "slack_team_id", "slack_user_id"],
        unique=True,
        postgresql_where=sa.text("unlinked_at IS NULL"),
    )
    op.create_index(
        "uq_slack_link_active_membership",
        "slack_link",
        ["organization_id", "slack_team_id", "membership_id"],
        unique=True,
        postgresql_where=sa.text("unlinked_at IS NULL"),
    )
    op.create_table(
        "slack_link_request",
        *_timestamps(),
        sa.Column("organization_id", sa.Uuid(), sa.ForeignKey("organization.id", ondelete="CASCADE"), nullable=False),
        sa.Column("slack_team_id", sa.String(length=64), nullable=False),
        sa.Column("slack_team_name", sa.String(length=255), nullable=True),
        sa.Column("slack_user_id", sa.String(length=64), nullable=False),
        sa.Column("slack_user_name", sa.String(length=255), nullable=True),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("link_id", sa.Uuid(), sa.ForeignKey("slack_link.id", ondelete="SET NULL"), nullable=True),
        sa.UniqueConstraint("token_hash", name="uq_slack_link_request_token_hash"),
    )
    op.create_index(
        "ix_slack_link_request_slack_user",
        "slack_link_request",
        ["organization_id", "slack_team_id", "slack_user_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_slack_link_request_slack_user", table_name="slack_link_request")
    op.drop_table("slack_link_request")
    op.drop_index("uq_slack_link_active_membership", table_name="slack_link")
    op.drop_index("uq_slack_link_active_slack_user", table_name="slack_link")
    op.drop_table("slack_link")
    op.drop_column("communication_connection", "external_workspace_id")
