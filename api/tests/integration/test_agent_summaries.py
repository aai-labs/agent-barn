"""The slim agent list: the fields list screens read, nothing else.

Every summary must say exactly what the full list says about the same Agent, so the
tests compare the two lists field by field rather than restate how each field is made.
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi import status
from hamcrest import assert_that, equal_to, greater_than, has_entries, has_item, not_none

from api.domains.agents.models import AgentStatus
from api.domains.agents.service import AgentService
from api.domains.rbac.catalog import AGENT_VIEWER_ROLE_ID, PermissionKey
from api.tests.core.givenpy import given
from api.tests.integration.test_agent_bots import (
    _GIVEN,
    BASE,
    _act_as_member,
    _auth,
    _get,
    _grant,
    _member,
    _parent_with_bots,
)
from api.tests.integration.test_agents import _a_role_with
from api.tests.steps.agent import there_is_an_agent
from api.tests.steps.conversation import there_is_a_recorded_message
from api.tests.steps.cost import cost_records_are_clean, there_are_cost_records

SUMMARY_FIELDS = {
    "id",
    "name",
    "status",
    "agent_type",
    "parent_agent_id",
    "created_at",
    "suspended_at",
    "quarantined_at",
    "creator",
    "last_activity_at",
    "configured_platform_keys",
    "model_source",
    "effective_model",
    "running_model",
    "pending_model",
    "allowed_actions",
}


def _a_mixed_team():
    """A parent with bots, a running Agent on its own model with activity, and a quarantined
    one made by the signed-in user, so every summary field has a non-default value somewhere."""

    def step(context):
        _parent_with_bots(1, 2)(context)
        there_is_an_agent(name="Override", model="litellm/openrouter/qwen/qwen3.6-plus", status=AgentStatus.RUNNING)(
            context
        )
        context.override = context.agent
        there_is_a_recorded_message(datetime(2026, 10, 1, 9, 0, tzinfo=UTC))(context)
        there_are_cost_records(occurred_at=datetime(2026, 10, 1, 9, 0, tzinfo=UTC) + timedelta(days=2))(context)
        there_is_an_agent(name="Made by me", created_by_user_id=context.user.id)(context)
        context.injector.get(AgentService).quarantine(context.agent.id, uuid4(), still_applies=lambda: True)

    return step


def _summaries(context, query=""):
    return context.client.get(f"{BASE}/summaries{query}", headers=_auth(context))


def _projected(full_response):
    return {
        **full_response.json(),
        "items": [{key: item[key] for key in SUMMARY_FIELDS} for item in full_response.json()["items"]],
    }


@pytest.mark.parametrize(
    "query",
    ["", "?include_bots=true", "?status=RUNNING", "?page=2&page_size=1", "?include_bots=true&page_size=2"],
)
def test_each_summary_says_what_the_full_list_says(query):
    with given([*_GIVEN, cost_records_are_clean(), _a_mixed_team()]) as context:
        summaries = _summaries(context, query)
        full = _get(context, query)

        assert_that(summaries.status_code, equal_to(status.HTTP_200_OK))
        assert_that(full.status_code, equal_to(status.HTTP_200_OK))
        assert_that(summaries.json(), equal_to(_projected(full)))


def test_a_summary_carries_only_the_list_fields():
    with given([*_GIVEN, cost_records_are_clean(), _a_mixed_team()]) as context:
        items = _summaries(context, "?include_bots=true").json()["items"]

        assert_that(len(items), equal_to(5))
        for item in items:
            assert_that(set(item), equal_to(SUMMARY_FIELDS))
        # The comparison with the full list means something only when the fields are filled.
        by_name = {item["name"]: item for item in items}
        assert_that(by_name["Override"], has_entries(model_source="override", last_activity_at=not_none()))
        assert_that(by_name["Bot 1"]["parent_agent_id"], equal_to(str(context.parent.id)))
        assert_that(len(by_name["Parent"]["allowed_actions"]), greater_than(0))
        assert_that(
            by_name["Made by me"], has_entries(creator=has_entries(email=context.user.email), quarantined_at=not_none())
        )


def test_a_member_gets_the_summaries_and_permissions_of_what_they_can_read():
    with given([*_GIVEN, cost_records_are_clean(), _a_mixed_team()]) as context:
        _member(context)
        _grant(context, context.parent, AGENT_VIEWER_ROLE_ID)
        _act_as_member(context)

        summaries = _summaries(context, "?include_bots=true")

        assert_that([item["name"] for item in summaries.json()["items"]], equal_to(["Parent", "Bot 1", "Bot 2"]))
        assert_that(summaries.json(), equal_to(_projected(_get(context, "?include_bots=true"))))
        assert_that(summaries.json()["items"][0]["allowed_actions"], has_item("agent.read"))


def test_a_member_who_may_read_an_agent_but_not_its_activity_sees_it_without_activity():
    with given([*_GIVEN, cost_records_are_clean(), _a_mixed_team()]) as context:
        _member(context)
        _grant(context, context.override, _a_role_with(context, {PermissionKey.AGENT_READ}))
        _act_as_member(context)

        summaries = _summaries(context, "?include_bots=true")

        # Listed through agent.read, while the activity it has stays behind activity.read.
        [item] = summaries.json()["items"]
        assert_that(item, has_entries(name="Override", last_activity_at=None, allowed_actions=["agent.read"]))
        assert_that(summaries.json(), equal_to(_projected(_get(context, "?include_bots=true"))))


def test_a_member_without_access_gets_no_summaries():
    with given([*_GIVEN, cost_records_are_clean(), _a_mixed_team()]) as context:
        _member(context)
        _act_as_member(context)

        summaries = _summaries(context, "?include_bots=true")

        assert_that(summaries.status_code, equal_to(status.HTTP_200_OK))
        assert_that(summaries.json(), has_entries(items=[], total=0))


def test_summaries_need_a_signed_in_user():
    with given(_GIVEN) as context:
        response = context.client.get(f"{BASE}/summaries")

        assert_that(response.status_code, equal_to(status.HTTP_401_UNAUTHORIZED))
