import base64
import hashlib
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

from hamcrest import assert_that, contains_string, equal_to, greater_than_or_equal_to, has_entries, none
from sqlmodel import Session, select

from api.core.config import Config
from api.domains.api_keys.models import ApiKeyAccessMode
from api.domains.api_keys.service import hash_token
from api.domains.connected_apps.models import OAuthAuthorization
from api.domains.connected_apps.rate_limit import AUTHORIZE_BURST, OAuthRateLimiter
from api.domains.events.catalog import CONNECTED_APP_AUTHORIZED
from api.domains.events.models import OutboxMessage
from api.domains.users.models import User
from api.domains.users.organization_users.models import OrganizationRole
from api.domains.users.repository import UserRepository
from api.tests.core.givenpy import given
from api.tests.core.modules import create_test_client, prepare_api_server, prepare_injector
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.mcp import there_is_a_personal_api_key
from api.tests.steps.organization import there_is_an_organization_with_user_and_access_token
from api.tests.steps.user import there_is_a_user, there_is_an_access_token_for_user

AUTHORIZE = "/api/v1/oauth/authorize"
REQUESTS = "/api/v1/oauth/authorization-requests"
APP_REDIRECT = "https://app.example/cb?keep=1"
LOOPBACK_REDIRECT = "http://127.0.0.1/callback"
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(b"verifier" * 8).digest()).rstrip(b"=").decode()


def _setup(*steps):
    return given(
        [
            prepare_injector(),
            prepare_api_server(),
            create_test_client(),
            database_repo_is_ready(),
            database_is_clean(),
            there_is_an_organization_with_user_and_access_token(),
            _there_is_a_registered_app(),
            *steps,
        ]
    )


def _there_is_a_registered_app():
    def step(context):
        response = context.client.post(
            "/api/v1/oauth/register",
            json={"client_name": "Notes App", "redirect_uris": [APP_REDIRECT, LOOPBACK_REDIRECT]},
        )
        context.client_id = response.json()["client_id"]
        context.resource = context.injector.get(Config).organization_mcp_url(context.organization.id)

    return step


def _authorize(context, **overrides: str | None):
    params = {
        "response_type": "code",
        "client_id": context.client_id,
        "redirect_uri": APP_REDIRECT,
        "code_challenge": CHALLENGE,
        "code_challenge_method": "S256",
        "state": "xyz",
        "resource": context.resource,
    }
    params.update(overrides)
    return context.client.get(
        AUTHORIZE, params={key: value for key, value in params.items() if value is not None}, follow_redirects=False
    )


def _request_id(response) -> UUID:
    return UUID(parse_qs(urlsplit(response.headers["location"]).query)["request"][0])


def _session(context, token: str | None = None) -> dict[str, str]:
    return {"Authorization": f"Bearer {token or context.access_token}"}


def _returned(url: str) -> dict[str, list[str]]:
    return parse_qs(urlsplit(url).query)


def test_a_person_approves_an_app_with_less_access_than_it_asked_for():
    with _setup() as context:
        started = _authorize(context)
        request_id = _request_id(started)
        shown = context.client.get(f"{REQUESTS}/{request_id}", headers=_session(context))
        approved = context.client.post(
            f"{REQUESTS}/{request_id}/approve", json={"access_mode": "READ_ONLY"}, headers=_session(context)
        )
        again = context.client.post(
            f"{REQUESTS}/{request_id}/approve", json={"access_mode": "READ_ONLY"}, headers=_session(context)
        )
        returned = _returned(approved.json()["redirect_url"])
        with Session(context.postgres_delegate.engine) as session:
            stored = session.get_one(OAuthAuthorization, request_id)
            event = session.exec(
                select(OutboxMessage).where(OutboxMessage.event_name == CONNECTED_APP_AUTHORIZED)
            ).one()

        assert_that(started.status_code, equal_to(302))
        assert_that(started.headers["location"], equal_to(f"http://localhost:3000/oauth/consent?request={request_id}"))
        assert_that(
            shown.json(),
            has_entries(
                client_name="Notes App",
                client_id_is_url=False,
                redirect_origin="https://app.example",
                loopback_only=False,
                requested_access_mode="FULL",
                organization_name="Test Organization",
            ),
        )
        assert_that(approved.json()["redirect_url"], contains_string("https://app.example/cb?keep=1&code="))
        assert_that(returned["state"], equal_to(["xyz"]))
        assert_that(returned["iss"], equal_to(["http://localhost:3000/api/v1/oauth"]))
        assert_that(stored.code_hash, equal_to(hash_token(returned["code"][0])))
        assert_that(
            (stored.user_id, stored.granted_access_mode), equal_to((context.user.id, ApiKeyAccessMode.READ_ONLY))
        )
        assert_that(
            (event.organization_id, event.payload["access_mode"], event.payload["client_name"]),
            equal_to((context.organization.id, "READ_ONLY", "Notes App")),
        )
        assert_that(again.status_code, equal_to(404))


def test_a_loopback_redirect_may_use_any_port_and_a_read_scope_caps_the_grant():
    with _setup() as context:
        started = _authorize(context, redirect_uri="http://127.0.0.1:53111/callback", scope="agents:read")
        request_id = _request_id(started)
        wider = context.client.post(
            f"{REQUESTS}/{request_id}/approve", json={"access_mode": "FULL"}, headers=_session(context)
        )
        shown = context.client.get(f"{REQUESTS}/{request_id}", headers=_session(context))

        assert_that(started.status_code, equal_to(302))
        assert_that(
            shown.json(), has_entries(requested_access_mode="READ_ONLY", redirect_origin="http://127.0.0.1:53111")
        )
        assert_that(wider.status_code, equal_to(422))


def test_a_request_that_cannot_prove_its_redirect_is_shown_to_the_person_and_never_redirected():
    with _setup() as context:
        unknown_client = _authorize(context, client_id="not-registered")
        other_redirect = _authorize(context, redirect_uri="https://evil.example/cb")
        other_port_https = _authorize(context, redirect_uri="https://app.example:8443/cb?keep=1")

        for response in (unknown_client, other_redirect, other_port_https):
            assert_that(response.status_code, equal_to(400))
            assert_that(response.headers.get("location"), none())
        assert_that(other_redirect.text, contains_string("redirect_uri is not registered"))
        assert_that(unknown_client.text, contains_string("registration with Agent Barn has expired or is unknown"))


def test_other_mistakes_are_shown_to_the_person_and_never_sent_back_to_the_app():
    with _setup() as context:
        other_organization = context.resource.replace(
            str(context.organization.id), "00000000-0000-0000-0000-000000000001"
        )
        cases = {
            "response_type must be code": _authorize(context, response_type="token"),
            "PKCE with S256 is required": _authorize(context, code_challenge_method="plain"),
            "resource must be an Organization": _authorize(context, resource=other_organization),
            "state is too long": _authorize(context, state="s" * 1025),
        }
        missing = [_authorize(context, code_challenge=None), _authorize(context, resource=None)]

        for reason, response in cases.items():
            assert_that(response.status_code, equal_to(400))
            assert_that(response.headers.get("location"), none())
            assert_that(response.text, contains_string(reason))
        for response in missing:
            assert_that((response.status_code, response.headers.get("location")), equal_to((400, None)))


def test_too_many_authorization_requests_are_turned_away_for_a_while():
    with _setup() as context:
        limiter = context.injector.get(OAuthRateLimiter)
        for _ in range(int(AUTHORIZE_BURST)):
            limiter.take_authorize()

        response = _authorize(context)

        assert_that(response.status_code, equal_to(429))
        assert_that(int(response.headers["retry-after"]), greater_than_or_equal_to(1))
        assert_that(response.headers.get("location"), none())
        assert_that(response.text, contains_string("Agent Barn is busy"))


def test_denying_returns_access_denied_and_closes_the_request():
    with _setup() as context:
        request_id = _request_id(_authorize(context))
        denied = context.client.post(f"{REQUESTS}/{request_id}/deny", headers=_session(context))
        after = context.client.get(f"{REQUESTS}/{request_id}", headers=_session(context))

        assert_that(_returned(denied.json()["redirect_url"])["error"], equal_to(["access_denied"]))
        assert_that(after.status_code, equal_to(404))


def test_only_a_signed_in_member_of_that_organization_can_answer():
    with _setup(there_is_a_personal_api_key()) as context:
        request_id = _request_id(_authorize(context))
        with_api_key = context.client.get(f"{REQUESTS}/{request_id}", headers=_session(context, context.api_key))
        outsider = User(
            email="outsider@example.com",
            hashed_password="unused",
            full_name="Outsider",
            email_verified_at=datetime.now(UTC),
        )
        context.injector.get(UserRepository).save(outsider)
        there_is_an_access_token_for_user(user_id=outsider.id)(context)
        outsider = context.client.post(
            f"{REQUESTS}/{request_id}/approve", json={"access_mode": "FULL"}, headers=_session(context)
        )

        assert_that(with_api_key.status_code, equal_to(403))
        assert_that(outsider.status_code, equal_to(403))


def test_someone_whose_email_isnt_verified_is_told_why_and_cannot_approve():
    with _setup() as context:
        owner_session = _session(context)
        request_id = _request_id(_authorize(context))
        there_is_a_user(email="unverified@example.com", role=OrganizationRole.MEMBER, email_verified=False)(context)
        there_is_an_access_token_for_user()(context)
        shown = context.client.get(f"{REQUESTS}/{request_id}", headers=_session(context))
        approved = context.client.post(
            f"{REQUESTS}/{request_id}/approve", json={"access_mode": "FULL"}, headers=_session(context)
        )
        by_the_owner = context.client.post(
            f"{REQUESTS}/{request_id}/approve", json={"access_mode": "FULL"}, headers=owner_session
        )

        assert_that(shown.status_code, equal_to(403))
        assert_that(shown.json()["detail"], contains_string("verified email address"))
        assert_that(approved.status_code, equal_to(403))
        assert_that(by_the_owner.json()["redirect_url"], contains_string("code="))


def test_an_expired_request_cannot_be_answered():
    with _setup() as context:
        request_id = _request_id(_authorize(context))
        with Session(context.postgres_delegate.engine) as session:
            stored = session.get_one(OAuthAuthorization, request_id)
            stored.expires_at = datetime.now(UTC) - timedelta(seconds=1)
            session.add(stored)
            session.commit()

        response = context.client.get(f"{REQUESTS}/{request_id}", headers=_session(context))

        assert_that(response.status_code, equal_to(404))
