"""Workflow proposals: a workflow to create or a run to start that an Agent proposed in chat, until the
Member confirms it.

Revision ID: 0278405162d2
Revises: cedffd50dc9e
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0278405162d2"
down_revision: str | None = "cedffd50dc9e"
branch_labels: str | None = None
depends_on: str | None = None

# The Connection belongs to the proposal's Agent, and the Membership and any workflow, version and run
# to that Agent's Organization. What was proposed, for whom and where never changes; only the decision
# does, and a proposed workflow is filled in once, when it is created.
_GUARD = """CREATE FUNCTION workflow_proposal_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF TG_OP = 'INSERT' THEN
        IF NOT EXISTS (
          SELECT 1 FROM communication_connection c WHERE c.id=NEW.connection_id AND c.agent_id=NEW.agent_id
        ) THEN RAISE EXCEPTION 'workflow proposal connection scope mismatch'; END IF;
        IF NOT EXISTS (
          SELECT 1 FROM user_organization m JOIN agent a ON a.organization_id=m.organization_id
          WHERE m.id=NEW.membership_id AND a.id=NEW.agent_id
        ) THEN RAISE EXCEPTION 'workflow proposal membership scope mismatch'; END IF;
        IF NEW.version_id IS NOT NULL AND NOT EXISTS (
          SELECT 1 FROM workflow_version v WHERE v.id=NEW.version_id AND v.workflow_id=NEW.workflow_id
        ) THEN RAISE EXCEPTION 'workflow proposal version scope mismatch'; END IF;
      ELSE
        IF NEW.agent_id <> OLD.agent_id OR NEW.membership_id <> OLD.membership_id
          OR NEW.connection_id <> OLD.connection_id OR NEW.location <> OLD.location
          OR NEW.thread IS DISTINCT FROM OLD.thread OR NEW.kind <> OLD.kind
          OR NEW.client_request_id <> OLD.client_request_id OR NEW.request_hash <> OLD.request_hash
          OR NEW.payload <> OLD.payload OR NEW.version_id IS DISTINCT FROM OLD.version_id
          OR NEW.expires_at <> OLD.expires_at
          OR (OLD.slack_ts IS NOT NULL AND NEW.slack_ts IS DISTINCT FROM OLD.slack_ts)
          OR (OLD.workflow_id IS NOT NULL AND NEW.workflow_id IS DISTINCT FROM OLD.workflow_id)
          OR (OLD.run_id IS NOT NULL AND NEW.run_id IS NOT NULL AND NEW.run_id <> OLD.run_id)
        THEN RAISE EXCEPTION 'workflow proposal is immutable'; END IF;
      END IF;
      IF NEW.workflow_id IS NOT NULL AND (TG_OP = 'INSERT' OR OLD.workflow_id IS NULL) AND NOT EXISTS (
        SELECT 1 FROM workflow w JOIN agent a ON a.organization_id=w.organization_id
        WHERE w.id=NEW.workflow_id AND a.id=NEW.agent_id
      ) THEN RAISE EXCEPTION 'workflow proposal workflow scope mismatch'; END IF;
      IF NEW.run_id IS NOT NULL AND (TG_OP = 'INSERT' OR OLD.run_id IS NULL) AND NOT EXISTS (
        SELECT 1 FROM workflow_run r WHERE r.id=NEW.run_id AND r.agent_id=NEW.agent_id
      ) THEN RAISE EXCEPTION 'workflow proposal run scope mismatch'; END IF;
      RETURN NEW;
    END $$"""


def upgrade() -> None:
    op.create_table(
        "workflow_proposal",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("agent_id", sa.Uuid(), nullable=False),
        sa.Column("membership_id", sa.Uuid(), nullable=False),
        sa.Column("connection_id", sa.Uuid(), nullable=False),
        sa.Column("location", sa.String(), nullable=False),
        sa.Column("thread", sa.String(), nullable=True),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("client_request_id", sa.Uuid(), nullable=False),
        sa.Column("request_hash", sa.String(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("workflow_id", sa.Uuid(), nullable=True),
        sa.Column("version_id", sa.Uuid(), nullable=True),
        sa.Column("run_id", sa.Uuid(), nullable=True),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("confirmed_in", sa.String(), nullable=True),
        sa.Column("slack_ts", sa.String(), nullable=True),
        sa.ForeignKeyConstraint(["agent_id"], ["agent.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["membership_id"], ["user_organization.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["connection_id"], ["communication_connection.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workflow_id"], ["workflow.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["version_id"], ["workflow_version.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["run_id"], ["workflow_run.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("agent_id", "client_request_id", name="uq_workflow_proposal_request"),
        sa.CheckConstraint("kind IN ('create_workflow','start_run')", name="ck_workflow_proposal_kind"),
        sa.CheckConstraint(
            "state IN ('PENDING','CONFIRMED','CANCELLED','REPLACED')", name="ck_workflow_proposal_state"
        ),
        sa.CheckConstraint(
            "kind = 'create_workflow' OR (workflow_id IS NOT NULL AND version_id IS NOT NULL)",
            name="ck_workflow_proposal_start",
        ),
        sa.CheckConstraint(
            "(state = 'CONFIRMED') = (confirmed_in IS NOT NULL) AND (state = 'PENDING') = (decided_at IS NULL)",
            name="ck_workflow_proposal_decision",
        ),
        sa.CheckConstraint("confirmed_in IN ('web','slack')", name="ck_workflow_proposal_confirmed_in"),
    )
    op.create_index("ix_workflow_proposal_agent_id", "workflow_proposal", ["agent_id"], unique=False)
    op.create_index("ix_workflow_proposal_membership_id", "workflow_proposal", ["membership_id"], unique=False)
    # One pending proposal per conversation, so a reply there confirms exactly one.
    op.create_index(
        "uq_workflow_proposal_pending",
        "workflow_proposal",
        ["connection_id", "location", sa.text("coalesce(thread, '')")],
        unique=True,
        postgresql_where=sa.text("state = 'PENDING'"),
    )
    op.execute(_GUARD)
    op.execute(
        "CREATE TRIGGER workflow_proposal_scope_guard BEFORE INSERT OR UPDATE ON workflow_proposal "
        "FOR EACH ROW EXECUTE FUNCTION workflow_proposal_guard()"
    )


def downgrade() -> None:
    # Proposals are short-lived: an older API has no way to confirm them, so they are dropped.
    op.drop_table("workflow_proposal")
    op.execute("DROP FUNCTION workflow_proposal_guard()")
