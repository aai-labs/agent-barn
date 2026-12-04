"""Workflow run chat origin: where a run started from an Agent's chat came from.

Revision ID: 8f8ee3274532
Revises: b7e2c41d9a63
"""

import sqlalchemy as sa
from alembic import op

revision: str = "8f8ee3274532"
down_revision: str | None = "b7e2c41d9a63"
branch_labels: str | None = None
depends_on: str | None = None

# The connection belongs to the run's Agent and the Membership to that Agent's Organization. The origin
# never changes afterwards, except that removing the connection or the Membership clears its reference.
_GUARD = """CREATE FUNCTION workflow_run_chat_origin_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF TG_OP = 'INSERT' THEN
        IF NEW.connection_id IS NOT NULL AND NOT EXISTS (
          SELECT 1 FROM communication_connection c JOIN workflow_run r ON r.agent_id=c.agent_id
          WHERE c.id=NEW.connection_id AND r.id=NEW.run_id
        ) THEN RAISE EXCEPTION 'workflow run chat origin connection scope mismatch'; END IF;
        IF NEW.membership_id IS NOT NULL AND NOT EXISTS (
          SELECT 1 FROM user_organization m JOIN agent a ON a.organization_id=m.organization_id
          JOIN workflow_run r ON r.agent_id=a.id
          WHERE m.id=NEW.membership_id AND r.id=NEW.run_id
        ) THEN RAISE EXCEPTION 'workflow run chat origin membership scope mismatch'; END IF;
      ELSE
        IF NEW.run_id <> OLD.run_id OR NEW.location <> OLD.location OR NEW.thread IS DISTINCT FROM OLD.thread
          OR (NEW.connection_id IS DISTINCT FROM OLD.connection_id AND NEW.connection_id IS NOT NULL)
          OR (NEW.membership_id IS DISTINCT FROM OLD.membership_id AND NEW.membership_id IS NOT NULL)
        THEN RAISE EXCEPTION 'workflow run chat origin is immutable'; END IF;
      END IF;
      RETURN NEW;
    END $$"""


def upgrade() -> None:
    op.create_table(
        "workflow_run_chat_origin",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=True),
        sa.Column("location", sa.String(), nullable=False),
        sa.Column("thread", sa.String(), nullable=True),
        sa.Column("membership_id", sa.Uuid(), nullable=True),
        sa.ForeignKeyConstraint(["run_id"], ["workflow_run.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["connection_id"], ["communication_connection.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["membership_id"], ["user_organization.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id"),
    )
    op.create_index(
        "ix_workflow_run_chat_origin_connection_id", "workflow_run_chat_origin", ["connection_id"], unique=False
    )
    op.execute(_GUARD)
    op.execute(
        "CREATE TRIGGER workflow_run_chat_origin_scope_guard BEFORE INSERT OR UPDATE ON workflow_run_chat_origin "
        "FOR EACH ROW EXECUTE FUNCTION workflow_run_chat_origin_guard()"
    )


def downgrade() -> None:
    # Runs keep everything else; an older API has nowhere to send news of a run back to its chat.
    op.drop_table("workflow_run_chat_origin")
    op.execute("DROP FUNCTION workflow_run_chat_origin_guard()")
