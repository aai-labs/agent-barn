"""Idle autostop for the platform, set by Platform Administrators.

The contract under test:

- until one is saved it follows AGENT_IDLE_AUTOSTOP_ENABLED / AGENT_IDLE_AUTOSTOP_DAYS, and
  only Platform Administrators may see or change it;
- each change leaves a Platform-scoped audit Event with the values before and after, and
  saving what is saved leaves none;
- a window outside 1–90 days is refused.

What it does to Organizations is under test in test_agent_idle_autostop.
"""

from fastapi import status
from hamcrest import assert_that, equal_to, has_entries, has_length, none, not_none
from sqlmodel import Session, col, select

from api.domains.events.catalog import PLATFORM_IDLE_AUTOSTOP_CHANGED
from api.domains.events.models import EventScope, OutboxMessage
from api.tests.core.givenpy import given, then, when
from api.tests.steps.decisions import a_platform_admin_without_membership, decisions_api_setup

BASE = "/api/v1/platform/settings/idle-autostop"


def _auth(context) -> dict:
    return {"Authorization": f"Bearer {context.access_token}"}


def _put(context, enabled: bool, max_idle_days: int):
    return context.client.put(BASE, json={"enabled": enabled, "max_idle_days": max_idle_days}, headers=_auth(context))


def _events(context) -> list[OutboxMessage]:
    with Session(context.postgres_delegate.engine) as session:
        return list(
            session.exec(
                select(OutboxMessage)
                .where(OutboxMessage.event_name == PLATFORM_IDLE_AUTOSTOP_CHANGED)
                .order_by(col(OutboxMessage.occurred_at))
            )
        )


def test_it_follows_the_config_until_saved():
    setup = decisions_api_setup(
        a_platform_admin_without_membership(),
        env={"AGENT_IDLE_AUTOSTOP_ENABLED": "false", "AGENT_IDLE_AUTOSTOP_DAYS": "12"},
    )
    with given(setup) as context:
        response = context.client.get(BASE, headers=_auth(context))

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        assert_that(response.json(), has_entries(enabled=False, max_idle_days=12, updated_at=none()))


def test_a_platform_administrator_changes_it_and_each_change_is_audited():
    with given(decisions_api_setup(a_platform_admin_without_membership())) as context:
        with when("they lower the window, then turn it off"):
            lowered = _put(context, True, 3)
            turned_off = _put(context, False, 3)
            read = context.client.get(BASE, headers=_auth(context))

        with then("each save is what is read back"):
            assert_that(lowered.status_code, equal_to(status.HTTP_200_OK), lowered.text)
            assert_that(lowered.json(), has_entries(enabled=True, max_idle_days=3, updated_at=not_none()))
            assert_that(turned_off.json(), has_entries(enabled=False, max_idle_days=3))
            assert_that(read.json(), has_entries(enabled=False, max_idle_days=3))

        with then("each is audited for the platform, from the config's values the first time"):
            first, second = _events(context)
            assert_that(first.organization_id, none())
            assert_that(first.event_scope, equal_to(EventScope.PLATFORM))
            assert_that(
                first.payload,
                has_entries(
                    previous_enabled=True,
                    enabled=True,
                    previous_max_idle_days=7,
                    max_idle_days=3,
                    subject_display="Idle Agents",
                ),
            )
            assert_that(second.payload, has_entries(previous_enabled=True, enabled=False, max_idle_days=3))


def test_saving_what_is_saved_records_nothing():
    with given(decisions_api_setup(a_platform_admin_without_membership())) as context:
        _put(context, True, 5)
        response = _put(context, True, 5)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        assert_that(_events(context), has_length(1))


def test_a_first_save_of_the_configured_values_is_recorded():
    """It pins them: a later deploy changing the config no longer moves the platform."""
    with given(decisions_api_setup(a_platform_admin_without_membership())) as context:
        response = _put(context, True, 7)

        assert_that(response.json(), has_entries(updated_at=not_none()))
        assert_that(_events(context), has_length(1))


def test_a_window_outside_its_bounds_is_refused():
    with given(decisions_api_setup(a_platform_admin_without_membership())) as context:
        for days in (0, 91):
            assert_that(_put(context, True, days).status_code, equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT))

        assert_that(_events(context), has_length(0))


def test_an_organization_owner_can_neither_see_nor_change_it():
    with given(decisions_api_setup()) as context:
        read = context.client.get(BASE, headers=_auth(context))
        changed = _put(context, False, 7)

        assert_that(read.status_code, equal_to(status.HTTP_403_FORBIDDEN))
        assert_that(changed.status_code, equal_to(status.HTTP_403_FORBIDDEN))
        assert_that(_events(context), has_length(0))
