from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

import sqlalchemy as sa
from injector import inject, singleton
from sqlmodel import Session, col, select, update

from api.domains.communications.models import CommunicationConnection
from api.domains.slack_links.models import SlackLink, SlackLinkMethod, SlackLinkRequest
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate


@dataclass(frozen=True)
class SlackIdentity:
    team_id: str
    team_name: str | None
    user_id: str
    user_name: str | None


@inject
@singleton
@dataclass
class SlackLinkRepository:
    delegate: PostgresRepositoryDelegate

    def create_request(
        self, *, organization_id: UUID, identity: SlackIdentity, token_hash: str, expires_at: datetime, now: datetime
    ) -> SlackLinkRequest:
        """A new link for the Slack user; the earlier unused links sent to them stop working."""
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            session.exec(
                update(SlackLinkRequest)
                .where(
                    col(SlackLinkRequest.organization_id) == organization_id,
                    col(SlackLinkRequest.slack_team_id) == identity.team_id,
                    col(SlackLinkRequest.slack_user_id) == identity.user_id,
                    col(SlackLinkRequest.consumed_at).is_(None),
                    col(SlackLinkRequest.expires_at) > now,
                )
                .values(expires_at=now)
            )
            request = SlackLinkRequest(
                organization_id=organization_id,
                slack_team_id=identity.team_id,
                slack_team_name=identity.team_name,
                slack_user_id=identity.user_id,
                slack_user_name=identity.user_name,
                token_hash=token_hash,
                expires_at=expires_at,
            )
            session.add(request)
            session.commit()
            return request

    def pending_request(self, organization_id: UUID, token_hash: str, now: datetime) -> SlackLinkRequest | None:
        """The Organization's unused, unexpired link with this hash."""
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            return session.exec(
                select(SlackLinkRequest).where(
                    col(SlackLinkRequest.token_hash) == token_hash,
                    col(SlackLinkRequest.organization_id) == organization_id,
                    col(SlackLinkRequest.consumed_at).is_(None),
                    col(SlackLinkRequest.expires_at) > now,
                )
            ).one_or_none()

    def links_of(self, membership_id: UUID) -> list[SlackLink]:
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            return list(
                session.exec(
                    select(SlackLink)
                    .where(col(SlackLink.membership_id) == membership_id, col(SlackLink.unlinked_at).is_(None))
                    .order_by(col(SlackLink.created_at))
                )
            )

    def unlink(self, link_id: UUID, membership_id: UUID, now: datetime) -> bool:
        with Session(self.delegate.engine) as session:
            ended = session.exec(
                update(SlackLink)
                .where(
                    col(SlackLink.id) == link_id,
                    col(SlackLink.membership_id) == membership_id,
                    col(SlackLink.unlinked_at).is_(None),
                )
                .values(unlinked_at=now)
                .returning(col(SlackLink.id))
            ).first()
            session.commit()
            return ended is not None

    def spend_request(
        self, *, organization_id: UUID, token_hash: str, membership_id: UUID, now: datetime
    ) -> SlackLink | None:
        """Link the Member to the Slack user the link was sent to, once, while the link is unexpired."""
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            request = session.exec(
                select(SlackLinkRequest)
                .where(
                    col(SlackLinkRequest.token_hash) == token_hash,
                    col(SlackLinkRequest.organization_id) == organization_id,
                )
                .with_for_update()
            ).one_or_none()
            if request is None or request.consumed_at is not None or request.expires_at <= now:
                return None
            identity = SlackIdentity(
                request.slack_team_id, request.slack_team_name, request.slack_user_id, request.slack_user_name
            )
            link = self._link(session, organization_id, membership_id, identity, SlackLinkMethod.COMMAND, now)
            request.consumed_at = now
            request.link_id = link.id
            session.add(request)
            session.commit()
            return link

    def remember_workspace(self, connection_id: UUID, team_id: str) -> None:
        with Session(self.delegate.engine) as session:
            session.exec(
                update(CommunicationConnection)
                .where(
                    col(CommunicationConnection.id) == connection_id,
                    col(CommunicationConnection.external_workspace_id).is_(None),
                )
                .values(external_workspace_id=team_id)
            )
            session.commit()

    @staticmethod
    def _link(
        session: Session,
        organization_id: UUID,
        membership_id: UUID,
        identity: SlackIdentity,
        method: SlackLinkMethod,
        now: datetime,
    ) -> SlackLink:
        # Links made at the same moment in one workspace wait for each other, so each sees the
        # other's link and ends it instead of both inserting an active one.
        session.connection().execute(
            sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"slack_link:{organization_id}:{identity.team_id}"},
        )
        # A Slack user is one Member per workspace, and a Member one Slack user: relinking ends the old link.
        session.exec(
            update(SlackLink)
            .where(
                col(SlackLink.organization_id) == organization_id,
                col(SlackLink.slack_team_id) == identity.team_id,
                col(SlackLink.unlinked_at).is_(None),
                sa.or_(
                    col(SlackLink.slack_user_id) == identity.user_id,
                    col(SlackLink.membership_id) == membership_id,
                ),
            )
            .values(unlinked_at=now)
        )
        link = SlackLink(
            organization_id=organization_id,
            membership_id=membership_id,
            slack_team_id=identity.team_id,
            slack_team_name=identity.team_name,
            slack_user_id=identity.user_id,
            slack_user_name=identity.user_name,
            method=method.value,
        )
        session.add(link)
        session.flush()
        return link
