"""Let Organizations turn on an Agent's browser

Revision ID: 3d87eabae790
Revises: b6e1d4a8c372
Create Date: 2026-12-09

An Organization's Owners and Admins turn Browser on for an Agent (`agent.browser_enabled`); at
its next start an OpenClaw Agent on a size with enough memory installs agent-browser and Chrome
onto its volume. `agent.running_browser` records whether the running pod was started with it,
NULL when not running, so a change made while it runs reads as pending. Every existing Agent
gets Browser off and NULL, which reads as nothing pending. `agent.browser.manage` is added to
the Permission catalogue; Organization Owners and Admins hold it through their role, from code.
See docs/features/agent-browser.md.
"""

from collections.abc import Sequence
from uuid import UUID

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "3d87eabae790"
down_revision: str | Sequence[str] | None = "b6e1d4a8c372"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen here rather than imported: a migration must keep meaning what it meant when
# it shipped, whatever the catalogue in code says later.
AGENT_BROWSER_MANAGE_ID = UUID("b7643d21-7944-46d6-9ead-0b685f7e3b80")
AGENT_BROWSER_MANAGE_KEY = "agent.browser.manage"


def _with_catalogue_unlocked(statement: sa.TextClause, **params: object) -> None:
    """The Permission catalogue is immutable by trigger; a migration is the one place
    allowed to change it, and it locks it again in the same transaction."""
    op.execute("ALTER TABLE permissions DISABLE TRIGGER trg_permission_catalogue_immutability")
    op.get_bind().execute(statement, params)
    op.execute("ALTER TABLE permissions ENABLE TRIGGER trg_permission_catalogue_immutability")


def upgrade() -> None:
    op.add_column("agent", sa.Column("browser_enabled", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("agent", sa.Column("running_browser", sa.Boolean(), nullable=True))
    _with_catalogue_unlocked(
        sa.text(
            "INSERT INTO permissions (id, created_at, updated_at, key) "
            "VALUES (:id, now(), now(), :key) ON CONFLICT DO NOTHING"
        ),
        id=AGENT_BROWSER_MANAGE_ID,
        key=AGENT_BROWSER_MANAGE_KEY,
    )


def downgrade() -> None:
    _with_catalogue_unlocked(sa.text("DELETE FROM permissions WHERE id = :id"), id=AGENT_BROWSER_MANAGE_ID)
    op.drop_column("agent", "running_browser")
    op.drop_column("agent", "browser_enabled")
