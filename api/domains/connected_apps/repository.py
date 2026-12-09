from dataclasses import dataclass
from datetime import datetime

from injector import inject, singleton
from sqlalchemy import delete, exists
from sqlmodel import Session, col

from api.domains.connected_apps.models import ConnectedApp, ConnectedAppToken, OAuthAuthorization, OAuthClient
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate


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
