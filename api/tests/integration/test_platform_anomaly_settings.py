"""The platform-wide anomaly detection switch.

The contract under test:

- it is off until a Platform Administrator turns it on, and only they may see or change it;
- each change leaves a Platform-scoped audit Event behind, and an unchanged value leaves none.
"""

from fastapi import status
from hamcrest import assert_that, equal_to, has_entries, has_length, none, not_none
from sqlmodel import Session, select

from api.domains.events.models import EventScope, OutboxMessage
from api.tests.core.givenpy import given, then, when
from api.tests.steps.decisions import a_platform_admin_without_membership, decisions_api_setup

BASE = "/api/v1/platform/settings/anomaly-detection"
CHANGED = "platform.anomaly_detection.changed"


def _auth(context) -> dict:
    return {"Authorization": f"Bearer {context.access_token}"}


def _put(context, enabled: bool):
    return context.client.put(BASE, json={"enabled": enabled}, headers=_auth(context))


def _events(context) -> list[OutboxMessage]:
    with Session(context.postgres_delegate.engine) as session:
        return list(session.exec(select(OutboxMessage).where(OutboxMessage.event_name == CHANGED)))


def test_detection_is_off_for_the_platform_until_turned_on():
    with given(decisions_api_setup(a_platform_admin_without_membership())) as context:
        with when():
            response = context.client.get(BASE, headers=_auth(context))

        with then():
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(response.json(), has_entries(enabled=False, updated_at=none()))


def test_a_platform_administrator_turns_detection_on_and_off():
    with given(decisions_api_setup(a_platform_admin_without_membership())) as context:
        with when():
            turned_on = _put(context, True)
            read = context.client.get(BASE, headers=_auth(context))
            turned_off = _put(context, False)

        with then():
            assert_that(turned_on.status_code, equal_to(status.HTTP_200_OK))
            assert_that(turned_on.json(), has_entries(enabled=True, updated_at=not_none()))
            assert_that(read.json(), has_entries(enabled=True))
            assert_that(turned_off.json(), has_entries(enabled=False))
            events = _events(context)
            assert_that(events, has_length(2))
            assert_that(events[0].organization_id, none())
            assert_that(events[0].event_scope, equal_to(EventScope.PLATFORM))
            assert_that(
                sorted((event.payload["previous_enabled"], event.payload["enabled"]) for event in events),
                equal_to([(False, True), (True, False)]),
            )
            assert_that(events[0].payload, has_entries(subject_display="Unusual activity"))


def test_saving_the_current_value_records_nothing():
    with given(decisions_api_setup(a_platform_admin_without_membership())) as context:
        with when():
            response = _put(context, False)

        with then():
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(_events(context), has_length(0))


def test_an_organization_owner_can_neither_see_nor_change_it():
    with given(decisions_api_setup()) as context:
        with when():
            read = context.client.get(BASE, headers=_auth(context))
            changed = _put(context, True)

        with then():
            assert_that(read.status_code, equal_to(status.HTTP_403_FORBIDDEN))
            assert_that(changed.status_code, equal_to(status.HTTP_403_FORBIDDEN))
            assert_that(_events(context), has_length(0))
