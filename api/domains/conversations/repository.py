from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import NamedTuple
from uuid import UUID

import sqlalchemy as sa
from injector import inject, singleton
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import aliased
from sqlmodel import Session, and_, col, or_, select

from api.domains.agents.models import Agent
from api.domains.agents.repository import agent_scope_predicates
from api.domains.communications.models import CommunicationConnection, CommunicationPlatform
from api.domains.conversations.models import (
    AgentChatMessage,
    ConversationsCursor,
    ConversationsFilter,
    ConversationType,
    MessageDirection,
    ReviewedMessage,
)
from api.domains.platform_admin.models import StatsGranularity
from api.domains.rbac.policy import AuthorizationScope
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate


class MessagePosition(NamedTuple):
    """A message's place in plain time order."""

    occurred_at: datetime
    id: UUID


class LocationThread(NamedTuple):
    """One thread of a channel: its root, and the thread id its replies carry, if any."""

    root_id: UUID
    key: str | None


class MessageCount(NamedTuple):
    agent_id: UUID
    organization_id: UUID
    platform: str
    direction: MessageDirection
    count: int


class FirstReply(NamedTuple):
    """An Agent whose first reply was stored in the hour asked about."""

    agent_id: UUID
    organization_id: UUID
    runtime: str
    platform: str
    replied_at: datetime
    created_by_user_id: UUID | None
    # Whether another Agent the same person created had replied before that hour.
    creator_had_replied: bool


@inject
@singleton
@dataclass
class ConversationRepository:
    delegate: PostgresRepositoryDelegate

    def hourly_message_counts(self, hour_start: datetime) -> list[MessageCount]:
        query = (
            sa.select(
                col(AgentChatMessage.agent_id),
                col(Agent.organization_id),
                col(CommunicationConnection.platform_key),
                col(AgentChatMessage.direction),
                sa.func.count(),
            )
            .join(Agent, col(Agent.id) == col(AgentChatMessage.agent_id))
            .join(CommunicationConnection, col(CommunicationConnection.id) == col(AgentChatMessage.connection_id))
            .where(
                col(AgentChatMessage.created_at) >= hour_start,
                col(AgentChatMessage.created_at) < hour_start + timedelta(hours=1),
            )
            .group_by(
                col(AgentChatMessage.agent_id),
                col(Agent.organization_id),
                col(CommunicationConnection.platform_key),
                col(AgentChatMessage.direction),
            )
        )
        with self.delegate.engine.connect() as connection:
            return [MessageCount(*row) for row in connection.execute(query).all()]

    def first_replies(self, hour_start: datetime) -> list[FirstReply]:
        """Agents whose first stored reply falls in the hour from `hour_start`, with the
        Connection platform of that reply. Buckets by `created_at`, as the hourly counts do."""
        hour_end = hour_start + timedelta(hours=1)
        earlier = aliased(AgentChatMessage)
        creator_earlier = aliased(AgentChatMessage)
        creator_agent = aliased(Agent)
        replies = (
            sa.select(
                col(AgentChatMessage.agent_id).label("agent_id"),
                col(CommunicationConnection.platform_key).label("platform"),
                col(AgentChatMessage.created_at).label("replied_at"),
                sa.func.row_number()
                .over(
                    partition_by=col(AgentChatMessage.agent_id),
                    order_by=(col(AgentChatMessage.created_at), col(AgentChatMessage.id)),
                )
                .label("position"),
            )
            .join(CommunicationConnection, col(CommunicationConnection.id) == col(AgentChatMessage.connection_id))
            .where(
                col(AgentChatMessage.direction) == MessageDirection.OUTBOUND,
                col(AgentChatMessage.created_at) >= hour_start,
                col(AgentChatMessage.created_at) < hour_end,
            )
            .subquery()
        )
        had_replied = (
            sa.select(sa.literal(1))
            .select_from(earlier)
            .where(
                col(earlier.agent_id) == replies.c.agent_id,
                col(earlier.direction) == MessageDirection.OUTBOUND,
                col(earlier.created_at) < hour_start,
            )
            .exists()
        )
        creator_had_replied = (
            sa.select(sa.literal(1))
            .select_from(creator_earlier)
            .join(creator_agent, col(creator_agent.id) == col(creator_earlier.agent_id))
            .where(
                col(creator_agent.created_by_user_id) == col(Agent.created_by_user_id),
                col(creator_earlier.direction) == MessageDirection.OUTBOUND,
                col(creator_earlier.created_at) < hour_start,
            )
            .exists()
        )
        query = (
            sa.select(
                replies.c.agent_id,
                col(Agent.organization_id),
                col(Agent.agent_type),
                replies.c.platform,
                replies.c.replied_at,
                col(Agent.created_by_user_id),
                creator_had_replied,
            )
            .join(Agent, col(Agent.id) == replies.c.agent_id)
            .where(replies.c.position == 1, ~had_replied)
            .order_by(replies.c.replied_at, replies.c.agent_id)
        )
        with self.delegate.engine.connect() as connection:
            return [
                FirstReply(
                    agent_id,
                    organization_id,
                    getattr(runtime, "value", runtime),
                    platform,
                    replied_at,
                    creator,
                    bool(had),
                )
                for agent_id, organization_id, runtime, platform, replied_at, creator, had in connection.execute(
                    query
                ).all()
            ]

    def latest_message_times_for_agents(
        self,
        agent_ids: list[UUID],
        authorization_scope: AuthorizationScope,
    ) -> dict[UUID, datetime]:
        """Latest occurrence across directions and Connections, including Web Chat."""
        if not agent_ids:
            return {}
        # Each direction uses the existing (agent_id, direction, occurred_at)
        # index to read one row instead of aggregating the full message history.
        latest_by_direction = [
            select(AgentChatMessage.occurred_at)
            .where(
                col(AgentChatMessage.agent_id) == col(Agent.id),
                col(AgentChatMessage.direction) == direction,
            )
            .order_by(col(AgentChatMessage.occurred_at).desc())
            .limit(1)
            .correlate(Agent)
            .scalar_subquery()
            for direction in MessageDirection
        ]
        with Session(self.delegate.engine) as session:
            rows = session.exec(
                select(Agent.id, sa.func.greatest(*latest_by_direction)).where(
                    col(Agent.id).in_(agent_ids),
                    *agent_scope_predicates(authorization_scope),
                )
            ).all()
        return {agent_id: occurred_at for agent_id, occurred_at in rows if occurred_at is not None}

    def latest_inbound_times_for_platform(self, agent_ids: list[UUID]) -> dict[UUID, datetime]:
        """The newest message a person sent each Agent, platform-wide. Agents never written to are absent.

        For Platform oversight behind `require_platform_admin` only: there is no Organization
        scope. Only the time is read, never the content.
        """
        if not agent_ids:
            return {}
        # One read per Agent on the (agent_id, direction, occurred_at) index.
        latest_inbound = (
            select(AgentChatMessage.occurred_at)
            .where(
                col(AgentChatMessage.agent_id) == col(Agent.id),
                col(AgentChatMessage.direction) == MessageDirection.INBOUND,
            )
            .order_by(col(AgentChatMessage.occurred_at).desc())
            .limit(1)
            .correlate(Agent)
            .scalar_subquery()
        )
        with Session(self.delegate.engine) as session:
            rows = session.exec(select(Agent.id, latest_inbound).where(col(Agent.id).in_(agent_ids))).all()
        return {agent_id: occurred_at for agent_id, occurred_at in rows if occurred_at is not None}

    def recent_inbound_texts(
        self, agent_id: UUID, *, since: datetime, until: datetime, limit: int
    ) -> list[tuple[datetime, str]]:
        """The latest `limit` inbound messages in [since, until], newest first."""
        with Session(self.delegate.engine) as session:
            rows = session.exec(
                select(AgentChatMessage.occurred_at, AgentChatMessage.content)
                .where(
                    col(AgentChatMessage.agent_id) == agent_id,
                    col(AgentChatMessage.direction) == MessageDirection.INBOUND,
                    col(AgentChatMessage.occurred_at) >= since,
                    col(AgentChatMessage.occurred_at) <= until,
                )
                .order_by(col(AgentChatMessage.occurred_at).desc(), col(AgentChatMessage.id).desc())
                .limit(limit)
            ).all()
        return [(occurred_at, content) for occurred_at, content in rows]

    def by_id_for_review(self, agent_id: UUID, message_id: UUID) -> ReviewedMessage | None:
        """One of the Agent's messages, or None once it is gone or is another Agent's."""
        with Session(self.delegate.engine) as session:
            row = session.get(AgentChatMessage, message_id)
        return _reviewed(row) if row is not None and row.agent_id == agent_id else None

    def latest_before(self, agent_id: UUID, *, since: datetime, before: datetime, limit: int) -> list[ReviewedMessage]:
        """The latest `limit` messages, both ways, that happened in [since, before), newest first."""
        with Session(self.delegate.engine) as session:
            rows = session.exec(
                select(AgentChatMessage)
                .where(
                    col(AgentChatMessage.agent_id) == agent_id,
                    col(AgentChatMessage.occurred_at) >= since,
                    col(AgentChatMessage.occurred_at) < before,
                )
                .order_by(col(AgentChatMessage.occurred_at).desc(), col(AgentChatMessage.id).desc())
                .limit(limit)
            ).all()
        return [_reviewed(row) for row in rows]

    def agents_stored_for_review(self, agent_ids: Collection[UUID], *, after: datetime, until: datetime) -> set[UUID]:
        """Those of `agent_ids` with a message stored in (`after`, `until`]."""
        if not agent_ids:
            return set()
        with Session(self.delegate.engine) as session:
            return set(
                session.exec(
                    select(col(AgentChatMessage.agent_id))
                    .where(
                        col(AgentChatMessage.agent_id).in_(agent_ids),
                        col(AgentChatMessage.created_at) > after,
                        col(AgentChatMessage.created_at) <= until,
                    )
                    .distinct()
                ).all()
            )

    def stored_for_review(
        self, agent_id: UUID, *, after: datetime, after_id: UUID | None = None, until: datetime, limit: int
    ) -> list[ReviewedMessage]:
        """At most `limit` messages stored in (`after`, `until`], oldest stored first. With
        `after_id`, those stored at `after` with a greater id come first: rows stored at one
        moment are paged by id.
        The window is an hour at most, so `ix_agent_chat_message_created_at` keeps it short."""
        with Session(self.delegate.engine) as session:
            rows = session.exec(
                select(AgentChatMessage)
                .where(
                    col(AgentChatMessage.agent_id) == agent_id,
                    col(AgentChatMessage.created_at) > after
                    if after_id is None
                    else or_(
                        col(AgentChatMessage.created_at) > after,
                        and_(col(AgentChatMessage.created_at) == after, col(AgentChatMessage.id) > after_id),
                    ),
                    col(AgentChatMessage.created_at) <= until,
                )
                .order_by(col(AgentChatMessage.created_at), col(AgentChatMessage.id))
                .limit(limit)
            ).all()
        return [_reviewed(row) for row in rows]

    def upsert_messages(self, messages: list[AgentChatMessage]) -> None:
        if not messages:
            return
        with Session(self.delegate.engine) as session:
            rows = [
                {
                    "id": m.id,
                    "created_at": m.created_at,
                    "updated_at": m.updated_at,
                    "agent_id": m.agent_id,
                    "connection_id": m.connection_id,
                    "openclaw_msg_id": m.openclaw_msg_id,
                    "session_key": m.session_key,
                    "channel_id": m.channel_id,
                    "thread_id": m.thread_id,
                    "direction": m.direction,
                    "conversation_type": m.conversation_type,
                    "sender_id": m.sender_id,
                    "sender_name": m.sender_name,
                    "channel_name": m.channel_name,
                    "content": m.content,
                    "occurred_at": m.occurred_at,
                }
                for m in messages
            ]
            stmt = insert(AgentChatMessage).values(rows)
            stmt = stmt.on_conflict_do_update(
                index_elements=["connection_id", "openclaw_msg_id"],
                index_where=sa.text("connection_id IS NOT NULL"),
                set_={
                    "thread_id": stmt.excluded.thread_id,
                    # COALESCE so a later upsert with no resolved name (NULL)
                    # never clears a name an earlier upsert already learned.
                    "sender_name": sa.func.coalesce(col(AgentChatMessage.sender_name), stmt.excluded.sender_name),
                    "channel_name": sa.func.coalesce(col(AgentChatMessage.channel_name), stmt.excluded.channel_name),
                    "content": stmt.excluded.content,
                    "updated_at": stmt.excluded.updated_at,
                },
            )
            session.exec(stmt)  # type: ignore[call-overload]
            session.commit()

    def daily_direction_counts_since(
        self,
        window_start: datetime,
        window_end: datetime,
        *,
        unit: StatsGranularity = StatsGranularity.DAY,
        organization_id: UUID | None = None,
        agent_id: UUID | None = None,
        created_by_user_id: UUID | None = None,
        platform: CommunicationPlatform | None = None,
    ) -> list[tuple[datetime, int, int]]:
        """Daily inbound/outbound message counts for the stats surfaces (AF-256).
        Returns (iso_date, inbound, outbound) ordered by day.

        Unscoped by default, which only Platform View reaches, through
        `require_platform_admin`.

        `organization_id` narrows the same aggregate to one tenant for the
        Organization activity read (`BusinessValueService`). That caller
        authorizes through `require_organization` and passes its scope's
        organization_id. An Organization-wide scope reduces
        `agent_scope_predicates(scope, include_deleted=True)` to exactly this
        Agent join.

        The join to Agent is conditional: with no Agent-owned filter there is no
        join at all, which keeps messages of soft-deleted Agents counted.
        Historical volume should survive an Agent's retirement, and AF-250
        requires the same of deleted-Agent activity. When a filter *is* applied
        the join is an inner join and deleted Agents still match, since nothing
        here predicates on `Agent.deleted_at`.

        occurred_at is timestamptz, so date_trunc would otherwise bucket in the
        session TimeZone. The explicit UTC conversion makes the buckets
        deterministic regardless of who is asking.
        """
        occurred_at_utc = sa.func.timezone("UTC", col(AgentChatMessage.occurred_at))
        message_bucket = sa.func.date_trunc(unit.value, occurred_at_utc)
        step = sa.text(f"interval '1 {unit.value}'")

        message_predicates = [
            col(AgentChatMessage.occurred_at) >= window_start,
            col(AgentChatMessage.occurred_at) < window_end,
        ]
        if agent_id is not None:
            message_predicates.append(col(AgentChatMessage.agent_id) == agent_id)

        agent_predicates = []
        if organization_id is not None:
            agent_predicates.append(col(Agent.organization_id) == organization_id)
        if created_by_user_id is not None:
            agent_predicates.append(col(Agent.created_by_user_id) == created_by_user_id)
        if platform is not None:
            message_predicates.append(
                sa.exists().where(
                    col(CommunicationConnection.id) == col(AgentChatMessage.connection_id),
                    col(CommunicationConnection.platform_key) == platform.value,
                )
            )

        with Session(self.delegate.engine) as session:
            # Every bucket in the window is generated up front and left-joined,
            # so a quiet hour is a zero rather than a hole. Without this the
            # series is sparse and an hourly chart collapses to the few buckets
            # that happened to see traffic.
            buckets = select(
                sa.func.generate_series(
                    sa.func.date_trunc(unit.value, sa.func.timezone("UTC", sa.literal(window_start))),
                    sa.func.date_trunc(unit.value, sa.func.timezone("UTC", sa.literal(window_end))),
                    step,
                ).label("bucket")
            ).subquery()

            messages = select(
                message_bucket.label("bucket"),
                col(AgentChatMessage.direction).label("direction"),
            ).where(*message_predicates)
            if agent_predicates:
                messages = messages.join(Agent, col(Agent.id) == col(AgentChatMessage.agent_id)).where(
                    *agent_predicates
                )
            messages = messages.subquery()

            bucket_col = buckets.c.bucket
            joined_direction = messages.c.direction

            query = (
                select(
                    sa.func.timezone("UTC", bucket_col).label("bucket"),
                    sa.func.count(joined_direction)
                    .filter(joined_direction == MessageDirection.INBOUND)
                    .label("inbound"),
                    sa.func.count(joined_direction)
                    .filter(joined_direction == MessageDirection.OUTBOUND)
                    .label("outbound"),
                )
                .select_from(buckets)
                .outerjoin(messages, messages.c.bucket == bucket_col)
                .group_by(bucket_col)
                .order_by(bucket_col)
            )
            rows = session.exec(query).all()  # type: ignore[call-overload]
            return [(row[0], int(row[1]), int(row[2])) for row in rows]

    def daily_active_agent_ids_since(
        self,
        window_start: datetime,
        window_end: datetime,
        *,
        unit: StatsGranularity = StatsGranularity.DAY,
        organization_id: UUID | None = None,
        agent_id: UUID | None = None,
        created_by_user_id: UUID | None = None,
        platform: CommunicationPlatform | None = None,
    ) -> dict[datetime, set[UUID]]:
        """{iso_date: {agent_id}} — Agents that exchanged at least one message
        that UTC day (AF-256).

        Returns the identities rather than a count because activity is the union
        of this and tool-call activity, and an Agent that both messaged and
        called a tool must not be counted twice. Deduplication happens in the
        service, which is also the only place allowed to see both domains.
        """
        occurred_at_utc = sa.func.timezone("UTC", col(AgentChatMessage.occurred_at))
        day = sa.func.date_trunc(unit.value, occurred_at_utc).label("day")

        message_predicates = [
            col(AgentChatMessage.occurred_at) >= window_start,
            col(AgentChatMessage.occurred_at) < window_end,
        ]
        if agent_id is not None:
            message_predicates.append(col(AgentChatMessage.agent_id) == agent_id)
        if platform is not None:
            message_predicates.append(
                sa.exists().where(
                    col(CommunicationConnection.id) == col(AgentChatMessage.connection_id),
                    col(CommunicationConnection.platform_key) == platform.value,
                )
            )

        agent_predicates = []
        if organization_id is not None:
            agent_predicates.append(col(Agent.organization_id) == organization_id)
        if created_by_user_id is not None:
            agent_predicates.append(col(Agent.created_by_user_id) == created_by_user_id)

        with Session(self.delegate.engine) as session:
            query = select(sa.func.timezone("UTC", day), col(AgentChatMessage.agent_id)).where(*message_predicates)
            if agent_predicates:
                query = query.join(Agent, col(Agent.id) == col(AgentChatMessage.agent_id)).where(*agent_predicates)

            query = query.distinct()
            rows = session.exec(query).all()  # type: ignore[call-overload]

            by_bucket: dict[datetime, set[UUID]] = {}
            for bucket, active_agent_id in rows:
                by_bucket.setdefault(bucket, set()).add(active_agent_id)
            return by_bucket

    def distinct_channels(
        self, agent_id: UUID, authorization_scope: AuthorizationScope
    ) -> list[tuple[UUID, str, str, str, str | None, ConversationType]]:
        """Return distinct connection-scoped conversation locations for an Agent.

        Provider channel identifiers are unique only within one Connection. Picks
        the latest non-null channel name for each (Connection, channel) pair.
        Excludes the built-in Web Chat Connection: it already has its own live
        Chat tab, so surfacing it again here would just duplicate that view.
        """
        with Session(self.delegate.engine) as session:
            query = (
                select(AgentChatMessage, CommunicationConnection)
                .join(Agent, col(Agent.id) == col(AgentChatMessage.agent_id))
                .join(
                    CommunicationConnection,
                    col(CommunicationConnection.id) == col(AgentChatMessage.connection_id),
                )
                .where(
                    col(AgentChatMessage.agent_id) == agent_id,
                    col(CommunicationConnection.platform_key) != CommunicationPlatform.WEB.value,
                    *agent_scope_predicates(authorization_scope),
                )
                .order_by(
                    col(AgentChatMessage.connection_id),
                    col(AgentChatMessage.channel_id),
                    col(AgentChatMessage.channel_name).desc().nulls_last(),
                )
                .distinct(
                    col(AgentChatMessage.connection_id),
                    col(AgentChatMessage.channel_id),
                )
            )
            rows = session.exec(query).all()
            return [
                (
                    message.connection_id,
                    connection.display_name,
                    connection.platform_key,
                    message.channel_id,
                    message.channel_name,
                    message.conversation_type,
                )
                for message, connection in rows
            ]

    def find_channel_page(
        self,
        agent_id: UUID,
        connection_id: UUID,
        channel_id: str,
        filter: ConversationsFilter,
        cursor: ConversationsCursor,
        page_size: int,
        authorization_scope: AuthorizationScope,
    ) -> tuple[list[AgentChatMessage], ConversationsCursor | None]:
        """Fetch a page of messages for a channel.

        Returns messages ordered occurred_at ASC for direct UI append.
        Pages flat by occurred_at — channel-root and thread-reply messages are
        treated uniformly so threads remain visible even when no top-level
        @-mention exists.
        """
        with Session(self.delegate.engine) as session:
            filters = [
                col(AgentChatMessage.agent_id) == agent_id,
                col(AgentChatMessage.connection_id) == connection_id,
                col(AgentChatMessage.channel_id) == channel_id,
            ]
            if filter.from_date is not None:
                filters.append(col(AgentChatMessage.occurred_at) >= filter.from_date)
            if filter.to_date is not None:
                filters.append(col(AgentChatMessage.occurred_at) < filter.to_date)
            if cursor.before_occurred_at is not None:
                tiebreaker = col(AgentChatMessage.occurred_at) < cursor.before_occurred_at
                if cursor.before_id is not None:
                    tiebreaker = or_(
                        col(AgentChatMessage.occurred_at) < cursor.before_occurred_at,
                        and_(
                            col(AgentChatMessage.occurred_at) == cursor.before_occurred_at,
                            col(AgentChatMessage.id) < cursor.before_id,
                        ),
                    )
                filters.append(tiebreaker)

            query = (
                select(AgentChatMessage)
                .join(Agent, col(Agent.id) == col(AgentChatMessage.agent_id))
                .where(*filters, *agent_scope_predicates(authorization_scope))
                .order_by(
                    col(AgentChatMessage.occurred_at).desc(),
                    col(AgentChatMessage.id).desc(),
                )
                .limit(page_size + 1)
            )
            msgs_desc = list(session.exec(query).all())

            has_more = len(msgs_desc) > page_size
            msgs_desc = msgs_desc[:page_size]
            if not msgs_desc:
                return [], None

            oldest = msgs_desc[-1]
            next_cursor: ConversationsCursor | None = (
                ConversationsCursor(before_occurred_at=oldest.occurred_at, before_id=oldest.id) if has_more else None
            )
            msgs_desc.reverse()
            return msgs_desc, next_cursor

    def find_all_channel_messages(
        self,
        agent_id: UUID,
        connection_id: UUID,
        channel_id: str,
        filter: ConversationsFilter,
        authorization_scope: AuthorizationScope,
    ) -> list[AgentChatMessage]:
        """Return all messages for a channel in the filter range, ordered occurred_at ASC."""
        with Session(self.delegate.engine) as session:
            filters = [
                col(AgentChatMessage.agent_id) == agent_id,
                col(AgentChatMessage.connection_id) == connection_id,
                col(AgentChatMessage.channel_id) == channel_id,
            ]
            if filter.from_date is not None:
                filters.append(col(AgentChatMessage.occurred_at) >= filter.from_date)
            if filter.to_date is not None:
                filters.append(col(AgentChatMessage.occurred_at) < filter.to_date)
            query = (
                select(AgentChatMessage)
                .join(Agent, col(Agent.id) == col(AgentChatMessage.agent_id))
                .where(*filters, *agent_scope_predicates(authorization_scope))
                .order_by(
                    col(AgentChatMessage.occurred_at).asc(),
                    col(AgentChatMessage.id).asc(),
                )
            )
            return list(session.exec(query).all())

    def find_location_messages(
        self,
        agent_id: UUID,
        connection_id: UUID,
        channel_id: str,
        authorization_scope: AuthorizationScope,
        *,
        limit: int,
        thread: LocationThread | None = None,
        ids: list[UUID] | None = None,
        before: MessagePosition | None = None,
        until: MessagePosition | None = None,
        since: MessagePosition | None = None,
    ) -> list[AgentChatMessage]:
        """A channel's (or with ``thread`` one thread's) messages with text, newest first,
        in plain time order: ``before`` excludes its position, ``until`` and ``since``
        include theirs. Bounded by ``limit``, so a long history is never read whole."""
        message = AgentChatMessage
        filters = [
            col(message.agent_id) == agent_id,
            col(message.connection_id) == connection_id,
            col(message.channel_id) == channel_id,
            # Python's str.strip() and \S agree on what is blank.
            col(message.content).op("~")(r"\S"),
        ]
        if thread is not None:
            in_thread = col(message.id) == thread.root_id
            if thread.key is not None:
                in_thread = or_(in_thread, col(message.thread_id) == thread.key)
            filters.append(in_thread)
        if ids is not None:
            filters.append(col(message.id).in_(ids))
        position = sa.tuple_(col(message.occurred_at), col(message.id))
        if before is not None:
            filters.append(position < sa.tuple_(sa.literal(before.occurred_at), sa.literal(before.id)))
        if until is not None:
            filters.append(position <= sa.tuple_(sa.literal(until.occurred_at), sa.literal(until.id)))
        if since is not None:
            filters.append(position >= sa.tuple_(sa.literal(since.occurred_at), sa.literal(since.id)))
        with Session(self.delegate.engine) as session:
            query = (
                select(message)
                .join(Agent, col(Agent.id) == col(message.agent_id))
                .where(*filters, *agent_scope_predicates(authorization_scope))
                .order_by(col(message.occurred_at).desc(), col(message.id).desc())
                .limit(limit)
            )
            return list(session.exec(query).all())

    def find_unthreaded_times(
        self,
        agent_id: UUID,
        connection_id: UUID,
        channel_id: str,
        authorization_scope: AuthorizationScope,
        *,
        windows: list[tuple[datetime, datetime]],
    ) -> list[datetime]:
        """When the channel's messages with text and no thread id were posted, within any of
        ``windows`` (inclusive): the roots of threads named by their provider timestamp."""
        if not windows:
            return []
        message = AgentChatMessage
        occurred_at = col(message.occurred_at)
        with Session(self.delegate.engine) as session:
            query = (
                select(occurred_at)
                .join(Agent, col(Agent.id) == col(message.agent_id))
                .where(
                    col(message.agent_id) == agent_id,
                    col(message.connection_id) == connection_id,
                    col(message.channel_id) == channel_id,
                    col(message.thread_id).is_(None),
                    col(message.content).op("~")(r"\S"),
                    or_(*(occurred_at.between(start, end) for start, end in windows)),
                    *agent_scope_predicates(authorization_scope),
                )
            )
            return list(session.exec(query).all())

    def find_thread_sizes(
        self,
        agent_id: UUID,
        connection_id: UUID,
        channel_id: str,
        *,
        thread_ids: list[str],
        root_times: tuple[float, float] | None,
    ) -> dict[str, int]:
        """How many messages with text carry each thread id: those in ``thread_ids``, and
        the provider timestamps between ``root_times`` (epoch seconds), which name the
        threads whose root has no thread id of its own (Slack's ``thread_ts``)."""
        message = AgentChatMessage
        thread_id = col(message.thread_id)
        wanted = thread_id.in_(thread_ids)
        if root_times is not None:
            as_time = sa.case(
                (thread_id.op("~")(r"^[0-9]{1,12}(\.[0-9]+)?$"), sa.cast(thread_id, sa.Float)),
                else_=None,
            )
            wanted = or_(wanted, as_time.between(*root_times))
        query = (
            select(thread_id, sa.func.count())
            .where(
                col(message.agent_id) == agent_id,
                col(message.connection_id) == connection_id,
                col(message.channel_id) == channel_id,
                thread_id.is_not(None),
                wanted,
                col(message.content).op("~")(r"\S"),
            )
            .group_by(thread_id)
        )
        with Session(self.delegate.engine) as session:
            return {key: count for key, count in session.exec(query).all() if key is not None}


def _reviewed(row: AgentChatMessage) -> ReviewedMessage:
    return ReviewedMessage(
        id=row.id,
        stored_at=row.created_at,
        occurred_at=row.occurred_at,
        direction=row.direction,
        content=row.content,
    )
