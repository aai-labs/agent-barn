"""Request artifact storage for Agents created before storage was automatic.

Revision ID: e7a3c9b1d5f2
Revises: c4b2e7f19d30
Create Date: 2026-12-11 10:00:00.000000

One-time data backfill. Agent creation commits a PENDING ``artifact_bucket``
request with every new Agent; Agents that predate it have no row and could only
be given storage one at a time through the Provision action. This writes the
request creation would have written. It makes no provider calls: the existing
artifact maintenance pass provisions PENDING rows.

Downgrade removes only the requests written here that nothing has acted on.

See docs/adr/2026-12-11-legacy-agents-get-storage-from-a-one-time-migration.md.
"""

import logging
import secrets
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op
from api.core.config import get_config
from api.infrastructure.crypto import encrypt_token

revision: str = "e7a3c9b1d5f2"
down_revision: str | Sequence[str] | None = "c4b2e7f19d30"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")


def upgrade() -> None:
    bind = op.get_bind()
    # Any existing row excludes its Agent, whatever its state: a DELETING or
    # DELETED bucket must not be revived, and a live one is already requested.
    agents = bind.execute(
        sa.text(
            """
            SELECT a.id, a.organization_id
            FROM agent a
            WHERE a.deleted_at IS NULL
              AND NOT EXISTS (SELECT 1 FROM artifact_bucket b WHERE b.agent_id = a.id)
            ORDER BY a.created_at, a.id
            """
        )
    ).all()
    if not agents:
        return
    # Not gated on ARTIFACT_S3_ENDPOINT_URL, unlike Agent creation: the chart's
    # migration Job is not given that setting, so the gate would skip every
    # Helm installation. Without storage configured the rows are inert.
    encryption_key = get_config().agent_token_encryption_key
    if not encryption_key:
        # Storage cannot work without the key, so there is nothing to request,
        # and a backfill is no reason to fail an installation's deploy. These
        # Agents keep the Provision action.
        logger.warning(
            "AGENT_TOKEN_ENCRYPTION_KEY is not set: %d Agents without artifact storage were not given a request",
            len(agents),
        )
        return
    # One instant for every timestamp: downgrade() recognizes these rows by it.
    now = datetime.now(UTC)
    for agent_id, organization_id in agents:
        # Mirrors ArtifactBucketRepository.new_request and the model defaults;
        # the table has no server defaults. ON CONFLICT yields to a Provision
        # request committed by a still-running API while this transaction is open.
        bind.execute(
            sa.text(
                """
                INSERT INTO artifact_bucket (
                    id, created_at, updated_at, organization_id, agent_id, name,
                    access_key, secret_key_encrypted, state, attempts, retry_at
                ) VALUES (
                    :id, :now, :now, :organization_id, :agent_id, :name,
                    :access_key, :secret_key_encrypted, 'PENDING', 0, :now
                )
                ON CONFLICT DO NOTHING
                """
            ),
            {
                "id": uuid.uuid7(),
                "now": now,
                "organization_id": organization_id,
                "agent_id": agent_id,
                "name": f"agent-artifacts-{agent_id.hex}",
                "access_key": "GK" + secrets.token_hex(16),
                "secret_key_encrypted": encrypt_token(secrets.token_hex(32), encryption_key),
            },
        )


def downgrade() -> None:
    # Only requests written by upgrade() that nothing has acted on. upgrade()
    # gives a row one instant for created_at, updated_at and retry_at; Agent
    # creation and Provision take three separate clock readings. A request that
    # maintenance has attempted, failed or completed is kept, because its bucket
    # or key may exist in the object store and this journal is how they are
    # found. Left in place, untouched rows would also trip the guard in
    # a4152d0e1f32 on any database that has live Agents.
    op.execute(
        """
        DELETE FROM artifact_bucket
        WHERE state = 'PENDING'
          AND provider_id IS NULL
          AND attempts = 0
          AND last_error IS NULL
          AND created_at = updated_at
          AND created_at = retry_at
        """
    )
