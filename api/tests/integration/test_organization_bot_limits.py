"""How many Bots each of an Organization's Parent Agents may hold.

Like the Agent Limit it is layered: the Organization's own, set by a Platform
Administrator, else its Tier's, else the platform's default Bot Limit (5 until a Platform
Administrator saves one). No layer may exceed 10, as a Bot's slot names its ports. A trial
has no layer of its own: it is on the Free Tier. Lowering a limit keeps the Bots there are;
it only stops new ones.
"""

import pytest
from fastapi import status
from hamcrest import assert_that, contains_string, equal_to, has_entries

from api.domains.agents.repository import AgentRepository
from api.domains.organizations.repository import OrganizationRepository
from api.domains.organizations.settings_repository import OrganizationSettingsRepository
from api.domains.tiers.repository import TierRepository
from api.tests.core.givenpy import given, then, when
from api.tests.integration.test_agent_bots import _create_bot, _parent_with_bots
from api.tests.integration.test_organization_agent_limits import (
    SETTINGS,
    _setup,
    a_platform_administrator_is_signed_in,
    auth,
)
from api.tests.integration.test_organization_tiers import TIER_IDS, _actor, on_tier
from api.tests.integration.test_spend_limits import events_named

PLATFORM_BOT_LIMIT = "/api/v1/platform/organizations/{organization_id}/bot-limit"


def each_agent_may_hold(limit: int | None):
    def step(context):
        organizations = context.injector.get(OrganizationRepository)
        organization = organizations.get(context.organization.id)
        organization.bot_limit = limit
        organizations.save(organization)

    return step


def the_platform_default_is(limit: int):
    def step(context):
        context.injector.get(OrganizationSettingsRepository).set_settings(
            {"default_bot_limit": limit}, 10, context.user.id, "Platform Admin"
        )

    return step


def the_tier_allows(key: str, limit: int):
    def step(context):
        context.injector.get(TierRepository).update_with_events(
            TIER_IDS[key], {"bot_limit": limit}, actor=_actor(context)
        )

    return step


def put_bot_limit(context, payload):
    return context.client.put(
        PLATFORM_BOT_LIMIT.format(organization_id=context.organization.id), json=payload, headers=auth(context)
    )


def read_organization(context):
    return context.client.get(f"/api/v1/organizations/{context.organization.id}", headers=auth(context)).json()


# --- the limit in force ------------------------------------------------------------------


def test_without_any_setting_a_parent_agent_holds_five_bots():
    with given(_setup(_parent_with_bots(1, 2, 3, 4, 5))) as context:
        response = _create_bot(context, context.parent)

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
        assert_that(response.json()["detail"], contains_string("at most 5 Bots"))
        assert_that(read_organization(context), has_entries(bot_limit=5))


def test_an_organizations_own_limit_refuses_the_bot_past_it():
    with given(_setup(_parent_with_bots(1, 2), each_agent_may_hold(2))) as context:
        response = _create_bot(context, context.parent)

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
        assert_that(response.json()["detail"], contains_string("at most 2 Bots"))


def test_a_higher_own_limit_gives_a_sixth_bot_the_next_slot():
    with given(_setup(_parent_with_bots(1, 2, 3, 4, 5), each_agent_may_hold(7))) as context:
        response = _create_bot(context, context.parent)

        assert_that(response.status_code, equal_to(status.HTTP_201_CREATED), response.text)
        stored = context.injector.get(AgentRepository).get_by_id(response.json()["id"])
        assert_that(stored.bot_slot, equal_to(6))


def test_the_platforms_default_applies_without_an_own_limit():
    with given(_setup(_parent_with_bots(1, 2), the_platform_default_is(2))) as context:
        response = _create_bot(context, context.parent)

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
        assert_that(read_organization(context), has_entries(bot_limit=2))


def test_a_tiers_limit_beats_the_platforms_default_and_an_own_limit_beats_both():
    with given(
        _setup(_parent_with_bots(1), the_platform_default_is(8), the_tier_allows("cloud_1", 1), on_tier("cloud_1"))
    ) as context:
        refused = _create_bot(context, context.parent)
        assert_that(refused.status_code, equal_to(status.HTTP_409_CONFLICT))
        assert_that(read_organization(context), has_entries(bot_limit=1))

        with when("the Organization is allowed two of its own"):
            each_agent_may_hold(2)(context)

        with then("the second Bot is made"):
            response = _create_bot(context, context.parent)
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED), response.text)


def test_lowering_the_limit_keeps_the_bots_there_are():
    with given(_setup(_parent_with_bots(1, 2, 3), each_agent_may_hold(1))) as context:
        response = _create_bot(context, context.parent)

        assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
        bots = context.client.get(
            f"/api/v1/organizations/{context.organization.id}/agents/{context.parent.id}/bots", headers=auth(context)
        ).json()
        assert_that(len(bots), equal_to(3))


# --- a Platform Administrator sets it ------------------------------------------------------


def test_a_platform_administrator_sets_an_organizations_limit():
    with given(_setup(a_platform_administrator_is_signed_in())) as context:
        with when("they allow each Agent eight Bots"):
            response = put_bot_limit(context, {"bot_limit": 8})

        with then("it is stored, shown, and audited"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
            assert_that(response.json(), has_entries(bot_limit=8, bot_limit_in_force=8))
            stored = context.injector.get(OrganizationRepository).get(context.organization.id)
            assert_that(stored.bot_limit, equal_to(8))
            (event,) = events_named(context, "organization.bot_limit.changed")
            assert_that(event.payload, has_entries(bot_limit=8, previous_bot_limit=None))


def test_clearing_an_organizations_limit_returns_it_to_the_default():
    with given(_setup(each_agent_may_hold(3), a_platform_administrator_is_signed_in())) as context:
        response = put_bot_limit(context, {"bot_limit": None})

        assert_that(response.status_code, equal_to(status.HTTP_200_OK))
        assert_that(response.json(), has_entries(bot_limit=None, bot_limit_in_force=5))


@pytest.mark.parametrize("payload", [{"bot_limit": -1}, {"bot_limit": 11}, {"bot_limit": 1.5}, {}])
def test_an_invalid_limit_is_refused(payload):
    with given(_setup(a_platform_administrator_is_signed_in())) as context:
        response = put_bot_limit(context, payload)

        assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT))


def test_only_a_platform_administrator_sets_it():
    with given(_setup()) as context:
        response = put_bot_limit(context, {"bot_limit": 2})

        assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))


# --- the platform's default --------------------------------------------------------------


def test_the_default_starts_at_five_and_is_saved_on_its_own_and_audited():
    with given(_setup(a_platform_administrator_is_signed_in(), default="3")) as context:
        assert_that(
            context.client.get(SETTINGS, headers=auth(context)).json(),
            has_entries(default_agent_limit=3, default_bot_limit=5),
        )

        with when("a Platform Administrator saves a default of 7 Bots"):
            saved = context.client.put(SETTINGS, json={"default_bot_limit": 7}, headers=auth(context))

        with then("the Agent default is untouched, and only the Bot default's change is audited"):
            assert_that(saved.status_code, equal_to(status.HTTP_200_OK), saved.text)
            assert_that(saved.json(), has_entries(default_agent_limit=3, default_bot_limit=7))
            read = context.client.get(
                f"/api/v1/platform/organizations/{context.organization.id}", headers=auth(context)
            )
            assert_that(read.json(), has_entries(bot_limit=None, bot_limit_in_force=7))
            events = events_named(context, "platform.organization_settings.changed")
            assert_that(
                [(e.payload["setting"], e.payload["previous"], e.payload["current"]) for e in events],
                equal_to([("default_bot_limit", 5.0, 7.0)]),
            )


@pytest.mark.parametrize(
    "payload", [{"default_bot_limit": -1}, {"default_bot_limit": 11}, {"default_bot_limit": None}, {}]
)
def test_an_impossible_bot_default_is_refused(payload):
    with given(_setup(a_platform_administrator_is_signed_in())) as context:
        response = context.client.put(SETTINGS, json=payload, headers=auth(context))

        assert_that(response.status_code, equal_to(status.HTTP_422_UNPROCESSABLE_CONTENT))
