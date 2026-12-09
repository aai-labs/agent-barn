"""Add OAuth clients, authorization requests and Connected Apps.

Revision ID: a7c3e9f41b28
Revises: e5a9c3d7b2f4
Create Date: 2026-12-09
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a7c3e9f41b28"
down_revision: str | Sequence[str] | None = "e5a9c3d7b2f4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ACCESS_MODE = postgresql.ENUM("READ_ONLY", "FULL", name="apikeyaccessmode", create_type=False)


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    ]


def _reference(name: str, table: str, *, nullable: bool = False) -> sa.Column:
    return sa.Column(
        name, postgresql.UUID(as_uuid=True), sa.ForeignKey(f"{table}.id", ondelete="CASCADE"), nullable=nullable
    )


def upgrade() -> None:
    op.create_table(
        "oauth_client",
        *_timestamps(),
        sa.Column("client_id", sa.String(length=2000), nullable=False),
        sa.Column("source", sa.Enum("REGISTERED", "METADATA_DOCUMENT", name="oauthclientsource"), nullable=False),
        sa.Column("client_name", sa.String(length=200), nullable=True),
        sa.Column("redirect_uris", postgresql.JSONB(), nullable=False),
        sa.Column("metadata_fetched_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("uq_oauth_client_client_id", "oauth_client", ["client_id"], unique=True)

    op.create_table(
        "oauth_authorization",
        *_timestamps(),
        _reference("oauth_client_id", "oauth_client"),
        _reference("organization_id", "organization"),
        sa.Column("redirect_uri", sa.String(length=2000), nullable=False),
        sa.Column("code_challenge", sa.String(length=128), nullable=False),
        sa.Column("state", sa.String(length=1024), nullable=True),
        sa.Column("resource", sa.String(length=2000), nullable=False),
        sa.Column("requested_access_mode", ACCESS_MODE, nullable=False),
        _reference("user_id", "user", nullable=True),
        sa.Column("granted_access_mode", ACCESS_MODE, nullable=True),
        sa.Column("code_hash", sa.String(length=64), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("uq_oauth_authorization_code_hash", "oauth_authorization", ["code_hash"], unique=True)
    op.create_index("ix_oauth_authorization_expires_at", "oauth_authorization", ["expires_at"])

    op.create_table(
        "connected_app",
        *_timestamps(),
        _reference("user_id", "user"),
        _reference("organization_id", "organization"),
        _reference("oauth_client_id", "oauth_client"),
        sa.Column("access_mode", ACCESS_MODE, nullable=False),
        sa.Column("security_stamp", sa.String(), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_connected_app_user_organization", "connected_app", ["user_id", "organization_id"])

    op.create_table(
        "connected_app_token",
        *_timestamps(),
        _reference("connected_app_id", "connected_app"),
        sa.Column("kind", sa.Enum("ACCESS", "REFRESH", name="connectedapptokenkind"), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("uq_connected_app_token_hash", "connected_app_token", ["token_hash"], unique=True)
    op.create_index("ix_connected_app_token_expires_at", "connected_app_token", ["expires_at"])


def downgrade() -> None:
    op.drop_table("connected_app_token")
    op.drop_table("connected_app")
    op.drop_table("oauth_authorization")
    op.drop_table("oauth_client")
    sa.Enum(name="connectedapptokenkind").drop(op.get_bind())
    sa.Enum(name="oauthclientsource").drop(op.get_bind())
