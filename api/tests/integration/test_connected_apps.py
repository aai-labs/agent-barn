import threading
from uuid import uuid4

from hamcrest import assert_that, contains_exactly, equal_to, has_entries, has_length
from sqlalchemy import text
from sqlmodel import Session, select

from api.domains.connected_apps.models import ConnectedApp
from api.domains.connected_apps.repository import OAuthClientRepository, grant_lock_key
from api.domains.connected_apps.tokens import ConnectedAppTokenService
from api.domains.events.catalog import CONNECTED_APP_REVOKED
from api.domains.events.models import OutboxMessage
from api.domains.users.models import User
from api.domains.users.repository import UserRepository
from api.tests.core.givenpy import given
from api.tests.core.modules import create_test_client, prepare_api_server, prepare_injector
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.mcp import mcp_request
from api.tests.steps.oauth import (
    APP_REDIRECT,
    CODE_VERIFIER,
    an_app_has_a_code,
    refresh_tokens,
    there_is_a_connected_app,
)
from api.tests.steps.organization import there_is_an_organization_with_user_and_access_token
from api.tests.steps.user import there_is_an_access_token_for_user

CONNECTED_APPS = "/api/v1/auth/me/connected-apps"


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


def _session(context) -> dict[str, str]:
    return {"Authorization": f"Bearer {context.access_token}"}


def test_a_person_sees_their_connected_apps_and_revokes_one():
    with _setup(there_is_a_connected_app("READ_ONLY")) as context:
        listed = context.client.get(CONNECTED_APPS, headers=_session(context)).json()
        revoked = context.client.delete(f"{CONNECTED_APPS}/{listed[0]['id']}", headers=_session(context))
        again = context.client.delete(f"{CONNECTED_APPS}/{listed[0]['id']}", headers=_session(context))
        after = context.client.get(CONNECTED_APPS, headers=_session(context)).json()
        access = mcp_request(context, "tools/list", token=context.oauth_tokens["access_token"])
        refresh = refresh_tokens(context, context.oauth_tokens["refresh_token"])
        with Session(context.postgres_delegate.engine) as session:
            events = session.exec(select(OutboxMessage).where(OutboxMessage.event_name == CONNECTED_APP_REVOKED)).all()

        assert_that(
            listed,
            contains_exactly(
                has_entries(
                    client_name="Notes App",
                    organization_id=str(context.organization.id),
                    organization_name="Test Organization",
                    access_mode="READ_ONLY",
                )
            ),
        )
        assert_that((revoked.status_code, again.status_code), equal_to((204, 204)))
        assert_that(after, equal_to([]))
        assert_that(access.status_code, equal_to(401))
        assert_that(refresh.json()["error"], equal_to("invalid_grant"))
        assert_that(
            [(event.organization_id, event.payload["client_name"]) for event in events],
            equal_to([(context.organization.id, "Notes App")]),
        )


def test_reconnecting_the_same_app_replaces_its_older_grant_only():
    with _setup(there_is_a_connected_app(client_name="Other App")) as context:
        other_app = context.oauth_tokens
        there_is_a_connected_app()(context)
        older = context.oauth_tokens
        there_is_a_connected_app(client_name=None)(context)
        newer = context.oauth_tokens
        listed = context.client.get(CONNECTED_APPS, headers=_session(context)).json()

        statuses = [
            mcp_request(context, "tools/list", token=tokens["access_token"]).status_code
            for tokens in (older, newer, other_app)
        ]

        assert_that(statuses, equal_to([401, 200, 200]))
        assert_that(refresh_tokens(context, older["refresh_token"]).json()["error"], equal_to("invalid_grant"))
        assert_that(sorted(app["client_name"] for app in listed), equal_to(["Notes App", "Other App"]))


def test_two_codes_for_the_same_app_redeemed_at_once_leave_one_live_grant():
    with _setup(an_app_has_a_code()) as context:
        first_code = context.oauth_code
        an_app_has_a_code(client_name=None)(context)
        codes = [first_code, context.oauth_code]
        client = context.injector.get(OAuthClientRepository).get_by_client_id(context.oauth_client_id)
        assert client is not None
        key = {"key": grant_lock_key(context.user.id, context.organization.id, client.id)}
        tokens = context.injector.get(ConnectedAppTokenService)

        def exchange(code: str) -> None:
            tokens.exchange_code(
                code=code,
                redirect_uri=APP_REDIRECT,
                client_id=context.oauth_client_id,
                code_verifier=CODE_VERIFIER,
                resource=context.oauth_resource,
            )

        exchanges = [threading.Thread(target=exchange, args=(code,)) for code in codes]
        with context.postgres_delegate.engine.connect() as holder:
            holder.execute(text("SELECT pg_advisory_lock(hashtextextended(:key, 0))"), key)
            for thread in exchanges:
                thread.start()
            for thread in exchanges:
                thread.join(0.5)
            waited = [thread.is_alive() for thread in exchanges]
            holder.execute(text("SELECT pg_advisory_unlock(hashtextextended(:key, 0))"), key)
        for thread in exchanges:
            thread.join(10)
        with Session(context.postgres_delegate.engine) as session:
            grants = session.exec(select(ConnectedApp).where(ConnectedApp.user_id == context.user.id)).all()

        assert_that(waited, equal_to([True, True]))
        assert_that(len(grants), equal_to(2))
        assert_that([grant for grant in grants if grant.revoked_at is None], has_length(1))


def test_grants_a_password_change_invalidated_are_not_listed():
    with _setup(there_is_a_connected_app()) as context:
        users = context.injector.get(UserRepository)
        user = users.get(context.user.id)
        assert user is not None
        user.security_stamp = "changed-by-a-password-reset"
        users.save(user)
        there_is_an_access_token_for_user(user_id=user.id)(context)

        assert_that(context.client.get(CONNECTED_APPS, headers=_session(context)).json(), equal_to([]))


def test_nobody_else_can_revoke_a_connected_app():
    with _setup(there_is_a_connected_app()) as context:
        connected_app_id = context.client.get(CONNECTED_APPS, headers=_session(context)).json()[0]["id"]
        outsider = User(email="outsider@example.com", hashed_password="unused", full_name="Outsider")
        context.injector.get(UserRepository).save(outsider)
        there_is_an_access_token_for_user(user_id=outsider.id)(context)

        response = context.client.delete(f"{CONNECTED_APPS}/{connected_app_id}", headers=_session(context))
        unknown = context.client.delete(f"{CONNECTED_APPS}/{uuid4()}", headers=_session(context))

        assert_that((response.status_code, unknown.status_code), equal_to((404, 404)))
        assert_that(
            mcp_request(context, "tools/list", token=context.oauth_tokens["access_token"]).status_code, equal_to(200)
        )


def test_members_get_their_organizations_mcp_url():
    with _setup() as context:
        own = context.client.get(
            f"/api/v1/organizations/{context.organization.id}/mcp-endpoint", headers=_session(context)
        )
        other = context.client.get(f"/api/v1/organizations/{uuid4()}/mcp-endpoint", headers=_session(context))

        assert_that(
            own.json(), equal_to({"url": f"http://localhost:3000/api/v1/organizations/{context.organization.id}/mcp"})
        )
        assert_that(other.status_code, equal_to(403))
