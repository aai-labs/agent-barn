"""The per-Agent restore-point bucket journal.

Background-work exception (``docs/features/rbac/IMPLEMENTATION-BRIEF.md``): no router
reaches these methods. ``ensure`` and ``credentials`` take an Agent and Organization
that the restore point service has already authorized; ``due`` and ``operation``
serve the reconciliation pass on the jobs worker and read their targets from persisted rows only.
"""

import logging
import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID

import sqlalchemy as sa
from injector import inject, singleton
from sqlmodel import Session, col, select

from api.core.config import Config
from api.domains.agents.models import Agent
from api.domains.restore_points.models import RestorePointBucket
from api.infrastructure.crypto import decrypt_token, encrypt_token
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate

logger = logging.getLogger(__name__)


def bucket_name(agent_id: UUID) -> str:
    return f"agent-restore-points-{agent_id.hex}"


class RestorePointStorageUnavailable(ValueError):
    """The Agent's restore-point bucket can't be used for a new archive."""


@dataclass(frozen=True)
class BucketCredentials:
    name: str
    access_key: str
    secret_key: str = field(repr=False)


@dataclass(frozen=True)
class BucketWork:
    bucket: RestorePointBucket
    owner_deleted: bool


@inject
@singleton
@dataclass
class RestorePointBucketRepository:
    delegate: PostgresRepositoryDelegate
    config: Config

    def ensure(self, agent_id: UUID, organization_id: UUID) -> RestorePointBucket:
        """The Agent's bucket row, recorded as PENDING if it has none yet. Idempotent."""
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            # Serialize on the Agent, so two first captures can't both record a bucket.
            agent = session.exec(
                select(Agent)
                .where(
                    col(Agent.id) == agent_id,
                    col(Agent.organization_id) == organization_id,
                    col(Agent.deleted_at).is_(None),
                )
                .with_for_update()
            ).one_or_none()
            if agent is None:
                raise RestorePointStorageUnavailable("Agent not found")
            row = session.exec(
                select(RestorePointBucket).where(col(RestorePointBucket.agent_id) == agent_id)
            ).one_or_none()
            if row is None:
                row = RestorePointBucket(
                    organization_id=organization_id,
                    agent_id=agent_id,
                    name=bucket_name(agent_id),
                    access_key="GK" + secrets.token_hex(12),
                    secret_key_encrypted=encrypt_token(secrets.token_hex(32), self.config.agent_token_encryption_key),
                    retry_at=datetime.now(UTC),
                )
                session.add(row)
                session.commit()
            elif row.organization_id != organization_id or row.state in {"DELETING", "DELETED"}:
                raise RestorePointStorageUnavailable("The Agent's restore point storage is being removed")
            return row

    def get(self, agent_id: UUID, organization_id: UUID) -> RestorePointBucket | None:
        with Session(self.delegate.engine) as session:
            return session.exec(
                select(RestorePointBucket).where(
                    col(RestorePointBucket.agent_id) == agent_id,
                    col(RestorePointBucket.organization_id) == organization_id,
                )
            ).one_or_none()

    def ready_for_agents(self, agent_ids: set[UUID]) -> dict[UUID, RestorePointBucket]:
        """READY buckets by Agent. Reconciliation only: it reads ids from persisted rows."""
        if not agent_ids:
            return {}
        with Session(self.delegate.engine) as session:
            rows = session.exec(
                select(RestorePointBucket).where(
                    col(RestorePointBucket.agent_id).in_(agent_ids),
                    col(RestorePointBucket.state) == "READY",
                )
            ).all()
            return {row.agent_id: row for row in rows}

    def sample_ready(self, limit: int) -> list[RestorePointBucket]:
        """A few READY buckets, picked at random, so repeated passes reach every one.
        Reconciliation only."""
        with Session(self.delegate.engine) as session:
            return list(
                session.exec(
                    select(RestorePointBucket)
                    .where(col(RestorePointBucket.state) == "READY")
                    .order_by(sa.func.random())
                    .limit(limit)
                ).all()
            )

    def credentials(self, row: RestorePointBucket) -> BucketCredentials:
        if row.name != bucket_name(row.agent_id) or row.state not in {"READY", "DELETING"}:
            raise RestorePointStorageUnavailable("The Agent's restore point storage is not ready")
        return BucketCredentials(
            row.name,
            row.access_key,
            decrypt_token(row.secret_key_encrypted, self.config.agent_token_encryption_key),
        )

    def due(self, limit: int) -> list[UUID]:
        """Buckets to provision, or to reclaim because their Agent is gone."""
        with Session(self.delegate.engine) as session:
            return list(
                session.exec(
                    select(RestorePointBucket.id)
                    .outerjoin(Agent, col(Agent.id) == col(RestorePointBucket.agent_id))
                    .where(
                        col(RestorePointBucket.state) != "DELETED",
                        col(RestorePointBucket.retry_at) <= datetime.now(UTC),
                        sa.or_(
                            col(RestorePointBucket.state).in_(["PENDING", "DELETING"]),
                            col(Agent.id).is_(None),
                            col(Agent.deleted_at).is_not(None),
                        ),
                    )
                    .order_by(col(RestorePointBucket.retry_at), col(RestorePointBucket.id))
                    .limit(limit)
                ).all()
            )

    @contextmanager
    def operation(self, bucket_id: UUID, *, ignore_retry_delay: bool = False) -> Iterator[BucketWork | None]:
        """Hold one bucket's row while its Garage work runs; record the outcome and any retry.

        A row still waiting out its retry delay is skipped, unless `ignore_retry_delay`.
        """
        with Session(self.delegate.engine) as session:
            row = session.exec(
                select(RestorePointBucket)
                .where(col(RestorePointBucket.id) == bucket_id)
                .with_for_update(skip_locked=True)
            ).one_or_none()
            now = datetime.now(UTC)
            if row is None or row.state == "DELETED" or (row.retry_at > now and not ignore_retry_delay):
                yield None
                return
            row.attempts += 1
            try:
                if row.name != bucket_name(row.agent_id):
                    raise ValueError("Unsafe restore-point bucket target")
                agent = session.get(Agent, row.agent_id)
                if agent and agent.organization_id != row.organization_id:
                    raise ValueError("Bucket owner Organization mismatch")
                yield BucketWork(row, owner_deleted=agent is None or agent.deleted_at is not None)
                row.last_error = None
                row.attempts = 0
                row.retry_at = now + timedelta(seconds=10)
            except Exception as exc:
                row.last_error = type(exc).__name__
                row.retry_at = now + timedelta(seconds=min(3600, 2 ** min(row.attempts, 12)))
                logger.warning("Restore-point bucket %s will retry (%s)", row.id, type(exc).__name__)
                session.add(row)
                session.commit()
                raise
            session.add(row)
            session.commit()
