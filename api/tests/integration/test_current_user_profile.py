from uuid import uuid7

from fastapi import status
from hamcrest import assert_that, equal_to
from starlette.testclient import TestClient

from api.tests.core.givenpy import given
from api.tests.core.modules import create_test_client, prepare_api_server, prepare_injector
from api.tests.steps.agent import MockK8sModule, MockLiteLLMModule
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.user import there_is_a_user, there_is_an_access_token_for_user


def _given_signed_in_user(user_id):
    return [
        prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
        prepare_api_server(),
        create_test_client(),
        database_repo_is_ready(),
        database_is_clean(),
        there_is_a_user(id=user_id, email="profile@example.com", name="Old Name"),
        there_is_an_access_token_for_user(user_id=user_id),
    ]


def test_user_changes_their_own_name():
    user_id = uuid7()
    with given(_given_signed_in_user(user_id)) as context:
        client: TestClient = context.client
        headers = {"Authorization": f"Bearer {context.access_token}"}

        response = client.post("/api/v1/auth/me", headers=headers, json={"full_name": "  Ada Lovelace  "})

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        assert_that(response.json()["full_name"], equal_to("Ada Lovelace"))
        me = client.get("/api/v1/auth/me", headers=headers).json()
        assert_that(me["full_name"], equal_to("Ada Lovelace"))


def test_name_must_not_be_blank_null_or_too_long():
    user_id = uuid7()
    with given(_given_signed_in_user(user_id)) as context:
        client: TestClient = context.client
        headers = {"Authorization": f"Bearer {context.access_token}"}

        for body in ({"full_name": "   "}, {"full_name": None}, {}, {"full_name": "x" * 201}, {"email": "a@b.c"}):
            response = client.post("/api/v1/auth/me", headers=headers, json=body)
            assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT))

        me = client.get("/api/v1/auth/me", headers=headers).json()
        assert_that(me["full_name"], equal_to("Old Name"))
