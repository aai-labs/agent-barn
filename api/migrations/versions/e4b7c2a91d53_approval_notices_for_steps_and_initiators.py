"""Send approval requests for Approval steps too, and to the run's initiator.

Revision ID: e4b7c2a91d53
Revises: 7d1e5a9c3b20
"""

import sqlalchemy as sa
from alembic import op

revision: str = "e4b7c2a91d53"
down_revision: str | None = "7d1e5a9c3b20"
branch_labels: str | None = None
depends_on: str | None = None

_OLD_WORKFLOW_CHECK = (
    "NOT approval_notice_enabled OR (approval_notice_platform = 'slack' "
    "AND approval_notice_user_id IS NOT NULL AND approval_notice_team_id IS NOT NULL)"
)
_WORKFLOW_CHECK = (
    "NOT approval_notice_enabled OR (approval_notice_platform = 'slack' "
    "AND (approval_notice_recipient = 'run_initiator' "
    "OR (approval_notice_user_id IS NOT NULL AND approval_notice_team_id IS NOT NULL)))"
)
_NOTICE_RECIPIENT_CHECK = (
    "recipient = 'run_initiator' OR (recipient = 'slack_user' "
    "AND slack_user_id IS NOT NULL AND slack_team_id IS NOT NULL)"
)


def upgrade() -> None:
    op.add_column(
        "workflow",
        sa.Column("approval_notice_recipient", sa.String(length=32), nullable=False, server_default="slack_user"),
    )
    op.create_check_constraint(
        "ck_workflow_approval_notice_recipient",
        "workflow",
        "approval_notice_recipient IN ('slack_user','run_initiator')",
    )
    op.drop_constraint("ck_workflow_approval_notice", "workflow", type_="check")
    op.create_check_constraint("ck_workflow_approval_notice", "workflow", _WORKFLOW_CHECK)

    op.add_column("workflow_approval_notice", sa.Column("step_approval_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "workflow_approval_notice_step_approval_id_fkey",
        "workflow_approval_notice",
        "workflow_step_approval",
        ["step_approval_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_unique_constraint(
        "workflow_approval_notice_step_approval_id_key", "workflow_approval_notice", ["step_approval_id"]
    )
    op.alter_column("workflow_approval_notice", "request_id", existing_type=sa.Uuid(), nullable=True)
    op.create_check_constraint(
        "ck_workflow_approval_notice_subject",
        "workflow_approval_notice",
        "(request_id IS NULL) <> (step_approval_id IS NULL)",
    )
    op.add_column(
        "workflow_approval_notice",
        sa.Column("recipient", sa.String(), nullable=False, server_default="slack_user"),
    )
    op.add_column("workflow_approval_notice", sa.Column("membership_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "workflow_approval_notice_membership_id_fkey",
        "workflow_approval_notice",
        "user_organization",
        ["membership_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.alter_column("workflow_approval_notice", "slack_user_id", existing_type=sa.String(), nullable=True)
    op.alter_column("workflow_approval_notice", "slack_team_id", existing_type=sa.String(), nullable=True)
    op.create_check_constraint(
        "ck_workflow_approval_notice_recipient", "workflow_approval_notice", _NOTICE_RECIPIENT_CHECK
    )


def downgrade() -> None:
    # Notices that the earlier schema cannot hold are dropped; their Slack messages stay as they are.
    op.execute(
        "DELETE FROM workflow_approval_notice WHERE step_approval_id IS NOT NULL "
        "OR slack_user_id IS NULL OR slack_team_id IS NULL"
    )
    op.drop_constraint("ck_workflow_approval_notice_recipient", "workflow_approval_notice", type_="check")
    op.alter_column("workflow_approval_notice", "slack_team_id", existing_type=sa.String(), nullable=False)
    op.alter_column("workflow_approval_notice", "slack_user_id", existing_type=sa.String(), nullable=False)
    op.drop_constraint("workflow_approval_notice_membership_id_fkey", "workflow_approval_notice", type_="foreignkey")
    op.drop_column("workflow_approval_notice", "membership_id")
    op.drop_column("workflow_approval_notice", "recipient")
    op.drop_constraint("ck_workflow_approval_notice_subject", "workflow_approval_notice", type_="check")
    op.alter_column("workflow_approval_notice", "request_id", existing_type=sa.Uuid(), nullable=False)
    op.drop_constraint("workflow_approval_notice_step_approval_id_key", "workflow_approval_notice", type_="unique")
    op.drop_constraint("workflow_approval_notice_step_approval_id_fkey", "workflow_approval_notice", type_="foreignkey")
    op.drop_column("workflow_approval_notice", "step_approval_id")

    # A workflow sending to the run's initiator has no user the earlier schema can name: it is turned off.
    op.execute(
        "UPDATE workflow SET approval_notice_enabled = false "
        "WHERE approval_notice_recipient = 'run_initiator' "
        "AND (approval_notice_user_id IS NULL OR approval_notice_team_id IS NULL)"
    )
    op.drop_constraint("ck_workflow_approval_notice", "workflow", type_="check")
    op.create_check_constraint("ck_workflow_approval_notice", "workflow", _OLD_WORKFLOW_CHECK)
    op.drop_constraint("ck_workflow_approval_notice_recipient", "workflow", type_="check")
    op.drop_column("workflow", "approval_notice_recipient")
