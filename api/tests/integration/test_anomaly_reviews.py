"""Owners and Admins acknowledge and resolve flagged activity, with a note (AF-465).

The contract under test:

- an Owner or Admin acknowledges an item, or resolves it as expected or a problem, with
  an optional note; the Agent's history then shows who did it, when, and the note;
- an item is acknowledged at most once and resolved at most once; once resolved it can
  no longer be acknowledged or resolved; a second attempt is a conflict, not an overwrite;
- Members cannot, not even one who owns the Agent; an item of another Agent is not found;
- each acknowledgement and resolution leaves an audit Event naming the Agent.
"""

from datetime import UTC, datetime
from uuid import uuid4

from fastapi import status
from hamcrest import assert_that, equal_to, has_entries, has_length, none, not_none
from sqlmodel import Session

from api.domains.anomalies.models import AgentAnomaly, AnomalySignal
from api.domains.rbac.catalog import AGENT_OWNER_ROLE_ID, OrganizationRole
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.tests.core.givenpy import given, then, when
from api.tests.integration.test_anomaly_reads import ANOMALIES, auth, get, signed_in
from api.tests.integration.test_anomaly_settings import events_named
from api.tests.steps.agent import there_is_agent_access, there_is_an_agent, there_is_an_agent_in_another_org

ACKNOWLEDGE = ANOMALIES + "/{anomaly_id}/acknowledge"
RESOLVE = ANOMALIES + "/{anomaly_id}/resolve"
ACKNOWLEDGED = "agent.anomaly.acknowledged"
RESOLVED = "agent.anomaly.resolved"
STARTED = datetime(2026, 11, 20, 9, 0, tzinfo=UTC)


def there_is_an_anomaly():
    def step(context):
        anomaly = AgentAnomaly(
            organization_id=context.agent.organization_id,
            agent_id=context.agent.id,
            signal=AnomalySignal.TOOL_CALLS_PER_HOUR.value,
            observed_value=400,
            usual_value=20,
            started_at=STARTED,
            last_observed_at=STARTED,
        )
        with Session(context.injector.get(PostgresRepositoryDelegate).engine, expire_on_commit=False) as session:
            session.add(anomaly)
            session.commit()
        context.anomaly = anomaly

    return step


def post(context, path: str, body: dict, anomaly_id=None):
    return context.client.post(
        path.format(
            organization_id=context.organization.id,
            agent_id=context.agent.id,
            anomaly_id=anomaly_id or context.anomaly.id,
        ),
        json=body,
        headers=auth(context),
    )


def _item(context) -> dict:
    (item,) = get(context, ANOMALIES).json()["items"]
    return item


def test_an_owner_acknowledges_an_item_and_the_history_shows_who_when_and_the_note():
    with given([*signed_in(), there_is_an_agent(), there_is_an_anomaly()]) as context:
        with when("the Owner acknowledges it with a note"):
            response = post(context, ACKNOWLEDGE, {"note": "Looking into the loop"})

        with then("the item says who acknowledged it, when, and the note, now and on the next read"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            for item in (response.json(), _item(context)):
                assert_that(
                    item["acknowledgement"],
                    has_entries(by="Test User", at=not_none(), note="Looking into the loop"),
                )
                assert_that(item["resolution"], none())


def test_an_admin_resolves_an_item_as_a_problem_without_acknowledging_it_first():
    with given([*signed_in(OrganizationRole.ADMIN), there_is_an_agent(), there_is_an_anomaly()]) as context:
        response = post(context, RESOLVE, {"outcome": "PROBLEM", "note": "Rotated the key it was leaking"})

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        assert_that(
            _item(context)["resolution"],
            has_entries(by="Test User", at=not_none(), outcome="PROBLEM", note="Rotated the key it was leaking"),
        )
        assert_that(_item(context)["acknowledgement"], none())


def test_a_note_is_optional_and_blank_is_none():
    with given([*signed_in(), there_is_an_agent(), there_is_an_anomaly()]) as context:
        post(context, ACKNOWLEDGE, {"note": "   "})
        post(context, RESOLVE, {"outcome": "EXPECTED"})

        item = _item(context)
        assert_that(item["acknowledgement"]["note"], none())
        assert_that(item["resolution"], has_entries(outcome="EXPECTED", note=None))


def test_a_resolution_must_say_whether_it_was_expected_or_a_problem():
    with given([*signed_in(), there_is_an_agent(), there_is_an_anomaly()]) as context:
        for body in ({}, {"outcome": "FINE"}):
            assert_that(post(context, RESOLVE, body).status_code, equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT))


def test_a_note_cannot_be_longer_than_it_can_be_kept():
    with given([*signed_in(), there_is_an_agent(), there_is_an_anomaly()]) as context:
        response = post(context, ACKNOWLEDGE, {"note": "x" * 2001})

        assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT))


def test_an_item_is_acknowledged_once():
    with given([*signed_in(), there_is_an_agent(), there_is_an_anomaly()]) as context:
        post(context, ACKNOWLEDGE, {"note": "first"})

        response = post(context, ACKNOWLEDGE, {"note": "second"})

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
        assert_that(_item(context)["acknowledgement"]["note"], equal_to("first"))


def test_a_resolved_item_is_neither_acknowledged_nor_resolved_again():
    with given([*signed_in(), there_is_an_agent(), there_is_an_anomaly()]) as context:
        post(context, RESOLVE, {"outcome": "EXPECTED", "note": "first"})

        assert_that(post(context, ACKNOWLEDGE, {}).status_code, equal_to(status.HTTP_409_CONFLICT))
        assert_that(
            post(context, RESOLVE, {"outcome": "PROBLEM"}).status_code,
            equal_to(status.HTTP_409_CONFLICT),
        )
        assert_that(_item(context)["resolution"], has_entries(outcome="EXPECTED", note="first"))


def test_a_member_who_owns_the_agent_cannot_acknowledge_or_resolve():
    with given(
        [
            *signed_in(OrganizationRole.MEMBER),
            there_is_an_agent(),
            there_is_agent_access(access_role_id=AGENT_OWNER_ROLE_ID),
            there_is_an_anomaly(),
        ]
    ) as context:
        assert_that(post(context, ACKNOWLEDGE, {}).status_code, equal_to(status.HTTP_403_FORBIDDEN))
        assert_that(post(context, RESOLVE, {"outcome": "EXPECTED"}).status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_an_item_that_is_not_the_agents_is_not_found():
    with given([*signed_in(), there_is_an_agent(), there_is_an_anomaly()]) as context:
        assert_that(post(context, ACKNOWLEDGE, {}, anomaly_id=uuid4()).status_code, equal_to(status.HTTP_404_NOT_FOUND))

        with when("the item belongs to another Agent of the Organization"):
            other_item = context.anomaly.id
            there_is_an_agent(name="Second")(context)

        assert_that(
            post(context, RESOLVE, {"outcome": "EXPECTED"}, anomaly_id=other_item).status_code,
            equal_to(status.HTTP_404_NOT_FOUND),
        )


def test_another_organizations_agent_is_out_of_reach():
    with given([*signed_in(), there_is_an_agent_in_another_org(), there_is_an_anomaly()]) as context:
        assert_that(post(context, ACKNOWLEDGE, {}).status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_acknowledging_and_resolving_are_audited_against_the_agent():
    with given([*signed_in(), there_is_an_agent(), there_is_an_anomaly()]) as context:
        post(context, ACKNOWLEDGE, {"note": "on it"})
        post(context, RESOLVE, {"outcome": "PROBLEM", "note": "fixed"})

        (acknowledged,) = events_named(context, ACKNOWLEDGED)
        (resolved,) = events_named(context, RESOLVED)
        for event in (acknowledged, resolved):
            assert_that(event.subject, has_entries(type="AGENT", id=str(context.agent.id)))
            assert_that(
                event.payload, has_entries(anomaly_id=str(context.anomaly.id), subject_display=context.agent.name)
            )
        assert_that(acknowledged.payload, has_entries(note="on it"))
        assert_that(resolved.payload, has_entries(outcome="PROBLEM", note="fixed"))


def test_a_refused_attempt_leaves_no_audit_event():
    with given([*signed_in(), there_is_an_agent(), there_is_an_anomaly()]) as context:
        post(context, RESOLVE, {"outcome": "EXPECTED"})
        post(context, RESOLVE, {"outcome": "PROBLEM"})

        assert_that(events_named(context, RESOLVED), has_length(1))
