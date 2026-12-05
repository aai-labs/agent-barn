import enum
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID, uuid4

import sqlalchemy as sa
from injector import inject, singleton
from sqlmodel import Session, col, select

from api.domains.agents.models import Agent
from api.domains.events.catalog import EVENT_REGISTRY
from api.domains.events.models import (
    ActorIdentity,
    ActorIdentityType,
    EventDelivery,
    SubjectIdentity,
    SubjectIdentityType,
)
from api.domains.events.repository import OutboxMessageRepository
from api.domains.organizations.models import Organization
from api.domains.shared_transcripts.models import (
    CopiedMessage,
    SharedTranscript,
    SharedTranscriptMessage,
    SharedTranscriptSourceKind,
)
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate


@dataclass(frozen=True)
class AuditActor:
    user_id: UUID
    display: str
    platform: bool = False
    """A Platform Administrator acting from outside the Organization, so the actor holds no Organization."""


@dataclass(frozen=True)
class TakeDown:
    transcript: SharedTranscript
    organization_name: str
    already_revoked: bool
    delivery_ids: list[UUID]


class RestoreOutcome(enum.Enum):
    RESTORED = "restored"
    NOT_FOUND = "not_found"
    TAKEN_DOWN = "taken_down"
    AGENT_DELETED = "agent_deleted"
    FORBIDDEN = "forbidden"


@dataclass(frozen=True)
class Restore:
    outcome: RestoreOutcome
    transcript: SharedTranscript | None = None
    delivery_ids: list[UUID] = field(default_factory=list)


@dataclass(frozen=True)
class ListedShares:
    """One page of shares, each with whether its Agent is deleted, and the counts around it."""

    rows: list[tuple[SharedTranscript, bool]]
    total: int
    live_count: int
    revoked_count: int


@inject
@singleton
@dataclass
class SharedTranscriptRepository:
    delegate: PostgresRepositoryDelegate
    outbox: OutboxMessageRepository

    def create(
        self,
        transcript: SharedTranscript,
        messages: list[CopiedMessage],
        actor: AuditActor,
        event_name: str,
    ) -> list[UUID]:
        """Store the snapshot and stage its audit event in one transaction."""
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            session.add(transcript)
            session.flush()
            for position, message in enumerate(messages):
                session.add(
                    SharedTranscriptMessage(
                        shared_transcript_id=transcript.id,
                        position=position,
                        from_agent=message.from_agent,
                        sender_label=message.sender_label,
                        content=message.content,
                        thread=message.thread,
                    )
                )
            delivery_ids = self._stage_event(session, transcript, actor, event_name, transcript.created_at)
            session.commit()
            return delivery_ids

    def get_in_organization(self, transcript_id: UUID, organization_id: UUID) -> SharedTranscript | None:
        with Session(self.delegate.engine) as session:
            return session.exec(
                select(SharedTranscript).where(
                    col(SharedTranscript.id) == transcript_id,
                    col(SharedTranscript.organization_id) == organization_id,
                )
            ).one_or_none()

    def list_in_organization(
        self,
        organization_id: UUID,
        *,
        shared_by_user_id: UUID | None,
        offset: int,
        limit: int,
        agent_id: UUID | None = None,
        live: bool | None = None,
        title_contains: str | None = None,
    ) -> ListedShares:
        """Newest first, each with whether its Agent is deleted, with the page's total and
        how many are live and not. ``shared_by_user_id`` narrows the list to one sharer's,
        ``agent_id`` to one Agent's, ``title_contains`` to titles holding it (ignoring case).
        ``live`` picks the live links (not revoked, Agent not deleted) or every other one;
        the two counts ignore it."""
        conditions = [col(SharedTranscript.organization_id) == organization_id]
        if shared_by_user_id is not None:
            conditions.append(col(SharedTranscript.shared_by_user_id) == shared_by_user_id)
        if agent_id is not None:
            conditions.append(col(SharedTranscript.agent_id) == agent_id)
        if title_contains:
            pattern = re.sub(r"([\\%_])", r"\\\1", title_contains)
            conditions.append(col(SharedTranscript.title).ilike(f"%{pattern}%", escape="\\"))
        is_live = sa.and_(col(SharedTranscript.revoked_at).is_(None), col(Agent.deleted_at).is_(None))
        with Session(self.delegate.engine) as session:
            live_count, other_count = session.exec(
                select(sa.func.count().filter(is_live), sa.func.count().filter(sa.not_(is_live)))
                .select_from(SharedTranscript)
                .join(Agent, col(Agent.id) == col(SharedTranscript.agent_id))
                .where(*conditions)
            ).one()
            if live is not None:
                conditions.append(is_live if live else sa.not_(is_live))
            rows = session.exec(
                select(SharedTranscript, col(Agent.deleted_at).is_not(None))
                .join(Agent, col(Agent.id) == col(SharedTranscript.agent_id))
                .where(*conditions)
                .order_by(col(SharedTranscript.created_at).desc(), col(SharedTranscript.id).desc())
                .offset(offset)
                .limit(limit)
            ).all()
            total = live_count + other_count if live is None else live_count if live else other_count
            return ListedShares(
                rows=[(transcript, bool(agent_deleted)) for transcript, agent_deleted in rows],
                total=total,
                live_count=live_count,
                revoked_count=other_count,
            )

    def list_live_from(
        self,
        agent_id: UUID,
        *,
        kinds: Sequence[SharedTranscriptSourceKind],
        channel_id: str,
        connection_id: UUID | None = None,
        thread_id: str | None = None,
        limit: int,
    ) -> list[SharedTranscript]:
        """An Agent's live shares from one place, newest first. ``connection_id`` and
        ``thread_id`` narrow it when given."""
        conditions = [
            col(SharedTranscript.agent_id) == agent_id,
            col(SharedTranscript.source_kind).in_([kind.value for kind in kinds]),
            col(SharedTranscript.source_channel_id) == channel_id,
            col(SharedTranscript.revoked_at).is_(None),
        ]
        if connection_id is not None:
            conditions.append(col(SharedTranscript.source_connection_id) == connection_id)
        if thread_id is not None:
            conditions.append(col(SharedTranscript.source_thread_id) == thread_id)
        with Session(self.delegate.engine) as session:
            return list(
                session.exec(
                    select(SharedTranscript)
                    .where(*conditions)
                    .order_by(col(SharedTranscript.created_at).desc(), col(SharedTranscript.id).desc())
                    .limit(limit)
                ).all()
            )

    def update_title(self, transcript_id: UUID, organization_id: UUID, title: str) -> SharedTranscript | None:
        """Rename a live Shared Transcript; a revoked or missing one is left alone."""
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            transcript = session.exec(
                select(SharedTranscript)
                .where(
                    col(SharedTranscript.id) == transcript_id,
                    col(SharedTranscript.organization_id) == organization_id,
                    col(SharedTranscript.revoked_at).is_(None),
                )
                .with_for_update()
            ).one_or_none()
            if transcript is None:
                return None
            transcript.title = title
            session.add(transcript)
            session.commit()
            return transcript

    def revoke(
        self,
        transcript_id: UUID,
        organization_id: UUID,
        actor: AuditActor,
        event_name: str,
        now: datetime,
    ) -> list[UUID]:
        """Revoke once; a second revoke changes nothing and records nothing."""
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            transcript = session.exec(
                select(SharedTranscript)
                .where(
                    col(SharedTranscript.id) == transcript_id,
                    col(SharedTranscript.organization_id) == organization_id,
                )
                .with_for_update()
            ).one_or_none()
            if transcript is None or transcript.revoked_at is not None:
                return []
            transcript.revoked_at = now
            transcript.revoked_by_user_id = actor.user_id
            session.add(transcript)
            session.flush()
            delivery_ids = self._stage_event(session, transcript, actor, event_name, now)
            session.commit()
            return delivery_ids

    def take_down(self, token_hash: str, actor: AuditActor, event_name: str, now: datetime) -> TakeDown | None:
        """Take down the Shared Transcript holding this token, in any Organization, so it
        can't be restored. One already revoked is taken down too; one already taken down is
        left as it is and records nothing."""
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            found = session.exec(
                select(SharedTranscript, Organization.name)
                .join(Organization, col(Organization.id) == col(SharedTranscript.organization_id))
                .where(col(SharedTranscript.token_hash) == token_hash)
                .with_for_update(of=SharedTranscript)
            ).one_or_none()
            if found is None:
                return None
            transcript, organization_name = found
            already_revoked = transcript.revoked_at is not None
            if transcript.taken_down_at is not None:
                return TakeDown(transcript, organization_name, already_revoked=True, delivery_ids=[])
            # Revoked by the Organization or not, a takedown holds it down: the Organization
            # can restore its own revocation, never a takedown.
            if not already_revoked:
                transcript.revoked_at = now
                transcript.revoked_by_user_id = actor.user_id
            transcript.taken_down_at = now
            session.add(transcript)
            session.flush()
            delivery_ids = self._stage_event(session, transcript, actor, event_name, now)
            session.commit()
            return TakeDown(transcript, organization_name, already_revoked=already_revoked, delivery_ids=delivery_ids)

    def restore(
        self,
        transcript_id: UUID,
        organization_id: UUID,
        actor: AuditActor,
        event_name: str,
        now: datetime,
        *,
        allowed: Callable[[SharedTranscript], bool],
    ) -> Restore:
        """Reopen a revoked Shared Transcript's Share Link. A live one is left alone and
        records nothing; a taken-down one, or one whose Agent is deleted, stays revoked.
        ``allowed`` decides whether the caller may restore the row as locked, so a
        revocation made meanwhile is judged by who made it; it is weighed after those
        outcomes, which say more."""
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            found = session.exec(
                select(SharedTranscript, col(Agent.deleted_at).is_not(None))
                .join(Agent, col(Agent.id) == col(SharedTranscript.agent_id))
                .where(
                    col(SharedTranscript.id) == transcript_id,
                    col(SharedTranscript.organization_id) == organization_id,
                )
                .with_for_update(of=SharedTranscript)
            ).one_or_none()
            if found is None:
                return Restore(RestoreOutcome.NOT_FOUND)
            transcript, agent_deleted = found
            if transcript.taken_down_at is not None:
                return Restore(RestoreOutcome.TAKEN_DOWN, transcript)
            if agent_deleted:
                return Restore(RestoreOutcome.AGENT_DELETED, transcript)
            if not allowed(transcript):
                return Restore(RestoreOutcome.FORBIDDEN, transcript)
            if transcript.revoked_at is None:
                return Restore(RestoreOutcome.RESTORED, transcript)
            transcript.revoked_at = None
            transcript.revoked_by_user_id = None
            session.add(transcript)
            session.flush()
            delivery_ids = self._stage_event(session, transcript, actor, event_name, now)
            session.commit()
            return Restore(RestoreOutcome.RESTORED, transcript, delivery_ids)

    def is_live(self, token_hash: str) -> bool:
        """Whether a Share Link would read: the cheap check before the read is rate limited."""
        with Session(self.delegate.engine) as session:
            return session.exec(self._live(token_hash).with_only_columns(col(SharedTranscript.id))).first() is not None

    @staticmethod
    def _live(token_hash: str):
        return (
            select(SharedTranscript)
            .join(Agent, col(Agent.id) == col(SharedTranscript.agent_id))
            .where(
                col(SharedTranscript.token_hash) == token_hash,
                col(SharedTranscript.revoked_at).is_(None),
                col(Agent.deleted_at).is_(None),
            )
        )

    def read_public(self, token_hash: str) -> tuple[SharedTranscript, list[SharedTranscriptMessage]] | None:
        """Return a live Shared Transcript and its messages, counting the view.

        Live means not revoked and its Agent not deleted. Anything else reads as
        absent, so the caller cannot tell a revoked link from an unknown one.
        """
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            transcript = session.exec(self._live(token_hash)).one_or_none()
            if transcript is None:
                return None
            session.exec(
                sa.update(SharedTranscript)
                .where(col(SharedTranscript.id) == transcript.id)
                .values(view_count=SharedTranscript.view_count + 1)
            )
            messages = list(
                session.exec(
                    select(SharedTranscriptMessage)
                    .where(col(SharedTranscriptMessage.shared_transcript_id) == transcript.id)
                    .order_by(col(SharedTranscriptMessage.position))
                )
            )
            session.commit()
            return transcript, messages

    def _stage_event(
        self,
        session: Session,
        transcript: SharedTranscript,
        actor: AuditActor,
        event_name: str,
        occurred_at: datetime,
    ) -> list[UUID]:
        event = EVENT_REGISTRY.build_event(
            event_name=event_name,
            schema_version=1,
            occurred_at=occurred_at,
            organization_id=transcript.organization_id,
            actor=ActorIdentity(
                type=ActorIdentityType.USER,
                id=actor.user_id,
                organization_id=None if actor.platform else transcript.organization_id,
            ),
            subject=SubjectIdentity(
                type=SubjectIdentityType.AGENT, id=transcript.agent_id, organization_id=transcript.organization_id
            ),
            correlation_id=uuid4(),
            payload={
                "organization_id": transcript.organization_id,
                "agent_id": transcript.agent_id,
                "shared_transcript_id": transcript.id,
                "title": transcript.title,
                "message_count": transcript.message_count,
                "actor_display": actor.display,
                "subject_display": transcript.agent_name,
            },
        )
        self.outbox.stage(session=session, event=event, registry=EVENT_REGISTRY)
        return list(session.exec(select(EventDelivery.id).where(EventDelivery.event_id == event.event_id)))
