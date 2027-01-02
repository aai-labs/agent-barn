from collections.abc import Collection
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

import sqlalchemy as sa
from injector import inject, singleton
from sqlmodel import Session, col, select

from api.domains.agents.models import Agent
from api.domains.communications.models import ListenInPost, ListenInPostRead
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate

MAX_RETURNED_POSTS = 15


@inject
@singleton
@dataclass
class ListenInPostRepository:
    delegate: PostgresRepositoryDelegate

    def record_unless_answered(
        self, post: ListenInPost, *, cutoff: datetime, seen_ids: Collection[UUID] = (), check_only: bool = False
    ) -> tuple[UUID | None, list[ListenInPostRead]]:
        """Record the post, or return what other Agents posted in its conversation since the cutoff.

        Once the Agent has seen posts (`seen_ids`), only newer ones that answer the same message count.
        With `check_only`, nothing is ever recorded.
        """
        conversation = (str(post.organization_id), post.platform_key, post.room_id, post.conversation_id)
        in_conversation = (
            col(ListenInPost.organization_id) == post.organization_id,
            col(ListenInPost.platform_key) == post.platform_key,
            col(ListenInPost.room_id) == post.room_id,
            col(ListenInPost.conversation_id) == post.conversation_id,
        )
        counts = [col(ListenInPost.created_at) > cutoff]
        if seen_ids:
            newest_seen = (
                select(sa.func.max(col(ListenInPost.created_at)))
                .where(*in_conversation, col(ListenInPost.id).in_(seen_ids))
                .scalar_subquery()
            )
            counts += [
                col(ListenInPost.created_at) > sa.func.coalesce(newest_seen, cutoff),
                # A runtime can merge several messages into one question. Every text contains an empty one.
                sa.or_(
                    sa.func.strpos(col(ListenInPost.question), post.question) > 0,
                    sa.func.strpos(post.question, col(ListenInPost.question)) > 0,
                ),
            ]
        with Session(self.delegate.engine) as session:
            # Without the lock, Agents posting at the same moment would each find an empty room.
            session.connection().execute(
                sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                {"key": ":".join(("listen-in-post", *conversation))},
            )
            rows = session.exec(
                select(ListenInPost, Agent.name)
                .join(Agent, col(Agent.id) == col(ListenInPost.agent_id))
                .where(
                    *in_conversation,
                    *counts,
                    col(ListenInPost.agent_id) != post.agent_id,
                )
                .order_by(col(ListenInPost.created_at).desc(), col(ListenInPost.id).desc())
                .limit(MAX_RETURNED_POSTS)
            ).all()
            if rows or check_only:
                return None, [
                    ListenInPostRead(id=answer.id, agent_name=name, question=answer.question, text=answer.text)
                    for answer, name in reversed(rows)
                ]
            post_id = post.id
            post.created_at = post.updated_at = datetime.now(UTC)
            session.add(post)
            session.commit()
            return post_id, []

    def release(self, post_id: UUID, agent_id: UUID) -> bool:
        """Forget a post that never reached the room; False when the Agent has no such post."""
        with Session(self.delegate.engine) as session:
            result = session.exec(
                sa.delete(ListenInPost).where(
                    col(ListenInPost.id) == post_id,
                    col(ListenInPost.agent_id) == agent_id,
                )
            )
            session.commit()
            return bool(result.rowcount)

    def prune(self, *, before: datetime, batch_size: int = 2500) -> int:
        """Delete up to one batch of the oldest posts recorded before the given time."""
        with Session(self.delegate.engine) as session:
            result = session.exec(
                sa.delete(ListenInPost).where(
                    col(ListenInPost.id).in_(
                        select(ListenInPost.id)
                        .where(col(ListenInPost.created_at) < before)
                        .order_by(col(ListenInPost.created_at), col(ListenInPost.id))
                        .limit(batch_size)
                        .with_for_update(skip_locked=True)
                    )
                )
            )
            session.commit()
            return int(result.rowcount or 0)
