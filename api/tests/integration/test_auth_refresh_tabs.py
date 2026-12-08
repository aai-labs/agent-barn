from fastapi import status
from hamcrest import assert_that, equal_to
from starlette.testclient import TestClient

from api.domains.auth.routes import REFRESH_TOKEN_COOKIE_KEY
from api.tests.core.givenpy import given, then, when
from api.tests.core.modules import create_test_client, prepare_api_server, prepare_injector
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.user import there_is_a_user


def _login(client: TestClient) -> None:
    response = client.post(
        "/api/v1/auth/login",
        data={"grant_type": "password", "username": "tabs@example.com", "password": "password"},
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert_that(response.status_code, equal_to(status.HTTP_200_OK))


def test_the_cookie_refreshes_a_session_another_tab_has_rotated():
    """Every refresh revokes the token it was given. The cookie, shared by every tab, always
    holds the newest one, so it keeps working; a token one tab kept from an earlier refresh
    does not. The dashboard therefore refreshes with the cookie alone."""
    with given(
        [
            prepare_injector(),
            prepare_api_server(),
            create_test_client(),
            database_repo_is_ready(),
            database_is_clean(),
            there_is_a_user(email="tabs@example.com", password="password"),
        ]
    ) as context:
        client: TestClient = context.client
        _login(client)

        with when("tab A loads (cookie refresh) and keeps the token it got"):
            tab_a = client.post("/api/v1/auth/refresh")
            assert_that(tab_a.status_code, equal_to(status.HTTP_200_OK))
            tab_a_token = tab_a.json()["refresh_token"]

        with when("tab B opens later and refreshes with the cookie"):
            tab_b = client.post("/api/v1/auth/refresh")
            assert_that(tab_b.status_code, equal_to(status.HTTP_200_OK))
            assert_that(client.cookies.get(REFRESH_TOKEN_COOKIE_KEY), equal_to(tab_b.json()["refresh_token"]))

        with when("tab A refreshes with the token it kept"):
            kept = client.post("/api/v1/auth/refresh", json={"refresh_token": tab_a_token})

            with then("it is refused, because tab B used it up"):
                assert_that(kept.status_code, equal_to(status.HTTP_401_UNAUTHORIZED))

        with when("tab A refreshes with the cookie"):
            cookie = client.post("/api/v1/auth/refresh")

            with then("it stays signed in"):
                assert_that(cookie.status_code, equal_to(status.HTTP_200_OK))
