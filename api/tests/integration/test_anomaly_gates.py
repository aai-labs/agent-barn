"""What decides whether anomaly detection runs for an Organization.

The contract under test:

- it runs only while it is on for the platform, the Organization's Tier allows it and the
  Organization has not turned it off; an Organization that never chose counts as on;
- each scheduled check stops it wherever one of those no longer holds, as an Organization
  turning it off does: ongoing Anomalies end and how far each Agent was read is forgotten;
- an Organization's own setting survives the platform switch and its Tier, so detection
  resumes when they allow it again;
- while it is off for the platform Organizations do not have it at all, except that the
  setting's read says so, and an Agent already quarantined keeps what releasing it takes
  (`test_anomaly_quarantine`);
- a check under way when it is turned off for the platform records nothing;
- an Organization whose Tier does not allow it sees so, and can turn it off but not on.
"""

from datetime import UTC, datetime
from unittest.mock import patch

from fastapi import status
from hamcrest import assert_that, contains_exactly, empty, equal_to, has_entries, has_properties, none, not_none
from sqlmodel import Session, col, select

from api.domains.anomalies.models import AgentAnomalyState, AnomalySignal, PlatformAnomalySettings
from api.domains.anomalies.service import AnomalyCheckService
from api.domains.organizations.models import Organization
from api.domains.tiers.models import FREE_TIER_KEY
from api.domains.tiers.repository import TierRepository
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.tests.core.givenpy import given, then, when
from api.tests.integration.test_anomaly_checks import (
    _GIVEN,
    LATER,
    NOW,
    _anomalies,
    _check,
    _in_last_hour,
    _save,
    _spread,
    _tool_call,
    costs_are_synced_until,
    usual_activity,
)
from api.tests.integration.test_anomaly_settings import (
    DETECTION,
    SETTINGS_CHANGED,
    auth,
    events_named,
    get_detection,
    put_detection,
    signed_in,
)
from api.tests.steps.agent import there_is_an_agent

SPIKE = AnomalySignal.TOOL_CALLS_PER_HOUR
ORGANIZATION_ANOMALIES = "/api/v1/organizations/{organization_id}/anomalies"
AGENT_ANOMALIES = "/api/v1/organizations/{organization_id}/agents/{agent_id}/anomalies"
NORMAL = "/api/v1/organizations/{organization_id}/agents/{agent_id}/normal-behaviour"
OVERRIDE = "/api/v1/organizations/{organization_id}/agents/{agent_id}/anomaly-override"
RELEASE = "/api/v1/organizations/{organization_id}/agents/{agent_id}/quarantine/release"

# No Organization setting is stored: the Organization never chose.
_CHECKED = [*_GIVEN, costs_are_synced_until(NOW), usual_activity()]


def _engine(context):
    return context.injector.get(PostgresRepositoryDelegate).engine


def _set_platform(context, enabled: bool) -> None:
    with Session(_engine(context)) as session:
        session.merge(PlatformAnomalySettings(id=1, enabled=enabled, updated_at=datetime.now(UTC)))
        session.commit()


def _put_on_tier(context, key: str | None) -> None:
    """Straight into the row: how an Organization comes to be on a Tier is not under test."""
    tier_id = context.injector.get(TierRepository).system_tier_id(key) if key is not None else None
    with Session(_engine(context)) as session:
        organization = session.get(Organization, context.organization.id)
        assert organization is not None
        organization.tier_id = tier_id
        session.add(organization)
        session.commit()


def the_platform_has_detection_off():
    return lambda context: _set_platform(context, False)


def the_organization_is_on_the_free_tier():
    return lambda context: _put_on_tier(context, FREE_TIER_KEY)


def _spike(context, now: datetime = NOW, count: int = 200) -> None:
    _save(context, *[_tool_call(context.agent, at) for at in _spread(_in_last_hour(now), count, minutes=30)])


def _read_positions(context) -> list[AgentAnomalyState]:
    with Session(_engine(context)) as session:
        return list(session.exec(select(AgentAnomalyState).where(col(AgentAnomalyState.agent_id) == context.agent.id)))


def test_an_organization_that_never_chose_is_checked():
    with given(_CHECKED) as context:
        _spike(context)

        summary = _check(context)

        assert_that(summary, has_properties(organizations=1, agents=1, failures=0))
        assert_that(_anomalies(context, SPIKE), contains_exactly(has_properties(ended_at=None)))


def test_nothing_is_checked_while_detection_is_off_for_the_platform():
    with given([*_CHECKED, the_platform_has_detection_off()]) as context:
        _spike(context)

        summary = _check(context)

        assert_that(summary, has_properties(organizations=0, agents=0))
        assert_that(_anomalies(context), empty())
        assert_that(_read_positions(context), empty())


def test_nothing_is_checked_for_an_organization_whose_tier_does_not_allow_it():
    with given([*_CHECKED, the_organization_is_on_the_free_tier()]) as context:
        _spike(context)

        summary = _check(context)

        assert_that(summary, has_properties(organizations=0, agents=0))
        assert_that(_anomalies(context), empty())


def test_turning_it_off_for_the_platform_stops_it_at_the_next_check_and_on_resumes_it():
    with given(_CHECKED) as context:
        _spike(context)
        _check(context)

        with when("it is turned off for the platform and the next check runs"):
            _set_platform(context, False)
            still_ongoing = _anomalies(context, SPIKE)[0].ended_at
            _check(context, LATER)

        with then("what was ongoing ended at that check, and how far the Agent was read is forgotten"):
            assert_that(still_ongoing, none())
            assert_that(_anomalies(context, SPIKE), contains_exactly(has_properties(ended_at=not_none())))
            assert_that(_read_positions(context), empty())

        with when("it is turned back on while the spike goes on"):
            _set_platform(context, True)
            _spike(context, LATER, 300)
            _check(context, LATER)

        with then("the Organization is checked again without having chosen anything, and a new Anomaly started"):
            assert_that(
                _anomalies(context, SPIKE),
                contains_exactly(has_properties(ended_at=not_none()), has_properties(ended_at=None)),
            )
            assert_that(events_named(context, SETTINGS_CHANGED), empty())


def test_a_tier_that_stops_allowing_it_stops_it_and_one_that_allows_it_again_resumes_it():
    with given(_CHECKED) as context:
        _spike(context)
        _check(context)

        with when("the Organization moves to a Tier without it"):
            _put_on_tier(context, FREE_TIER_KEY)
            _check(context, LATER)

        with then("what was ongoing ended and how far the Agent was read is forgotten"):
            assert_that(_anomalies(context, SPIKE), contains_exactly(has_properties(ended_at=not_none())))
            assert_that(_read_positions(context), empty())

        with when("it moves back to one that allows it, while the spike goes on"):
            _put_on_tier(context, "cloud_1")
            _spike(context, LATER, 300)
            _check(context, LATER)

        with then("a new Anomaly started"):
            assert_that(
                _anomalies(context, SPIKE),
                contains_exactly(has_properties(ended_at=not_none()), has_properties(ended_at=None)),
            )


def test_an_organization_that_turned_it_off_stays_off_when_the_platform_turns_it_back_on():
    with given(signed_in()) as context:
        put_detection(context, False)

        with when("it is turned off and on again for the platform"):
            _set_platform(context, False)
            _set_platform(context, True)

        with then("the Organization's own choice is as it left it"):
            assert_that(get_detection(context).json(), has_entries(enabled=False))


def test_organizations_do_not_have_it_while_it_is_off_for_the_platform():
    with given([*signed_in(), there_is_an_agent(), the_platform_has_detection_off()]) as context:
        ids = {"organization_id": context.organization.id, "agent_id": context.agent.id}
        with then("the setting says it is off for the platform, for the web app to hide the rest"):
            read = get_detection(context)
            assert_that(read.status_code, equal_to(status.HTTP_200_OK))
            assert_that(read.json(), has_entries(platform_enabled=False))

        responses = [
            put_detection(context, False),
            context.client.get(ORGANIZATION_ANOMALIES.format(**ids), headers=auth(context)),
            context.client.get(AGENT_ANOMALIES.format(**ids), headers=auth(context)),
            context.client.get(NORMAL.format(**ids), headers=auth(context)),
            context.client.put(OVERRIDE.format(**ids), json={"sensitivity": "HIGH"}, headers=auth(context)),
        ]

        assert_that(
            [response.status_code for response in responses], equal_to([status.HTTP_404_NOT_FOUND] * len(responses))
        )
        assert_that(events_named(context, SETTINGS_CHANGED), empty())


def test_releasing_an_agent_that_is_not_quarantined_says_so_while_it_is_off_for_the_platform():
    with given([*signed_in(), there_is_an_agent(), the_platform_has_detection_off()]) as context:
        response = context.client.post(
            RELEASE.format(organization_id=context.organization.id, agent_id=context.agent.id), headers=auth(context)
        )

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))


def test_a_check_under_way_when_it_is_turned_off_for_the_platform_records_nothing():
    with given(_CHECKED) as context:
        _spike(context)
        original = AnomalyCheckService.history

        def history(self, *args, **kwargs):
            read = original(self, *args, **kwargs)
            _set_platform(context, False)
            return read

        with patch.object(AnomalyCheckService, "history", history):
            _check(context)

        assert_that(_anomalies(context), empty())
        assert_that(_read_positions(context), empty())


def test_an_organization_whose_tier_does_not_allow_it_can_turn_it_off_but_not_on():
    with given([*signed_in(), the_organization_is_on_the_free_tier()]) as context:
        with then("it sees that its Tier does not allow it"):
            assert_that(get_detection(context).json(), has_entries(enabled=True, tier_allows=False))

        with then("turning it off is allowed"):
            assert_that(put_detection(context, False).json(), has_entries(enabled=False, tier_allows=False))

        with then("turning it on is refused as any feature its Tier leaves out"):
            response = put_detection(context, True)
            assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))
            assert_that(
                response.json()["detail"], has_entries(code="TIER_FEATURE_UNAVAILABLE", feature="anomaly_detection")
            )
            assert_that(get_detection(context).json(), has_entries(enabled=False))

        with then("alerts can still be changed"):
            response = context.client.put(
                DETECTION.format(organization_id=context.organization.id),
                json={"alerts_enabled": False},
                headers=auth(context),
            )
            assert_that(response.json(), has_entries(alerts_enabled=False))
