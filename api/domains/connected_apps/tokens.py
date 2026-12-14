import base64
import hashlib
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from injector import inject, singleton

from api.domains.api_keys.models import ApiKeyAccessMode
from api.domains.api_keys.service import hash_token
from api.domains.auth.exceptions import CredentialsException
from api.domains.connected_apps.models import ConnectedApp, OAuthAuthorization, OAuthClient, TokenResponse
from api.domains.connected_apps.repository import ConnectedAppRepository, NewTokens
from api.domains.users.models import User
from api.domains.users.repository import UserRepository

ACCESS_TOKEN_PREFIX = "abo_"
REFRESH_TOKEN_PREFIX = "abr_"
ACCESS_TOKEN_LIFETIME = timedelta(hours=1)
REFRESH_TOKEN_LIFETIME = timedelta(days=30)
LAST_USED_RESOLUTION = timedelta(minutes=1)
ACCESS_TOKEN = re.compile(r"abo_[A-Za-z0-9_-]{43}")
REFRESH_TOKEN = re.compile(r"abr_[A-Za-z0-9_-]{43}")
CODE_VERIFIER = re.compile(r"[A-Za-z0-9._~-]{43,128}")
SCOPES = {
    ApiKeyAccessMode.READ_ONLY: "agents:read",
    ApiKeyAccessMode.FULL: "agents:read agents:write",
}


class TokenError(Exception):
    """A token request the endpoint refuses; `error` is the RFC 6749 code."""

    def __init__(self, error: str, description: str) -> None:
        super().__init__(description)
        self.error = error
        self.description = description


def s256(code_verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(code_verifier.encode("ascii")).digest()).rstrip(b"=").decode()


@inject
@singleton
@dataclass
class ConnectedAppTokenService:
    repository: ConnectedAppRepository
    users: UserRepository

    def exchange_code(
        self,
        *,
        code: str | None,
        redirect_uri: str | None,
        client_id: str | None,
        code_verifier: str | None,
        resource: str | None,
    ) -> TokenResponse:
        """Turn an approved code into a Connected App and its first tokens, once, for the app that asked for it."""
        if not code or not redirect_uri or not client_id or not code_verifier:
            raise TokenError("invalid_request", "code, redirect_uri, client_id and code_verifier are required")
        if not CODE_VERIFIER.fullmatch(code_verifier):
            raise TokenError("invalid_grant", "The code verifier is malformed")

        def accepts(authorization: OAuthAuthorization, client: OAuthClient) -> bool:
            return (
                client.client_id == client_id
                and authorization.redirect_uri == redirect_uri
                and secrets.compare_digest(authorization.code_challenge, s256(code_verifier))
                and resource in (None, authorization.resource)
            )

        tokens, access, refresh = self._new_tokens()
        connected_app = self.repository.redeem_code(hash_token(code), datetime.now(UTC), accepts, tokens)
        if connected_app is None:
            raise TokenError(
                "invalid_grant", "The code is invalid, expired, already used, or was issued to another app"
            )
        return self._response(connected_app, access, refresh)

    def refresh(self, *, refresh_token: str | None, client_id: str | None) -> TokenResponse:
        if not refresh_token or not client_id:
            raise TokenError("invalid_request", "refresh_token and client_id are required")
        if not REFRESH_TOKEN.fullmatch(refresh_token):
            raise TokenError("invalid_grant", "The refresh token is invalid")
        tokens, access, refresh = self._new_tokens()
        connected_app = self.repository.rotate_refresh_token(
            hash_token(refresh_token), client_id, datetime.now(UTC), tokens
        )
        if connected_app is None:
            raise TokenError("invalid_grant", "The refresh token is invalid, expired, revoked or already used")
        return self._response(connected_app, access, refresh)

    def revoke(self, *, token: str | None, client_id: str | None) -> None:
        if not token or not client_id:
            raise TokenError("invalid_request", "token and client_id are required")
        if ACCESS_TOKEN.fullmatch(token) or REFRESH_TOKEN.fullmatch(token):
            self.repository.revoke_token(hash_token(token), client_id, datetime.now(UTC))

    def authenticate(self, raw: str, organization_id: UUID) -> tuple[User, ConnectedApp]:
        """The person and grant behind an access token, which only works in the Organization it was granted for."""
        if ACCESS_TOKEN.fullmatch(raw) is None:
            raise CredentialsException()
        found = self.repository.find_access_token(hash_token(raw))
        now = datetime.now(UTC)
        if found is None:
            raise CredentialsException()
        token, connected_app = found
        if (
            token.revoked_at is not None
            or token.expires_at <= now
            or connected_app.revoked_at is not None
            or connected_app.organization_id != organization_id
        ):
            raise CredentialsException()
        user = self.users.get(connected_app.user_id)
        if user is None or user.email_verified_at is None or user.security_stamp != connected_app.security_stamp:
            raise CredentialsException()
        if connected_app.last_used_at is None or connected_app.last_used_at < now - LAST_USED_RESOLUTION:
            self.repository.touch_last_used(connected_app.id, now)
        return user, connected_app

    @staticmethod
    def _new_tokens() -> tuple[NewTokens, str, str]:
        access = f"{ACCESS_TOKEN_PREFIX}{secrets.token_urlsafe(32)}"
        refresh = f"{REFRESH_TOKEN_PREFIX}{secrets.token_urlsafe(32)}"
        now = datetime.now(UTC)
        return (
            NewTokens(
                access_hash=hash_token(access),
                access_expires_at=now + ACCESS_TOKEN_LIFETIME,
                refresh_hash=hash_token(refresh),
                refresh_expires_at=now + REFRESH_TOKEN_LIFETIME,
            ),
            access,
            refresh,
        )

    @staticmethod
    def _response(connected_app: ConnectedApp, access: str, refresh: str) -> TokenResponse:
        return TokenResponse(
            access_token=access,
            token_type="Bearer",
            expires_in=int(ACCESS_TOKEN_LIFETIME.total_seconds()),
            refresh_token=refresh,
            scope=SCOPES[connected_app.access_mode],
        )
