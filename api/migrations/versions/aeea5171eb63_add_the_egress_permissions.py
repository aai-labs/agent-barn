"""Add the Organization Permissions `egress.read` and `egress.manage`

Revision ID: aeea5171eb63
Revises: b3e9d1f47a20
Create Date: 2026-12-29

Organization Owners and Admins hold both through their role, from code.
"""

from collections.abc import Sequence
from uuid import UUID

import sqlalchemy as sa
from alembic import op

revision: str = "aeea5171eb63"
down_revision: str | Sequence[str] | None = "b3e9d1f47a20"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EGRESS_PERMISSIONS = (
    (UUID("6f5f7133-5066-45cb-a66c-4d0a852066dd"), "egress.read"),
    (UUID("cf50d4dc-1a7f-4763-b43e-ffbccb382178"), "egress.manage"),
)


def upgrade() -> None:
    op.execute("ALTER TABLE permissions DISABLE TRIGGER trg_permission_catalogue_immutability")
    for permission_id, key in EGRESS_PERMISSIONS:
        op.get_bind().execute(
            sa.text(
                "INSERT INTO permissions (id, created_at, updated_at, key) "
                "VALUES (:id, now(), now(), :key) ON CONFLICT DO NOTHING"
            ),
            {"id": permission_id, "key": key},
        )
    op.execute("ALTER TABLE permissions ENABLE TRIGGER trg_permission_catalogue_immutability")


def downgrade() -> None:
    op.execute("ALTER TABLE permissions DISABLE TRIGGER trg_permission_catalogue_immutability")
    for permission_id, _ in EGRESS_PERMISSIONS:
        op.get_bind().execute(sa.text("DELETE FROM permissions WHERE id = :id"), {"id": permission_id})
    op.execute("ALTER TABLE permissions ENABLE TRIGGER trg_permission_catalogue_immutability")
