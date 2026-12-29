"""All of an Organization's flagged activity in one place (AF-465).

The contract under test:

- Owners and Admins list every live Agent's flagged items together, newest first, each
  naming its Agent; Members and outsiders cannot;
- the list narrows by Agent, by review status (new, acknowledged, resolved) and by
  severity, and pages;
- a deleted Agent's items are not listed.
"""

from datetime import UTC, datetime, timedelta

from fastapi import status
from hamcrest import assert_that, contains_exactly, equal_to, has_entries

from api.domains.agents.models import Agent
from api.domains.anomalies.models import AgentAnomaly, AnomalySignal, ClassificationState
from api.domains.rbac.catalog import OrganizationRole
from api.tests.core.givenpy import given
from api.tests.integration.test_anomaly_reads import ANOMALIES, _save, auth, signed_in
from api.tests.steps.agent import there_is_an_agent

LIST = "/api/v1/organizations/{organization_id}/anomalies"
START = datetime(2026, 11, 20, 9, 0, tzinfo=UTC)


def _anomaly(agent: Agent, hours: int, subject: str, **fields) -> AgentAnomaly:
    at = START + timedelta(hours=hours)
    return AgentAnomaly(
        organization_id=agent.organization_id,
        agent_id=agent.id,
        signal=AnomalySignal.NEW_DESTINATION.value,
        subject=subject,
        observed_value=1,
        started_at=at,
        last_observed_at=at,
        ended_at=at,
        **fields,
    )


def two_agents_with_flagged_activity():
    def step(context):
        there_is_an_agent(name="Sally")(context)
        sally = context.agent
        there_is_an_agent(name="Bob")(context)
        bob = context.agent
        reviewed = {"acknowledged_at": START, "acknowledged_by_display": "Ada"}
        resolved = {"resolved_at": START, "resolved_by_display": "Ada", "resolution_outcome": "EXPECTED"}
        _save(
            context,
            _anomaly(sally, 1, "new.example.com"),
            _anomaly(bob, 2, "acked.example.com", **reviewed),
            _anomaly(sally, 3, "resolved.example.com", **resolved),
            _anomaly(
                bob,
                4,
                "critical.example.com",
                classification_state=ClassificationState.CLASSIFIED.value,
                classification_category="RISKY_ACTION",
                classification_severity=3.0,
            ),
        )
        context.sally, context.bob = sally, bob

    return step


def list_anomalies(context, organization_id=None, **params):
    return context.client.get(
        LIST.format(organization_id=organization_id or context.organization.id),
        params=params,
        headers=auth(context),
    )


def _subjects(response) -> list[str]:
    return [item["subject"] for item in response.json()["items"]]


def test_an_owner_sees_every_agents_flagged_activity_newest_first_with_its_agent():
    with given([*signed_in(), two_agents_with_flagged_activity()]) as context:
        response = list_anomalies(context)

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        assert_that(response.json()["total"], equal_to(4))
        assert_that(
            _subjects(response),
            equal_to(["critical.example.com", "resolved.example.com", "acked.example.com", "new.example.com"]),
        )
        assert_that(
            response.json()["items"][0],
            has_entries(agent_id=str(context.bob.id), agent_name="Bob"),
        )


def test_an_admin_sees_it_too():
    with given([*signed_in(OrganizationRole.ADMIN), two_agents_with_flagged_activity()]) as context:
        assert_that(list_anomalies(context).json()["total"], equal_to(4))


def test_the_list_narrows_to_one_agent():
    with given([*signed_in(), two_agents_with_flagged_activity()]) as context:
        response = list_anomalies(context, agent_id=str(context.sally.id))

        assert_that(_subjects(response), contains_exactly("resolved.example.com", "new.example.com"))


def test_the_list_narrows_by_review_status():
    with given([*signed_in(), two_agents_with_flagged_activity()]) as context:
        unresolved = list_anomalies(context, status=["NEW", "ACKNOWLEDGED"])
        resolved = list_anomalies(context, status="RESOLVED")

        assert_that(
            _subjects(unresolved),
            contains_exactly("critical.example.com", "acked.example.com", "new.example.com"),
        )
        assert_that(_subjects(resolved), contains_exactly("resolved.example.com"))


def test_one_agents_list_narrows_by_review_status_too():
    with given([*signed_in(), two_agents_with_flagged_activity()]) as context:
        url = ANOMALIES.format(organization_id=context.organization.id, agent_id=context.sally.id)

        unresolved = context.client.get(url, params={"status": ["NEW", "ACKNOWLEDGED"]}, headers=auth(context))
        every = context.client.get(url, headers=auth(context))

        assert_that(_subjects(unresolved), contains_exactly("new.example.com"))
        assert_that(unresolved.json()["total"], equal_to(1))
        assert_that(_subjects(every), contains_exactly("resolved.example.com", "new.example.com"))


def test_the_list_narrows_by_severity():
    with given([*signed_in(), two_agents_with_flagged_activity()]) as context:
        response = list_anomalies(context, severity="CRITICAL")

        assert_that(_subjects(response), contains_exactly("critical.example.com"))


def test_the_list_pages():
    with given([*signed_in(), two_agents_with_flagged_activity()]) as context:
        response = list_anomalies(context, page=2, page_size=3)

        assert_that(response.json(), has_entries(total=4, page=2, page_size=3))
        assert_that(_subjects(response), contains_exactly("new.example.com"))


def test_a_deleted_agents_activity_is_not_listed():
    with given([*signed_in(), two_agents_with_flagged_activity()]) as context:
        bob = context.bob
        bob.deleted_at = datetime.now(UTC)
        _save(context, bob)

        assert_that(_subjects(list_anomalies(context)), contains_exactly("resolved.example.com", "new.example.com"))


def test_a_member_cannot_see_the_organizations_flagged_activity():
    with given([*signed_in(OrganizationRole.MEMBER), two_agents_with_flagged_activity()]) as context:
        assert_that(list_anomalies(context).status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_an_unknown_status_or_severity_is_refused():
    with given([*signed_in(), two_agents_with_flagged_activity()]) as context:
        for params in ({"status": "CLOSED"}, {"severity": "EXTREME"}):
            assert_that(
                list_anomalies(context, **params).status_code,
                equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT),
            )
