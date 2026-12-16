import datetime
from collections.abc import Collection
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from injector import inject, singleton
from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlmodel import Session, and_, col, or_, select

from api.domains.agents.models import Agent
from api.domains.agents.repository import agent_scope_predicates
from api.domains.communications.models import CommunicationConnection, CommunicationPlatform
from api.domains.platform_admin.models import StatsGranularity
from api.domains.rbac.policy import AuthorizationScope
from api.domains.tool_calls.models import (
    HourlyToolActivity,
    ReviewedToolCall,
    StoredToolCall,
    ToolCall,
    ToolCallFilter,
    ToolCallRead,
    ToolCallStatus,
)
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.infrastructure.shared.models import PaginatedItems, Pagination

# How long before the review's cursor a tool call may have happened and still be read.
REVIEW_LOOKBACK = datetime.timedelta(days=1)


@inject
@singleton
@dataclass
class ToolCallRepository:
    delegate: PostgresRepositoryDelegate

    def find_by_agent(
        self,
        agent_id: UUID,
        tool_call_filter: ToolCallFilter,
        pagination: Pagination,
        authorization_scope: AuthorizationScope,
    ) -> PaginatedItems[ToolCallRead]:
        with Session(self.delegate.engine) as session:
            visibility = agent_scope_predicates(authorization_scope)
            base = (
                select(ToolCall)
                .join(Agent, col(Agent.id) == col(ToolCall.agent_id))
                .where(
                    col(ToolCall.agent_id) == agent_id,
                    col(ToolCall.organization_id) == authorization_scope.organization_id,
                    *visibility,
                )
            )
            base = self._apply_filter(base, tool_call_filter)
            base = base.order_by(col(ToolCall.occurred_at).desc())

            count_query = (
                select(func.count())
                .select_from(ToolCall)
                .join(Agent, col(Agent.id) == col(ToolCall.agent_id))
                .where(
                    col(ToolCall.agent_id) == agent_id,
                    col(ToolCall.organization_id) == authorization_scope.organization_id,
                    *visibility,
                )
            )
            count_query = self._apply_filter(count_query, tool_call_filter)
            total = session.scalar(count_query) or 0

            page_query = base.offset((pagination.page - 1) * pagination.size).limit(pagination.size)
            items = [ToolCallRead.model_validate(row) for row in session.exec(page_query).all()]

            return PaginatedItems(
                page=pagination.page,
                page_size=pagination.size,
                total=total,
                items=items,
            )

    @staticmethod
    def _apply_filter(query, tool_call_filter: ToolCallFilter):
        if tool_call_filter.tool_name:
            query = query.where(col(ToolCall.tool_name).ilike(f"%{tool_call_filter.tool_name}%"))
        if tool_call_filter.status is not None:
            query = query.where(col(ToolCall.status) == tool_call_filter.status)
        if tool_call_filter.from_date is not None:
            query = query.where(col(ToolCall.occurred_at) >= tool_call_filter.from_date)
        if tool_call_filter.to_date is not None:
            query = query.where(col(ToolCall.occurred_at) < tool_call_filter.to_date)
        return query

    def upsert_pending(
        self,
        session: Session,
        organization_id: UUID,
        agent_id: UUID,
        session_id: str,
        external_id: str,
        tool_name: str,
        arguments: dict[str, Any],
        occurred_at: datetime.datetime,
    ) -> None:
        """Insert a tool_call row in PENDING state. No-op on conflict."""
        stmt = (
            pg_insert(ToolCall)
            .values(
                organization_id=organization_id,
                agent_id=agent_id,
                session_id=session_id,
                external_id=external_id,
                tool_name=tool_name,
                arguments=arguments,
                status=ToolCallStatus.PENDING.value,
                occurred_at=occurred_at,
            )
            .on_conflict_do_nothing(constraint="uq_tool_call_agent_external")
        )
        session.exec(stmt)  # type: ignore[arg-type]

    def complete(
        self,
        session: Session,
        agent_id: UUID,
        external_id: str,
        result: Any | None,
        is_error: bool,
        completed_at: datetime.datetime,
    ) -> ToolCall | None:
        """Transition a PENDING row to SUCCESS/ERROR. Returns the row, or None
        if none matched."""
        target = session.exec(
            select(ToolCall).where(col(ToolCall.agent_id) == agent_id).where(col(ToolCall.external_id) == external_id)
        ).first()
        if target is None:
            return None

        target.result = result
        target.status = ToolCallStatus.ERROR if is_error else ToolCallStatus.SUCCESS
        target.completed_at = completed_at
        if target.occurred_at is not None:
            delta = completed_at - target.occurred_at
            target.duration_ms = int(delta.total_seconds() * 1000)
        session.add(target)
        return target

    def daily_active_agent_ids_since(
        self,
        window_start: datetime.datetime,
        window_end: datetime.datetime,
        *,
        unit: StatsGranularity = StatsGranularity.DAY,
        organization_id: UUID | None = None,
        agent_id: UUID | None = None,
        created_by_user_id: UUID | None = None,
        platform: CommunicationPlatform | None = None,
    ) -> dict[datetime.datetime, set[UUID]]:
        """{iso_date: {agent_id}} — Agents that ran at least one tool that UTC
        day (AF-256).

        Tool calls are the half of activity that survives an Agent acting on its
        own: the runtime plugins gate outbound *messages* on a user-triggered
        turn, but never gate tool calls, so scheduled and proactive work shows up
        here and nowhere else.

        Unscoped by default and only ever reached through
        `require_platform_admin`; `organization_id` narrows it for a future
        Organization dashboard. Unlike messages, `tool_call` carries
        organization_id directly, so that filter needs no join.
        """
        occurred_at_utc = sa.func.timezone("UTC", col(ToolCall.occurred_at))
        day = sa.func.date_trunc(unit.value, occurred_at_utc).label("day")

        with self.get_session() as session:
            query = select(sa.func.timezone("UTC", day), col(ToolCall.agent_id)).where(
                col(ToolCall.occurred_at) >= window_start,
                col(ToolCall.occurred_at) < window_end,
            )
            if organization_id is not None:
                query = query.where(col(ToolCall.organization_id) == organization_id)
            if agent_id is not None:
                query = query.where(col(ToolCall.agent_id) == agent_id)
            if platform is not None:
                query = query.where(
                    sa.exists().where(
                        col(CommunicationConnection.agent_id) == col(ToolCall.agent_id),
                        col(CommunicationConnection.platform_key) == platform.value,
                    )
                )
            if created_by_user_id is not None:
                query = query.join(Agent, col(Agent.id) == col(ToolCall.agent_id)).where(
                    col(Agent.created_by_user_id) == created_by_user_id
                )

            query = query.distinct()
            rows = session.exec(query).all()  # type: ignore[call-overload]

            by_bucket: dict[datetime.datetime, set[UUID]] = {}
            for bucket, active_agent_id in rows:
                by_bucket.setdefault(bucket, set()).add(active_agent_id)
            return by_bucket

    def hourly_activity(
        self, agent_id: UUID, since: datetime.datetime, until: datetime.datetime
    ) -> list[HourlyToolActivity]:
        """Tool calls and errors per UTC hour of `occurred_at`, for hours with any.

        Unscoped: only the scheduled anomaly check calls this, and no router reaches it.
        """
        hour = sa.func.date_trunc("hour", sa.func.timezone("UTC", col(ToolCall.occurred_at)))
        errors = sa.func.count().filter(col(ToolCall.status) == ToolCallStatus.ERROR)
        query = (
            select(sa.func.timezone("UTC", hour), sa.func.count(), errors)
            .where(
                col(ToolCall.agent_id) == agent_id,
                col(ToolCall.occurred_at) >= since,
                col(ToolCall.occurred_at) < until,
            )
            .group_by(hour)
            .order_by(hour)
        )
        with self.get_session() as session:
            rows = session.exec(query).all()  # type: ignore[call-overload]
        return [HourlyToolActivity(hour=bucket, calls=calls, errors=errored) for bucket, calls, errored in rows]

    def stored_between(
        self,
        agent_id: UUID,
        *,
        after: datetime.datetime | None,
        until: datetime.datetime,
        argument_keys: tuple[str, ...],
        occurred_since: datetime.datetime,
    ) -> list[StoredToolCall]:
        """Tool calls that happened since `occurred_since` and were stored in (`after`,
        `until`], oldest first, carrying only `argument_keys` of their arguments.

        `occurred_since` is required: it keeps the read on `ix_tool_call_agent_occurred`
        rather than every row the Agent ever stored.

        The projection happens in the database, so arguments that can hold customer
        data (file contents, messages) are never loaded. Unscoped: only the scheduled
        anomaly check calls this, and no router reaches it.
        """
        pairs: list[Any] = []
        for key in argument_keys:
            pairs.extend([sa.literal(key), col(ToolCall.arguments)[key]])
        projected = sa.func.jsonb_strip_nulls(sa.func.jsonb_build_object(*pairs)) if pairs else sa.text("'{}'::jsonb")
        query = select(col(ToolCall.created_at), col(ToolCall.occurred_at), col(ToolCall.tool_name), projected).where(
            col(ToolCall.agent_id) == agent_id,
            col(ToolCall.occurred_at) >= occurred_since,
            col(ToolCall.created_at) <= until,
        )
        if after is not None:
            query = query.where(col(ToolCall.created_at) > after)
        with self.get_session() as session:
            rows = session.exec(query.order_by(col(ToolCall.created_at), col(ToolCall.id))).all()  # type: ignore[call-overload]
        return [
            StoredToolCall(stored_at=stored, occurred_at=occurred, tool_name=name, arguments=arguments or {})
            for stored, occurred, name, arguments in rows
        ]

    def agents_stored_for_review(
        self, agent_ids: Collection[UUID], *, after: datetime.datetime, until: datetime.datetime
    ) -> set[UUID]:
        """Those of `agent_ids` that `stored_for_review` would return a tool call for in
        (`after`, `until`]. Unscoped, like it: only the scheduled activity review calls
        this."""
        if not agent_ids:
            return set()
        query = (
            select(col(ToolCall.agent_id))
            .where(
                col(ToolCall.agent_id).in_(agent_ids),
                col(ToolCall.occurred_at) >= after - REVIEW_LOOKBACK,
                col(ToolCall.created_at) > after,
                col(ToolCall.created_at) <= until,
            )
            .distinct()
        )
        with self.get_session() as session:
            return set(session.exec(query).all())

    def stored_for_review(
        self,
        agent_id: UUID,
        *,
        after: datetime.datetime,
        after_id: UUID | None = None,
        until: datetime.datetime,
        limit: int,
    ) -> list[ReviewedToolCall]:
        """At most `limit` tool calls stored in (`after`, `until`], oldest stored first, in
        full. With `after_id`, those stored at `after` with a greater id come first: rows
        stored at one moment are paged by id. Only calls that happened within `REVIEW_LOOKBACK` of `after` are read, which
        keeps the read on `ix_tool_call_agent_occurred`; a call stored a day after it ran
        is a backfill, not something the Agent just did. Unscoped: only the scheduled
        activity review calls this, and no router reaches it.
        """
        query = (
            select(ToolCall)
            .where(
                col(ToolCall.agent_id) == agent_id,
                col(ToolCall.occurred_at) >= after - REVIEW_LOOKBACK,
                col(ToolCall.created_at) > after
                if after_id is None
                else or_(
                    col(ToolCall.created_at) > after,
                    and_(col(ToolCall.created_at) == after, col(ToolCall.id) > after_id),
                ),
                col(ToolCall.created_at) <= until,
            )
            .order_by(col(ToolCall.created_at), col(ToolCall.id))
            .limit(limit)
        )
        with self.get_session() as session:
            rows = session.exec(query).all()
        return [_reviewed(row) for row in rows]

    def by_ids_for_review(self, agent_id: UUID, ids: Collection[UUID]) -> list[ReviewedToolCall]:
        """The Agent's tool calls among `ids` that still exist, oldest stored first, in
        full. Unscoped, like `stored_for_review`."""
        if not ids:
            return []
        query = (
            select(ToolCall)
            .where(col(ToolCall.agent_id) == agent_id, col(ToolCall.id).in_(list(ids)))
            .order_by(col(ToolCall.created_at), col(ToolCall.id))
        )
        with self.get_session() as session:
            rows = session.exec(query).all()
        return [_reviewed(row) for row in rows]

    def get_session(self) -> Session:
        return Session(self.delegate.engine)


def _reviewed(row: ToolCall) -> ReviewedToolCall:
    return ReviewedToolCall(
        id=row.id,
        stored_at=row.created_at,
        occurred_at=row.occurred_at,
        tool_name=row.tool_name,
        arguments=row.arguments or {},
        result=row.result,
        status=row.status,
    )
