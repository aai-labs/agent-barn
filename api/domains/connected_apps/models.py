from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel as DTO
from sqlalchemy import Column, DateTime, Index
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field

from api.domains.api_keys.models import ApiKeyAccessMode
from api.infrastructure.postgres.models import BaseModel

MAX_REDIRECT_URIS = 10
MAX_URI_LENGTH = 2000
MAX_CLIENT_NAME_LENGTH = 200


class OAuthClientSource(StrEnum):
    REGISTERED = "REGISTERED"
    METADATA_DOCUMENT = "METADATA_DOCUMENT"


class ConnectedAppTokenKind(StrEnum):
    ACCESS = "ACCESS"
    REFRESH = "REFRESH"


class OAuthClient(BaseModel, table=True):
    """An app that may ask a person to connect it: registered with us, or described by its metadata URL."""

    __tablename__ = "oauth_client"
    __table_args__ = (Index("uq_oauth_client_client_id", "client_id", unique=True),)

    client_id: str = Field(max_length=MAX_URI_LENGTH, nullable=False)
    source: OAuthClientSource = Field(nullable=False)
    client_name: str | None = Field(default=None, max_length=MAX_CLIENT_NAME_LENGTH)
    redirect_uris: list[str] = Field(default_factory=list, sa_column=Column(JSONB, nullable=False))
    metadata_fetched_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True)))


class OAuthAuthorization(BaseModel, table=True):
    """One authorization request, from the app's redirect to the code it exchanges for tokens."""

    __tablename__ = "oauth_authorization"
    __table_args__ = (
        Index("uq_oauth_authorization_code_hash", "code_hash", unique=True),
        Index("ix_oauth_authorization_expires_at", "expires_at"),
    )

    oauth_client_id: UUID = Field(foreign_key="oauth_client.id", nullable=False, ondelete="CASCADE")
    organization_id: UUID = Field(foreign_key="organization.id", nullable=False, ondelete="CASCADE")
    redirect_uri: str = Field(max_length=MAX_URI_LENGTH, nullable=False)
    code_challenge: str = Field(max_length=128, nullable=False)
    state: str | None = Field(default=None, max_length=1024)
    resource: str = Field(max_length=MAX_URI_LENGTH, nullable=False)
    requested_access_mode: ApiKeyAccessMode = Field(nullable=False)
    user_id: UUID | None = Field(default=None, foreign_key="user.id", ondelete="CASCADE")
    granted_access_mode: ApiKeyAccessMode | None = Field(default=None)
    code_hash: str | None = Field(default=None, max_length=64)
    expires_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    used_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True)))


class ConnectedApp(BaseModel, table=True):
    """A person's grant letting one app act for them in one Organization."""

    __tablename__ = "connected_app"
    __table_args__ = (Index("ix_connected_app_user_organization", "user_id", "organization_id"),)

    user_id: UUID = Field(foreign_key="user.id", nullable=False, ondelete="CASCADE")
    organization_id: UUID = Field(foreign_key="organization.id", nullable=False, ondelete="CASCADE")
    oauth_client_id: UUID = Field(foreign_key="oauth_client.id", nullable=False, ondelete="CASCADE")
    access_mode: ApiKeyAccessMode = Field(nullable=False)
    security_stamp: str = Field(nullable=False)
    revoked_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    last_used_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True)))


class ConnectedAppToken(BaseModel, table=True):
    __tablename__ = "connected_app_token"
    __table_args__ = (
        Index("uq_connected_app_token_hash", "token_hash", unique=True),
        Index("ix_connected_app_token_expires_at", "expires_at"),
    )

    connected_app_id: UUID = Field(foreign_key="connected_app.id", nullable=False, ondelete="CASCADE")
    kind: ConnectedAppTokenKind = Field(nullable=False)
    token_hash: str = Field(max_length=64, nullable=False)
    expires_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    used_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    revoked_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True)))


class ClientRegistrationResponse(DTO):
    client_id: str
    client_id_issued_at: int
    client_name: str | None
    redirect_uris: list[str]
    grant_types: list[str]
    response_types: list[str]
    token_endpoint_auth_method: str


class TokenResponse(DTO):
    access_token: str
    token_type: str
    expires_in: int
    refresh_token: str
    scope: str


class AuthorizationRequestRead(DTO):
    id: UUID
    client_id: str
    client_name: str | None
    client_id_is_url: bool
    redirect_origin: str
    loopback_only: bool
    requested_access_mode: ApiKeyAccessMode
    organization_id: UUID
    organization_name: str
    expires_at: datetime


class AuthorizationApproval(DTO):
    access_mode: ApiKeyAccessMode


class AuthorizationDecisionRead(DTO):
    redirect_url: str


class ConnectedAppRead(DTO):
    id: UUID
    client_id: str
    client_name: str | None
    organization_id: UUID
    organization_name: str
    access_mode: ApiKeyAccessMode
    created_at: datetime
    last_used_at: datetime | None
