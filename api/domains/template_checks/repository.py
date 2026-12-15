from collections.abc import Collection, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from injector import inject, singleton
from sqlalchemy import ColumnElement, and_, delete, or_, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import Session, col, select

from api.domains.template_checks.checker import Conflict
from api.domains.template_checks.constants import (
    TEMPLATE_CHECK_QUEUED_STALE_AFTER_SECONDS,
    TEMPLATE_CHECK_STALE_AFTER_SECONDS,
)
from api.domains.template_checks.models import (
    TemplateCheck,
    TemplateCheckDismissal,
    TemplateCheckError,
    TemplateCheckStatus,
    TemplateOwner,
)
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate


@inject
@singleton
@dataclass
class TemplateCheckRepository:
    delegate: PostgresRepositoryDelegate

    @contextmanager
    def locked(self, owner: TemplateOwner) -> Iterator[None]:
        with Session(self.delegate.engine) as session:
            session.connection().execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                {"key": _lock_key(owner)},
            )
            yield

    def find(self, owner: TemplateOwner, input_hash: str) -> TemplateCheck | None:
        self._expire_abandoned(owner)
        with Session(self.delegate.engine) as session:
            return session.exec(
                select(TemplateCheck)
                .where(*_owned_by(TemplateCheck, owner), col(TemplateCheck.input_hash) == input_hash)
                .order_by(col(TemplateCheck.queued_at).desc())
            ).first()

    def queue(self, owner: TemplateOwner, input_hash: str) -> UUID | None:
        self._expire_abandoned(owner)
        now = datetime.now(UTC)
        fresh = TemplateCheck(
            organization_id=owner.organization_id,
            agent_id=owner.agent_id,
            template_key=owner.template_key,
            input_hash=input_hash,
            created_at=now,
            updated_at=now,
        )
        restart = {
            "status": TemplateCheckStatus.QUEUED,
            "error_code": None,
            "queued_at": now,
            "started_at": None,
            "finished_at": None,
            "updated_at": now,
        }
        with Session(self.delegate.engine) as session:
            queued = session.scalars(
                insert(TemplateCheck)
                .values(**fresh.model_dump())
                .on_conflict_do_update(
                    constraint="uq_template_check_input",
                    set_=restart,
                    where=col(TemplateCheck.status) == TemplateCheckStatus.FAILED,
                )
                .returning(col(TemplateCheck.id))
            ).first()
            session.commit()
            return queued

    def keep_only(self, owner: TemplateOwner, input_hashes: Collection[str]) -> None:
        with Session(self.delegate.engine) as session:
            session.exec(
                delete(TemplateCheck).where(
                    *_owned_by(TemplateCheck, owner),
                    col(TemplateCheck.input_hash).not_in(list(input_hashes)),
                )
            )
            session.commit()

    def dismissals(self, owner: TemplateOwner) -> list[TemplateCheckDismissal]:
        with Session(self.delegate.engine) as session:
            return list(
                session.exec(
                    select(TemplateCheckDismissal).where(
                        *_owned_by(TemplateCheckDismissal, owner),
                    )
                ).all()
            )

    def save_dismissal(self, dismissal: TemplateCheckDismissal) -> None:
        with Session(self.delegate.engine) as session:
            session.add(dismissal)
            session.commit()

    def delete_dismissals(self, dismissal_ids: Collection[UUID]) -> None:
        if not dismissal_ids:
            return
        with Session(self.delegate.engine) as session:
            session.exec(delete(TemplateCheckDismissal).where(col(TemplateCheckDismissal.id).in_(list(dismissal_ids))))
            session.commit()

    def claim(self, check_id: UUID) -> TemplateCheck | None:
        return self._transition(
            check_id,
            (TemplateCheckStatus.QUEUED,),
            status=TemplateCheckStatus.RUNNING,
            started_at=datetime.now(UTC),
        )

    def succeed(self, check_id: UUID, conflicts: Sequence[Conflict], model: str, cost_usd: Decimal | None) -> None:
        self._transition(
            check_id,
            (TemplateCheckStatus.RUNNING,),
            status=TemplateCheckStatus.SUCCEEDED,
            conflicts=[asdict(conflict) for conflict in conflicts],
            model=model,
            cost_usd=cost_usd,
            finished_at=datetime.now(UTC),
        )

    def fail(
        self,
        check_id: UUID,
        error: TemplateCheckError,
        model: str | None = None,
        cost_usd: Decimal | None = None,
    ) -> None:
        self._transition(
            check_id,
            (TemplateCheckStatus.QUEUED, TemplateCheckStatus.RUNNING),
            status=TemplateCheckStatus.FAILED,
            error_code=error.value,
            model=model,
            cost_usd=cost_usd,
            finished_at=datetime.now(UTC),
        )

    def _transition(
        self, check_id: UUID, from_statuses: tuple[TemplateCheckStatus, ...], **values: Any
    ) -> TemplateCheck | None:
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            check = session.scalars(
                update(TemplateCheck)
                .where(col(TemplateCheck.id) == check_id, col(TemplateCheck.status).in_(from_statuses))
                .values(**values, updated_at=datetime.now(UTC))
                .returning(TemplateCheck)
            ).first()
            session.commit()
            return check

    def _expire_abandoned(self, owner: TemplateOwner) -> None:
        now = datetime.now(UTC)
        running_since = now - timedelta(seconds=TEMPLATE_CHECK_STALE_AFTER_SECONDS)
        queued_since = now - timedelta(seconds=TEMPLATE_CHECK_QUEUED_STALE_AFTER_SECONDS)
        abandoned = or_(
            and_(
                col(TemplateCheck.status) == TemplateCheckStatus.RUNNING,
                col(TemplateCheck.started_at) < running_since,
            ),
            and_(
                col(TemplateCheck.status) == TemplateCheckStatus.QUEUED,
                col(TemplateCheck.queued_at) < queued_since,
            ),
        )
        with Session(self.delegate.engine) as session:
            session.exec(
                update(TemplateCheck)
                .where(
                    *_owned_by(TemplateCheck, owner),
                    abandoned,
                )
                .values(
                    status=TemplateCheckStatus.FAILED,
                    error_code=TemplateCheckError.INTERRUPTED.value,
                    finished_at=now,
                    updated_at=now,
                )
            )
            session.commit()


def _lock_key(owner: TemplateOwner) -> str:
    if owner.agent_id is not None:
        return f"template-check:agent:{owner.agent_id}"
    return f"template-check:{owner.organization_id or 'platform'}:{owner.template_key}"


def _owned_by(
    model: type[TemplateCheck | TemplateCheckDismissal], owner: TemplateOwner
) -> tuple[ColumnElement[bool], ...]:
    if owner.agent_id is not None:
        return (col(model.organization_id) == owner.organization_id, col(model.agent_id) == owner.agent_id)
    return (
        col(model.organization_id) == owner.organization_id,
        col(model.template_key) == owner.template_key,
        col(model.agent_id).is_(None),
    )
