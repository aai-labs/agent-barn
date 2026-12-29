"""Let restore point archives be stored in Garage

Revision ID: 14f9f177f487
Revises: b7d2e4f9a136
Create Date: 2026-12-02

Adds where each restore point's archive is stored, so PVC and Garage rows can live
side by side, and the per-Agent restore-point bucket journal. Every existing row is a
PVC row holding a gzip archive.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "14f9f177f487"
down_revision: str | Sequence[str] | None = "b7d2e4f9a136"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

storage_enum = postgresql.ENUM("PVC", "GARAGE", name="restorepointstorage", create_type=False)
format_enum = postgresql.ENUM("TAR_GZ", "TAR_ZST", name="restorepointarchiveformat", create_type=False)


def upgrade() -> None:
    storage_enum.create(op.get_bind(), checkfirst=True)
    format_enum.create(op.get_bind(), checkfirst=True)
    op.add_column(
        "agent_restore_point", sa.Column("storage_backend", storage_enum, nullable=False, server_default="PVC")
    )
    op.add_column("agent_restore_point", sa.Column("object_key", sa.String(length=255), nullable=True))
    op.add_column("agent_restore_point", sa.Column("archive_format", format_enum, nullable=True))
    op.add_column("agent_restore_point", sa.Column("archive_sha256", sa.String(length=64), nullable=True))
    op.add_column("agent_restore_point", sa.Column("archive_reserved_bytes", sa.BigInteger(), nullable=True))
    op.add_column("agent_restore_point", sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("agent_restore_point", sa.Column("transfer_job_name", sa.String(length=253), nullable=True))
    op.add_column(
        "agent_restore_point", sa.Column("transfer_attempts", sa.Integer(), nullable=False, server_default="0")
    )
    op.add_column("agent_restore_point", sa.Column("transfer_error", sa.String(length=500), nullable=True))
    op.add_column("agent_restore_point", sa.Column("pvc_released_at", sa.DateTime(timezone=True), nullable=True))
    op.alter_column("agent_restore_point", "pvc_name", existing_type=sa.String(length=253), nullable=True)
    # Every archive written before this revision is a gzip tar on a PVC.
    op.execute("UPDATE agent_restore_point SET archive_format = 'TAR_GZ'")

    op.create_table(
        "restore_point_bucket",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("agent_id", sa.Uuid(), nullable=False, unique=True),
        sa.Column("name", sa.String(), nullable=False, unique=True),
        sa.Column("access_key", sa.String(), nullable=False, unique=True),
        sa.Column("secret_key_encrypted", sa.String(), nullable=False),
        sa.Column("provider_id", sa.String(), unique=True),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("retry_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_error", sa.String()),
        sa.CheckConstraint("state IN ('PENDING','READY','DELETING','DELETED')", name="ck_restore_point_bucket_state"),
    )
    op.create_index("ix_restore_point_bucket_organization_id", "restore_point_bucket", ["organization_id"])
    op.create_index("ix_restore_point_bucket_retry_at", "restore_point_bucket", ["retry_at"])


def downgrade() -> None:
    bind = op.get_bind()
    if bind.execute(
        sa.text("SELECT 1 FROM agent_restore_point WHERE storage_backend != 'PVC' OR pvc_name IS NULL LIMIT 1")
    ).first():
        raise RuntimeError("Restore points stored in Garage exist; move them back to PVCs or delete them first")
    if bind.execute(sa.text("SELECT 1 FROM restore_point_bucket WHERE state != 'DELETED' LIMIT 1")).first():
        raise RuntimeError("Reclaim the restore-point buckets and revoke their keys before downgrade")
    op.drop_table("restore_point_bucket")
    op.alter_column("agent_restore_point", "pvc_name", existing_type=sa.String(length=253), nullable=False)
    for column in (
        "pvc_released_at",
        "transfer_error",
        "transfer_attempts",
        "transfer_job_name",
        "verified_at",
        "archive_reserved_bytes",
        "archive_sha256",
        "archive_format",
        "object_key",
        "storage_backend",
    ):
        op.drop_column("agent_restore_point", column)
    format_enum.drop(bind, checkfirst=True)
    storage_enum.drop(bind, checkfirst=True)
