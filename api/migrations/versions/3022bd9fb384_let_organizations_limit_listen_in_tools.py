"""Let Organizations limit the tools an Agent uses on listen-in turns

Revision ID: 3022bd9fb384
Revises: 6e64d8c7b7d7
Create Date: 2026-12-17

A listen-in turn, started by an unmentioned message in a listen-in channel, may now use all of
the Agent's tools unless the Agent lists the ones it may use (`agent.listen_in_allowed_tools`,
NULL for all). `agent.running_listen_in_tools` records what the running pod started with, NULL
when not running, so a change made while it runs reads as pending. Every existing Agent gets
NULL for both: all tools from its next start, and nothing pending (a running Agent's new guard
already shows as an update). `agent.listen_in.manage` is added to the Permission catalogue;
Organization Owners and Admins hold it through their role, from code. See
docs/architecture/runtime-and-deployment.md (Mention gating).
"""

from collections.abc import Sequence
from uuid import UUID

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

# revision identifiers, used by Alembic.
revision: str = "3022bd9fb384"
down_revision: str | Sequence[str] | None = "6e64d8c7b7d7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen here rather than imported: a migration must keep meaning what it meant when
# it shipped, whatever the catalogue in code says later.
AGENT_LISTEN_IN_MANAGE_ID = UUID("3227b4a1-8e79-452e-991a-51eaba191d01")
AGENT_LISTEN_IN_MANAGE_KEY = "agent.listen_in.manage"


def _with_catalogue_unlocked(statement: sa.TextClause, **params: object) -> None:
    """The Permission catalogue is immutable by trigger; a migration is the one place
    allowed to change it, and it locks it again in the same transaction."""
    op.execute("ALTER TABLE permissions DISABLE TRIGGER trg_permission_catalogue_immutability")
    op.get_bind().execute(statement, params)
    op.execute("ALTER TABLE permissions ENABLE TRIGGER trg_permission_catalogue_immutability")


def upgrade() -> None:
    op.add_column("agent", sa.Column("listen_in_allowed_tools", JSONB(), nullable=True))
    op.add_column("agent", sa.Column("running_listen_in_tools", JSONB(), nullable=True))
    _with_catalogue_unlocked(
        sa.text(
            "INSERT INTO permissions (id, created_at, updated_at, key) "
            "VALUES (:id, now(), now(), :key) ON CONFLICT DO NOTHING"
        ),
        id=AGENT_LISTEN_IN_MANAGE_ID,
        key=AGENT_LISTEN_IN_MANAGE_KEY,
    )


def downgrade() -> None:
    _with_catalogue_unlocked(sa.text("DELETE FROM permissions WHERE id = :id"), id=AGENT_LISTEN_IN_MANAGE_ID)
    op.drop_column("agent", "running_listen_in_tools")
    op.drop_column("agent", "listen_in_allowed_tools")
