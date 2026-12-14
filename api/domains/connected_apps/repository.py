from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID, uuid4

from injector import inject, singleton
from sqlalchemy import delete, exists, text, update
from sqlmodel import Session, col, select

from api.domains.api_keys.models import ApiKeyAccessMode
from api.domains.connected_apps.models import (
    ConnectedApp,
    ConnectedAppToken,
    ConnectedAppTokenKind,
    OAuthAuthorization,
    OAuthClient,
)
from api.domains.events.catalog import CONNECTED_APP_AUTHORIZED, CONNECTED_APP_REVOKED, EVENT_REGISTRY
from api.domains.events.models import (
    ActorIdentity,
    ActorIdentityType,
    EventDelivery,
    EventScope,
    SubjectIdentity,
    SubjectIdentityType,
)
from api.domains.events.repository import OutboxMessageRepository
from api.domains.organizations.models import Organization
from api.domains.users.models import User
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate


def grant_lock_key(user_id: UUID, organization_id: UUID, oauth_client_id: UUID) -> str:
    """The advisory lock that one person's grants to one app in one Organization are replaced under."""
    return f"connected-app:{user_id}:{organization_id}:{oauth_client_id}"


@dataclass(frozen=True)
class PurgeCounts:
    authorizations: int
    tokens: int
    clients: int


@inject
@singleton
@dataclass
class OAuthClientRepository:
    delegate: PostgresRepositoryDelegate

    def get_by_client_id(self, client_id: str) -> OAuthClient | None:
        return self.delegate.find_one(OAuthClient, client_id=client_id)

    def save(self, client: OAuthClient) -> OAuthClient:
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            merged = session.merge(client)
            session.commit()
            return merged

    def purge(self, now: datetime, unused_clients_before: datetime) -> PurgeCounts:
        """Delete expired authorization requests and tokens, and clients no one connected that are now stale."""
        with Session(self.delegate.engine) as session:
            authorizations = session.exec(delete(OAuthAuthorization).where(col(OAuthAuthorization.expires_at) < now))
            tokens = session.exec(delete(ConnectedAppToken).where(col(ConnectedAppToken.expires_at) < now))
            clients = session.exec(
                delete(OAuthClient).where(
                    col(OAuthClient.created_at) < unused_clients_before,
                    ~exists().where(col(ConnectedApp.oauth_client_id) == OAuthClient.id),
                    ~exists().where(col(OAuthAuthorization.oauth_client_id) == OAuthClient.id),
                )
            )
            session.commit()
            return PurgeCounts(
                authorizations=int(authorizations.rowcount or 0),
                tokens=int(tokens.rowcount or 0),
                clients=int(clients.rowcount or 0),
            )


@dataclass(frozen=True)
class Approval:
    user_id: UUID
    user_display: str
    access_mode: ApiKeyAccessMode
    code_hash: str
    code_expires_at: datetime


@inject
@singleton
@dataclass
class OAuthAuthorizationRepository:
    delegate: PostgresRepositoryDelegate
    outbox: OutboxMessageRepository

    def create(self, authorization: OAuthAuthorization) -> OAuthAuthorization:
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            session.add(authorization)
            session.commit()
            return authorization

    def get(self, authorization_id: UUID) -> tuple[OAuthAuthorization, OAuthClient] | None:
        with Session(self.delegate.engine) as session:
            row = session.exec(
                select(OAuthAuthorization, OAuthClient)
                .join(OAuthClient, col(OAuthClient.id) == OAuthAuthorization.oauth_client_id)
                .where(OAuthAuthorization.id == authorization_id)
            ).one_or_none()
            return (row[0], row[1]) if row else None

    def _lock_pending(self, session: Session, authorization_id: UUID, now: datetime) -> OAuthAuthorization | None:
        return session.exec(
            select(OAuthAuthorization)
            .where(
                OAuthAuthorization.id == authorization_id,
                col(OAuthAuthorization.code_hash).is_(None),
                col(OAuthAuthorization.expires_at) > now,
            )
            .with_for_update()
        ).one_or_none()

    def approve(
        self, authorization_id: UUID, client: OAuthClient, approval: Approval, now: datetime
    ) -> tuple[OAuthAuthorization, list[UUID]] | None:
        """Record the person's consent and the code's hash, with its audit event, unless it was answered meanwhile."""
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            authorization = self._lock_pending(session, authorization_id, now)
            if authorization is None:
                return None
            authorization.user_id = approval.user_id
            authorization.granted_access_mode = approval.access_mode
            authorization.code_hash = approval.code_hash
            authorization.expires_at = approval.code_expires_at
            session.add(authorization)
            event = EVENT_REGISTRY.build_event(
                event_name=CONNECTED_APP_AUTHORIZED,
                schema_version=1,
                occurred_at=now,
                organization_id=authorization.organization_id,
                event_scope=EventScope.ORGANIZATION,
                actor=ActorIdentity(type=ActorIdentityType.USER, id=approval.user_id),
                subject=SubjectIdentity(type=SubjectIdentityType.USER, id=approval.user_id),
                correlation_id=uuid4(),
                payload={
                    "user_id": approval.user_id,
                    "request_id": authorization.id,
                    "client_id": client.client_id,
                    "client_name": client.client_name,
                    "access_mode": approval.access_mode.value,
                    "actor_display": approval.user_display,
                    "subject_display": approval.user_display,
                },
            )
            self.outbox.stage(session=session, event=event, registry=EVENT_REGISTRY)
            session.flush()
            delivery_ids = list(session.exec(select(EventDelivery.id).where(EventDelivery.event_id == event.event_id)))
            session.commit()
            return authorization, delivery_ids

    def deny(self, authorization_id: UUID, now: datetime) -> OAuthAuthorization | None:
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            authorization = self._lock_pending(session, authorization_id, now)
            if authorization is None:
                return None
            session.delete(authorization)
            session.commit()
            return authorization


@dataclass(frozen=True)
class NewTokens:
    access_hash: str
    access_expires_at: datetime
    refresh_hash: str
    refresh_expires_at: datetime


@inject
@singleton
@dataclass
class ConnectedAppRepository:
    delegate: PostgresRepositoryDelegate
    outbox: OutboxMessageRepository

    def list_active(
        self, user_id: UUID, security_stamp: str, now: datetime
    ) -> list[tuple[ConnectedApp, OAuthClient, Organization]]:
        """The User's grants an app can still use: unrevoked, from their current security stamp, with a live
        refresh token."""
        live_refresh_token = exists().where(
            col(ConnectedAppToken.connected_app_id) == ConnectedApp.id,
            col(ConnectedAppToken.kind) == ConnectedAppTokenKind.REFRESH,
            col(ConnectedAppToken.used_at).is_(None),
            col(ConnectedAppToken.revoked_at).is_(None),
            col(ConnectedAppToken.expires_at) > now,
        )
        with Session(self.delegate.engine) as session:
            rows = session.exec(
                select(ConnectedApp, OAuthClient, Organization)
                .join(OAuthClient, col(OAuthClient.id) == ConnectedApp.oauth_client_id)
                .join(Organization, col(Organization.id) == ConnectedApp.organization_id)
                .where(
                    ConnectedApp.user_id == user_id,
                    col(ConnectedApp.revoked_at).is_(None),
                    ConnectedApp.security_stamp == security_stamp,
                    live_refresh_token,
                )
                .order_by(col(ConnectedApp.created_at).desc())
            ).all()
            return [(row[0], row[1], row[2]) for row in rows]

    def revoke_owned(
        self, user_id: UUID, connected_app_id: UUID, now: datetime, actor_display: str
    ) -> tuple[ConnectedApp | None, list[UUID]]:
        """Revoke one of the User's grants with its audit event; revoking a revoked grant changes nothing."""
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            row = session.exec(
                select(ConnectedApp, OAuthClient)
                .join(OAuthClient, col(OAuthClient.id) == ConnectedApp.oauth_client_id)
                .where(ConnectedApp.id == connected_app_id, ConnectedApp.user_id == user_id)
                .with_for_update(of=ConnectedApp)
            ).one_or_none()
            if row is None:
                return None, []
            connected_app, client = row
            if connected_app.revoked_at is not None:
                return connected_app, []
            connected_app.revoked_at = now
            session.add(connected_app)
            event = EVENT_REGISTRY.build_event(
                event_name=CONNECTED_APP_REVOKED,
                schema_version=1,
                occurred_at=now,
                organization_id=connected_app.organization_id,
                event_scope=EventScope.ORGANIZATION,
                actor=ActorIdentity(type=ActorIdentityType.USER, id=user_id),
                subject=SubjectIdentity(type=SubjectIdentityType.USER, id=user_id),
                correlation_id=uuid4(),
                payload={
                    "user_id": user_id,
                    "connected_app_id": connected_app.id,
                    "client_id": client.client_id,
                    "client_name": client.client_name,
                    "access_mode": connected_app.access_mode.value,
                    "actor_display": actor_display,
                    "subject_display": actor_display,
                },
            )
            self.outbox.stage(session=session, event=event, registry=EVENT_REGISTRY)
            session.flush()
            delivery_ids = list(session.exec(select(EventDelivery.id).where(EventDelivery.event_id == event.event_id)))
            session.commit()
            return connected_app, delivery_ids

    @staticmethod
    def _add_tokens(session: Session, connected_app_id: UUID, tokens: NewTokens) -> None:
        session.add_all(
            [
                ConnectedAppToken(
                    connected_app_id=connected_app_id,
                    kind=ConnectedAppTokenKind.ACCESS,
                    token_hash=tokens.access_hash,
                    expires_at=tokens.access_expires_at,
                ),
                ConnectedAppToken(
                    connected_app_id=connected_app_id,
                    kind=ConnectedAppTokenKind.REFRESH,
                    token_hash=tokens.refresh_hash,
                    expires_at=tokens.refresh_expires_at,
                ),
            ]
        )

    def redeem_code(
        self,
        code_hash: str,
        now: datetime,
        accepts: Callable[[OAuthAuthorization, OAuthClient], bool],
        tokens: NewTokens,
    ) -> ConnectedApp | None:
        """Spend an approved, unexpired code the caller accepts, creating the Connected App and its first tokens.
        The person's earlier grants to the same client in that Organization are revoked: the new one replaces them."""
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            row = session.exec(
                select(OAuthAuthorization, OAuthClient)
                .join(OAuthClient, col(OAuthClient.id) == OAuthAuthorization.oauth_client_id)
                .where(
                    OAuthAuthorization.code_hash == code_hash,
                    col(OAuthAuthorization.used_at).is_(None),
                    col(OAuthAuthorization.expires_at) > now,
                )
                .with_for_update(of=OAuthAuthorization)
            ).one_or_none()
            if row is None or not accepts(*row):
                return None
            authorization, client = row
            user = session.get(User, authorization.user_id) if authorization.user_id else None
            if user is None or authorization.granted_access_mode is None:
                return None
            authorization.used_at = now
            session.add(authorization)
            session.connection().execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                {"key": grant_lock_key(user.id, authorization.organization_id, client.id)},
            )
            session.exec(
                update(ConnectedApp)
                .where(
                    col(ConnectedApp.user_id) == user.id,
                    col(ConnectedApp.organization_id) == authorization.organization_id,
                    col(ConnectedApp.oauth_client_id) == client.id,
                    col(ConnectedApp.revoked_at).is_(None),
                )
                .values(revoked_at=now)
            )
            connected_app = ConnectedApp(
                user_id=user.id,
                organization_id=authorization.organization_id,
                oauth_client_id=client.id,
                access_mode=authorization.granted_access_mode,
                security_stamp=user.security_stamp,
            )
            session.add(connected_app)
            session.flush()
            self._add_tokens(session, connected_app.id, tokens)
            session.commit()
            return connected_app

    def rotate_refresh_token(
        self, refresh_hash: str, client_id: str, now: datetime, tokens: NewTokens
    ) -> ConnectedApp | None:
        """Swap a refresh token for new tokens; presenting one already swapped revokes the whole Connected App."""
        with Session(self.delegate.engine, expire_on_commit=False) as session:
            row = session.exec(
                select(ConnectedAppToken, ConnectedApp, OAuthClient)
                .join(ConnectedApp, col(ConnectedApp.id) == ConnectedAppToken.connected_app_id)
                .join(OAuthClient, col(OAuthClient.id) == ConnectedApp.oauth_client_id)
                .where(
                    ConnectedAppToken.token_hash == refresh_hash,
                    ConnectedAppToken.kind == ConnectedAppTokenKind.REFRESH,
                )
                .with_for_update(of=[ConnectedAppToken, ConnectedApp])
            ).one_or_none()
            if row is None:
                return None
            token, connected_app, client = row
            if client.client_id != client_id or connected_app.revoked_at is not None:
                return None
            if token.used_at is not None or token.revoked_at is not None:
                connected_app.revoked_at = now
                session.add(connected_app)
                session.commit()
                return None
            user = session.get(User, connected_app.user_id)
            if token.expires_at <= now or user is None or user.security_stamp != connected_app.security_stamp:
                return None
            token.used_at = now
            session.add(token)
            self._add_tokens(session, connected_app.id, tokens)
            session.commit()
            return connected_app

    def find_access_token(self, access_hash: str) -> tuple[ConnectedAppToken, ConnectedApp] | None:
        with Session(self.delegate.engine) as session:
            row = session.exec(
                select(ConnectedAppToken, ConnectedApp)
                .join(ConnectedApp, col(ConnectedApp.id) == ConnectedAppToken.connected_app_id)
                .where(
                    ConnectedAppToken.token_hash == access_hash,
                    ConnectedAppToken.kind == ConnectedAppTokenKind.ACCESS,
                )
            ).one_or_none()
            return (row[0], row[1]) if row else None

    def touch_last_used(self, connected_app_id: UUID, now: datetime) -> None:
        with Session(self.delegate.engine) as session:
            connected_app = session.get(ConnectedApp, connected_app_id)
            if connected_app is not None:
                connected_app.last_used_at = now
                session.add(connected_app)
                session.commit()

    def revoke_token(self, token_hash: str, client_id: str, now: datetime) -> None:
        """Revoke an access token, or the whole Connected App for its refresh token (RFC 7009)."""
        with Session(self.delegate.engine) as session:
            row = session.exec(
                select(ConnectedAppToken, ConnectedApp, OAuthClient)
                .join(ConnectedApp, col(ConnectedApp.id) == ConnectedAppToken.connected_app_id)
                .join(OAuthClient, col(OAuthClient.id) == ConnectedApp.oauth_client_id)
                .where(ConnectedAppToken.token_hash == token_hash)
            ).one_or_none()
            if row is None or row[2].client_id != client_id:
                return
            token, connected_app, _ = row
            if token.kind == ConnectedAppTokenKind.REFRESH:
                connected_app.revoked_at = connected_app.revoked_at or now
                session.add(connected_app)
            else:
                token.revoked_at = token.revoked_at or now
                session.add(token)
            session.commit()
