"""Integration tests for the Agent Storage Size catalog (AF-488).

Platform Administrators keep a catalog of the volume sizes an Agent can get, apart from Agent
Sizes, since what an Agent stores does not follow its CPU and memory. The migration seeds
"Standard" at 1Gi, the volume every Agent has had, as the default.
"""

from unittest.mock import patch
from uuid import UUID, uuid4, uuid7

import pytest
from fastapi import status
from hamcrest import assert_that, contains_exactly, contains_inanyorder, equal_to, has_entries, has_length

from api.domains.agent_storage_sizes.models import STANDARD_STORAGE_SIZE_ID
from api.domains.agent_storage_sizes.repository import AgentStorageSizeRepository
from api.domains.events.catalog import (
    PLATFORM_AGENT_STORAGE_SIZE_CHANGED,
    PLATFORM_AGENT_STORAGE_SIZE_CREATED,
    PLATFORM_AGENT_STORAGE_SIZE_DELETED,
)
from api.domains.events.models import EventScope, OutboxMessage
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.tests.core.givenpy import given, then, when
from api.tests.core.modules import create_test_client, prepare_api_server, prepare_injector, set_env_variable
from api.tests.steps.agent import TEST_ENCRYPTION_KEY, MockK8sModule, MockLiteLLMModule
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.organization import there_is_an_organization_with_user_and_access_token
from api.tests.steps.user import there_is_a_user, there_is_an_access_token_for_user

_URL = "/api/v1/platform/agent-storage-sizes"
_GIB = 1024**3

_BASE_GIVEN = [
    set_env_variable(
        {
            "AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY,
            "LITELLM_BASE_URL": "http://litellm:4000",
            "LITELLM_SECRET_NAME": "litellm",
            "AGENT_DEFAULT_MODEL": "litellm/openrouter/gpt-5-mini",
            "SKIP_SLACK_TOKEN_VALIDATION": "true",
        }
    ),
    prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
    prepare_api_server(),
    create_test_client(),
    database_repo_is_ready(),
    database_is_clean(),
]

_LARGE = {"name": "Large", "storage_bytes": 20 * _GIB}


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _platform_admin(email: str):
    """A Platform Administrator with no Membership, whose token lands last in context."""
    admin_id = uuid7()

    def step(context):
        original_organization = getattr(context, "organization", None)
        context.organization = None
        there_is_a_user(id=admin_id, email=email, is_platform_admin=True)(context)
        context.organization = original_organization
        there_is_an_access_token_for_user(user_id=admin_id)(context)

    return [step]


def _create(context, body: dict | None = None):
    return context.client.post(_URL, json=body or _LARGE, headers=_auth(context.access_token))


def _patch(context, size_id, body: dict):
    return context.client.patch(f"{_URL}/{size_id}", json=body, headers=_auth(context.access_token))


def _events(context, name: str) -> list[OutboxMessage]:
    messages = context.injector.get(PostgresRepositoryDelegate).find_all(OutboxMessage)
    return [message for message in messages if message.event_name == name]


def _sizes(context) -> list[dict]:
    return context.client.get(_URL, headers=_auth(context.access_token)).json()


# --- authorization -------------------------------------------------------


def test_the_catalog_requires_authentication():
    with given(_BASE_GIVEN) as context:
        assert_that(context.client.get(_URL).status_code, equal_to(status.HTTP_401_UNAUTHORIZED))


def test_an_organization_owner_can_neither_read_nor_change_the_catalog():
    with given(
        [*_BASE_GIVEN, there_is_an_organization_with_user_and_access_token(email="storage-owner@example.com")]
    ) as (context):
        headers = _auth(context.access_token)

        assert_that(context.client.get(_URL, headers=headers).status_code, equal_to(status.HTTP_403_FORBIDDEN))
        assert_that(
            context.client.post(_URL, json=_LARGE, headers=headers).status_code, equal_to(status.HTTP_403_FORBIDDEN)
        )
        assert_that(
            context.client.patch(f"{_URL}/{STANDARD_STORAGE_SIZE_ID}", json={"name": "x"}, headers=headers).status_code,
            equal_to(status.HTTP_403_FORBIDDEN),
        )
        assert_that(
            context.client.delete(f"{_URL}/{STANDARD_STORAGE_SIZE_ID}", headers=headers).status_code,
            equal_to(status.HTTP_403_FORBIDDEN),
        )


# --- the catalog ---------------------------------------------------------


def test_the_catalog_starts_with_standard_at_one_gibibyte_as_the_default():
    with given([*_BASE_GIVEN, *_platform_admin("storage-admin-list@example.com")]) as context:
        [standard] = _sizes(context)

        assert_that(
            standard,
            has_entries(
                id=str(STANDARD_STORAGE_SIZE_ID),
                name="Standard",
                storage_bytes=1 * _GIB,
                enabled=True,
                is_default=True,
            ),
        )


def test_a_created_size_is_listed_and_audited_with_its_values():
    with given([*_BASE_GIVEN, *_platform_admin("storage-admin-create@example.com")]) as context:
        with when("the admin adds a size"):
            response = _create(context, {**_LARGE, "name": "  Large  "})

        with then("it is saved, trimmed, not the default, and recorded once"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED))
            assert_that(response.json(), has_entries(name="Large", enabled=True, is_default=False))
            assert_that([size["name"] for size in _sizes(context)], contains_inanyorder("Standard", "Large"))
            [event] = _events(context, PLATFORM_AGENT_STORAGE_SIZE_CREATED)
            assert_that(event.event_scope, equal_to(EventScope.PLATFORM))
            assert_that(
                event.payload,
                has_entries(subject_display="Large", storage_bytes=20 * _GIB, is_default=False),
            )


def test_a_name_is_unique_whatever_its_case():
    with given([*_BASE_GIVEN, *_platform_admin("storage-admin-unique@example.com")]) as context:
        response = _create(context, {**_LARGE, "name": "STANDARD"})

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
        assert_that(_events(context, PLATFORM_AGENT_STORAGE_SIZE_CREATED), has_length(0))


def test_two_names_that_differ_only_in_case_cannot_both_be_saved():
    with given([*_BASE_GIVEN, *_platform_admin("storage-admin-unique-race@example.com")]) as context:
        _create(context)

        with when("a second create in the same moment gets past the name check"):
            with patch.object(AgentStorageSizeRepository, "name_taken", return_value=False):
                response = _create(context, {**_LARGE, "name": "large"})

        with then("the database refuses it"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
            assert_that([size["name"] for size in _sizes(context)], contains_inanyorder("Standard", "Large"))


@pytest.mark.parametrize(
    "override",
    [
        {"storage_bytes": 0},
        {"storage_bytes": -_GIB},
        # A volume is requested in whole gibibytes, so the size is exactly what it gets.
        {"storage_bytes": _GIB + 1},
        {"storage_bytes": 1024 * _GIB + _GIB},
        {"name": "   "},
        {"is_default": True},
    ],
)
def test_a_size_that_cannot_be_requested_is_refused(override):
    with given([*_BASE_GIVEN, *_platform_admin("storage-admin-invalid@example.com")]) as context:
        response = _create(context, {**_LARGE, **override})

        assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT))
        assert_that(_sizes(context), has_length(1))


def test_each_changed_field_leaves_one_event_and_an_unchanged_save_none():
    with given([*_BASE_GIVEN, *_platform_admin("storage-admin-edit@example.com")]) as context:
        large = _create(context).json()

        _patch(context, large["id"], {"name": "Large", "storage_bytes": 20 * _GIB})
        assert_that(_events(context, PLATFORM_AGENT_STORAGE_SIZE_CHANGED), has_length(0))

        response = _patch(context, large["id"], {"storage_bytes": 50 * _GIB, "sort_order": 3})

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        assert_that(response.json(), has_entries(storage_bytes=50 * _GIB, sort_order=3))
        moves = [
            (e.payload["setting"], e.payload["previous"], e.payload["current"])
            for e in _events(context, PLATFORM_AGENT_STORAGE_SIZE_CHANGED)
        ]
        assert_that(moves, contains_inanyorder(("storage_bytes", 20 * _GIB, 50 * _GIB), ("sort_order", 0, 3)))


def test_a_null_or_false_default_is_refused():
    with given([*_BASE_GIVEN, *_platform_admin("storage-admin-null@example.com")]) as context:
        assert_that(
            _patch(context, STANDARD_STORAGE_SIZE_ID, {"name": None}).status_code,
            equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT),
        )
        assert_that(
            _patch(context, STANDARD_STORAGE_SIZE_ID, {"is_default": False}).status_code,
            equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT),
        )


# --- the default ---------------------------------------------------------


def test_making_a_size_the_default_moves_it_atomically_and_records_both_sides():
    with given([*_BASE_GIVEN, *_platform_admin("storage-admin-default@example.com")]) as context:
        large = _create(context).json()

        with when("the admin makes Large the default"):
            response = _patch(context, large["id"], {"is_default": True})

        with then("Large is the only default, and both changes are recorded together"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            defaults = [size["name"] for size in _sizes(context) if size["is_default"]]
            assert_that(defaults, contains_exactly("Large"))
            events = _events(context, PLATFORM_AGENT_STORAGE_SIZE_CHANGED)
            moves = [(e.payload["subject_display"], e.payload["setting"], e.payload["current"]) for e in events]
            assert_that(moves, contains_inanyorder(("Standard", "is_default", False), ("Large", "is_default", True)))
            assert_that({e.correlation_id for e in events}, has_length(1))


def test_the_default_can_be_neither_disabled_nor_deleted():
    with given([*_BASE_GIVEN, *_platform_admin("storage-admin-guard@example.com")]) as context:
        headers = _auth(context.access_token)

        assert_that(
            _patch(context, STANDARD_STORAGE_SIZE_ID, {"enabled": False}).status_code,
            equal_to(status.HTTP_409_CONFLICT),
        )
        assert_that(
            context.client.delete(f"{_URL}/{STANDARD_STORAGE_SIZE_ID}", headers=headers).status_code,
            equal_to(status.HTTP_409_CONFLICT),
        )
        assert_that(_sizes(context)[0], has_entries(enabled=True, is_default=True))


def test_a_size_made_the_default_after_the_delete_checked_it_is_kept():
    with given([*_BASE_GIVEN, *_platform_admin("storage-admin-race@example.com")]) as context:
        large = _create(context).json()
        stale = context.injector.get(AgentStorageSizeRepository).get(UUID(large["id"]))
        assert_that(_patch(context, large["id"], {"is_default": True}).status_code, equal_to(status.HTTP_200_OK))

        with when("a delete read the size just before another administrator made it the default"):
            with patch.object(AgentStorageSizeRepository, "get", return_value=stale):
                response = context.client.delete(f"{_URL}/{large['id']}", headers=_auth(context.access_token))

        with then("the delete is refused and the catalog keeps its default"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
            assert_that(
                [(size["name"], size["is_default"]) for size in _sizes(context)],
                contains_inanyorder(("Standard", False), ("Large", True)),
            )
            assert_that(_events(context, PLATFORM_AGENT_STORAGE_SIZE_DELETED), has_length(0))


def test_a_disabled_size_must_be_enabled_before_it_becomes_the_default():
    with given([*_BASE_GIVEN, *_platform_admin("storage-admin-disabled@example.com")]) as context:
        large = _create(context, {**_LARGE, "enabled": False}).json()

        assert_that(_patch(context, large["id"], {"is_default": True}).status_code, equal_to(status.HTTP_409_CONFLICT))

        response = _patch(context, large["id"], {"enabled": True, "is_default": True})
        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        assert_that(response.json(), has_entries(enabled=True, is_default=True))


def test_a_size_that_is_not_the_default_can_be_deleted_and_the_deletion_is_audited():
    with given([*_BASE_GIVEN, *_platform_admin("storage-admin-delete@example.com")]) as context:
        large = _create(context).json()
        headers = _auth(context.access_token)

        assert_that(
            context.client.delete(f"{_URL}/{large['id']}", headers=headers).status_code,
            equal_to(status.HTTP_204_NO_CONTENT),
        )
        assert_that([size["name"] for size in _sizes(context)], contains_exactly("Standard"))
        [event] = _events(context, PLATFORM_AGENT_STORAGE_SIZE_DELETED)
        assert_that(event.payload, has_entries(subject_display="Large", storage_bytes=20 * _GIB))
        assert_that(
            context.client.delete(f"{_URL}/{uuid4()}", headers=headers).status_code,
            equal_to(status.HTTP_404_NOT_FOUND),
        )
        assert_that(_patch(context, uuid4(), {"name": "x"}).status_code, equal_to(status.HTTP_404_NOT_FOUND))
