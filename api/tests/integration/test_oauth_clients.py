from datetime import UTC, datetime, timedelta
from secrets import token_hex
from uuid import uuid4

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from hamcrest import assert_that, contains_inanyorder, equal_to, greater_than_or_equal_to, has_entries
from sqlalchemy import create_engine
from sqlmodel import Session, SQLModel, select

from api.core.config import get_config
from api.domains.api_keys.models import ApiKeyAccessMode
from api.domains.connected_apps.models import (
    ConnectedApp,
    ConnectedAppToken,
    ConnectedAppTokenKind,
    OAuthAuthorization,
    OAuthClient,
    OAuthClientSource,
)
from api.domains.connected_apps.purge import purge_once
from api.domains.connected_apps.rate_limit import REGISTER_BURST
from api.domains.connected_apps.repository import OAuthClientRepository
from api.tests.core.givenpy import given
from api.tests.core.modules import create_test_client, prepare_api_server, prepare_injector
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.organization import there_is_an_organization_with_user_and_access_token

REGISTER = "/api/v1/oauth/register"
TABLES = ("oauth_client", "oauth_authorization", "connected_app", "connected_app_token", "oauthclientsource")


def _setup(*steps):
    return given(
        [
            prepare_injector(),
            prepare_api_server(),
            create_test_client(),
            database_repo_is_ready(),
            database_is_clean(),
            there_is_an_organization_with_user_and_access_token(),
            *steps,
        ]
    )


def test_registrations_beyond_the_burst_are_turned_away_for_a_while():
    with _setup() as context:
        body = {"client_name": "Claude", "redirect_uris": ["https://claude.ai/api/mcp/auth_callback"]}
        accepted = [context.client.post(REGISTER, json=body).status_code for _ in range(int(REGISTER_BURST))]
        refused = context.client.post(REGISTER, json=body)

        assert_that(set(accepted), equal_to({201}))
        assert_that(refused.status_code, equal_to(429))
        assert_that(refused.json()["error"], equal_to("slow_down"))
        assert_that(int(refused.headers["retry-after"]), greater_than_or_equal_to(1))


def test_a_public_client_registers_without_signing_in():
    with _setup() as context:
        response = context.client.post(
            REGISTER,
            json={"client_name": "Claude", "redirect_uris": ["https://claude.ai/api/mcp/auth_callback"]},
        )
        stored = context.injector.get(OAuthClientRepository).get_by_client_id(response.json()["client_id"])

        assert_that(response.status_code, equal_to(201))
        assert_that(response.headers["cache-control"], equal_to("no-store"))
        assert_that(
            response.json(),
            has_entries(client_name="Claude", token_endpoint_auth_method="none", response_types=["code"]),
        )
        assert_that(
            (stored.source, stored.redirect_uris),
            equal_to((OAuthClientSource.REGISTERED, ["https://claude.ai/api/mcp/auth_callback"])),
        )


def test_grant_types_agent_barn_does_not_support_are_left_out_of_a_registration():
    with _setup() as context:
        response = context.client.post(
            REGISTER,
            json={
                "redirect_uris": ["https://app.example/cb"],
                "grant_types": ["authorization_code", "urn:ietf:params:oauth:grant-type:jwt-bearer", "refresh_token"],
            },
        )

        assert_that(response.status_code, equal_to(201))
        assert_that(response.json()["grant_types"], equal_to(["authorization_code", "refresh_token"]))


def test_an_app_that_prefers_another_auth_method_but_supports_none_registers_as_public():
    with _setup() as context:
        response = context.client.post(
            REGISTER,
            json={
                "redirect_uris": ["https://app.example/cb"],
                "token_endpoint_auth_method": "private_key_jwt",
                "token_endpoint_auth_methods_supported": ["none", "private_key_jwt"],
            },
        )

        assert_that(response.status_code, equal_to(201))
        assert_that(response.json()["token_endpoint_auth_method"], equal_to("none"))


def test_unusable_metadata_is_refused_with_an_oauth_error():
    with _setup() as context:
        bad_redirect = context.client.post(REGISTER, json={"redirect_uris": ["http://example.com/cb"]})
        confidential = context.client.post(
            REGISTER,
            json={"redirect_uris": ["https://app.example/cb"], "token_endpoint_auth_method": "client_secret_basic"},
        )
        not_json = context.client.post(REGISTER, content=b"not json", headers={"Content-Type": "application/json"})
        too_large = context.client.post(REGISTER, json={"redirect_uris": ["https://app.example/cb"], "x": "y" * 20_000})

        assert_that((bad_redirect.status_code, bad_redirect.json()["error"]), equal_to((400, "invalid_redirect_uri")))
        assert_that(
            (confidential.status_code, confidential.json()["error"]), equal_to((400, "invalid_client_metadata"))
        )
        assert_that((not_json.status_code, not_json.json()["error"]), equal_to((400, "invalid_client_metadata")))
        assert_that(too_large.status_code, equal_to(413))


def test_purge_removes_expired_requests_and_tokens_and_unconnected_old_clients():
    with _setup() as context:
        now = datetime.now(UTC)
        long_ago = now - timedelta(days=8)

        def client(name: str, created_at: datetime) -> OAuthClient:
            return OAuthClient(
                client_id=str(uuid4()),
                source=OAuthClientSource.REGISTERED,
                client_name=name,
                redirect_uris=["https://app.example/cb"],
                created_at=created_at,
            )

        stale, connected, fresh, requested = (
            client("stale", long_ago),
            client("connected", long_ago),
            client("fresh", now),
            client("requested", long_ago),
        )
        app = ConnectedApp(
            user_id=context.user.id,
            organization_id=context.organization.id,
            oauth_client_id=connected.id,
            access_mode=ApiKeyAccessMode.FULL,
            security_stamp=token_hex(8),
        )

        def authorization(expires_at: datetime) -> OAuthAuthorization:
            return OAuthAuthorization(
                oauth_client_id=requested.id,
                organization_id=context.organization.id,
                redirect_uri="https://app.example/cb",
                code_challenge="challenge",
                resource="https://agentbarn.example/mcp",
                requested_access_mode=ApiKeyAccessMode.FULL,
                expires_at=expires_at,
            )

        def token(expires_at: datetime) -> ConnectedAppToken:
            return ConnectedAppToken(
                connected_app_id=app.id,
                kind=ConnectedAppTokenKind.ACCESS,
                token_hash=token_hex(32),
                expires_at=expires_at,
            )

        live_token = token(now + timedelta(hours=1))
        live_authorization = authorization(now + timedelta(minutes=5))
        with Session(context.postgres_delegate.engine, expire_on_commit=False) as session:
            session.add_all([stale, connected, fresh, requested])
            session.flush()
            session.add(app)
            session.flush()
            session.add_all(
                [
                    live_token,
                    token(now - timedelta(seconds=1)),
                    live_authorization,
                    authorization(now - timedelta(seconds=1)),
                ]
            )
            session.commit()

        purge_once(context.injector.get(OAuthClientRepository), now)

        with Session(context.postgres_delegate.engine) as session:
            clients = session.exec(select(OAuthClient.client_name)).all()
            tokens = session.exec(select(ConnectedAppToken.id)).all()
            authorizations = session.exec(select(OAuthAuthorization.id)).all()
        assert_that(clients, contains_inanyorder("connected", "fresh", "requested"))
        assert_that(tokens, equal_to([live_token.id]))
        assert_that(authorizations, equal_to([live_authorization.id]))


def test_the_migrated_schema_matches_the_connected_app_models():
    engine = create_engine(str(get_config().db_connection_url))
    with engine.connect() as connection:
        differences = compare_metadata(MigrationContext.configure(connection), SQLModel.metadata)

    assert_that([diff for diff in differences if any(table in repr(diff) for table in TABLES)], equal_to([]))
