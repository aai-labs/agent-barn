from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

import sqlalchemy as sa
from injector import inject, singleton
from sqlmodel import Session, col, select, update

from api.domains.communications.models import CommunicationConnection
from api.domains.slack_links.models import SlackLink, SlackLinkCode, SlackLinkMethod
from api.domains.users.models import User
from api.domains.users.organization_users.models import OrganizationUser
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

    def create_code(
        self, *, organization_id: UUID, membership_id: UUID, code_hash: str, expires_at: datetime, now: datetime
    ) -> SlackLinkCode:
        """A new code for the Member; their earlier unused codes stop working."""
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            session.exec(
                update(SlackLinkCode)
                .where(
                    col(SlackLinkCode.membership_id) == membership_id,
                    col(SlackLinkCode.consumed_at).is_(None),
                )
                .values(expires_at=now)
            )
            code = SlackLinkCode(
                organization_id=organization_id,
                membership_id=membership_id,
                code_hash=code_hash,
                expires_at=expires_at,
            )
            session.add(code)
            session.commit()
            return code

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

    def active(self, organization_id: UUID, team_id: str, slack_user_id: str) -> SlackLink | None:
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            return session.exec(
                select(SlackLink).where(
                    col(SlackLink.organization_id) == organization_id,
                    col(SlackLink.slack_team_id) == team_id,
                    col(SlackLink.slack_user_id) == slack_user_id,
                    col(SlackLink.unlinked_at).is_(None),
                )
            ).one_or_none()

    def link_of_member(self, organization_id: UUID, team_id: str, membership_id: UUID) -> SlackLink | None:
        """The Member's active link in this workspace, if they have one."""
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            return session.exec(
                select(SlackLink).where(
                    col(SlackLink.organization_id) == organization_id,
                    col(SlackLink.slack_team_id) == team_id,
                    col(SlackLink.membership_id) == membership_id,
                    col(SlackLink.unlinked_at).is_(None),
                )
            ).one_or_none()

    def membership(self, membership_id: UUID) -> OrganizationUser | None:
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            return session.get(OrganizationUser, membership_id)

    def member_name(self, membership_id: UUID) -> str | None:
        with Session(self.delegate.engine) as session:
            user = session.exec(
                select(User)
                .join(OrganizationUser, col(OrganizationUser.user_id) == col(User.id))
                .where(col(OrganizationUser.id) == membership_id)
            ).one_or_none()
            return (user.full_name or user.email) if user else None

    def member_with_verified_email(self, organization_id: UUID, email: str) -> OrganizationUser | None:
        """The Organization's Membership of the User whose verified email this is, if exactly one."""
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            rows = session.exec(
                select(OrganizationUser)
                .join(User, col(User.id) == col(OrganizationUser.user_id))
                .where(
                    col(OrganizationUser.organization_id) == organization_id,
                    sa.func.lower(col(User.email)) == email.strip().lower(),
                    col(User.email_verified_at).is_not(None),
                )
                .limit(2)
            ).all()
            return rows[0] if len(rows) == 1 else None

    def link(
        self,
        *,
        organization_id: UUID,
        membership_id: UUID,
        identity: SlackIdentity,
        method: SlackLinkMethod,
        now: datetime,
    ) -> SlackLink:
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            link = self._link(session, organization_id, membership_id, identity, method, now)
            session.commit()
            return link

    def spend_code(
        self, *, organization_id: UUID, code_hash: str, identity: SlackIdentity, now: datetime
    ) -> SlackLink | None:
        """Link the Slack user to the code's Member, once, while the code is unexpired."""
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            code = session.exec(
                select(SlackLinkCode)
                .where(
                    col(SlackLinkCode.code_hash) == code_hash,
                    col(SlackLinkCode.organization_id) == organization_id,
                )
                .with_for_update()
            ).one_or_none()
            if code is None or code.consumed_at is not None or code.expires_at <= now:
                return None
            link = self._link(session, organization_id, code.membership_id, identity, SlackLinkMethod.CODE, now)
            code.consumed_at = now
            code.link_id = link.id
            session.add(code)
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
