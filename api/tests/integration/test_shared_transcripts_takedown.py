"""Shared Transcripts: a Platform Administrator takes a Share Link down from its URL."""

from uuid import uuid7

import pytest
from fastapi import status
from hamcrest import assert_that, equal_to, has_entries, has_length, is_

from api.domains.events.models import ActorIdentityType
from api.domains.users.organization_users.models import OrganizationRole
from api.tests.core.givenpy import given, then, when
from api.tests.integration.test_shared_transcripts import (
    _PUBLIC,
    _THREAD,
    _auth,
    _events,
    _given,
    _member_token,
    _revoke,
    _shared,
    web_chat_thread_has_messages,
)
from api.tests.steps.user import there_is_a_user, there_is_an_access_token_for_user

_TAKEDOWNS = "/api/v1/platform/shared-transcripts/takedowns"


def _platform_admin_token(context) -> tuple[str, str]:
    """A Platform Administrator with no Membership in the Organization; returns (token, email)."""
    saved = (context.user, context.organization_user, context.access_token, context.current_user_context)
    organization = context.organization
    del context.organization
    try:
        admin_id = uuid7()
        email = f"platform-{admin_id}@example.com"
        there_is_a_user(id=admin_id, name="Platform Admin", email=email, is_platform_admin=True)(context)
        there_is_an_access_token_for_user(admin_id)(context)
        token = context.access_token
    finally:
        context.organization = organization
        context.user, context.organization_user, context.access_token, context.current_user_context = saved
    return token, email


def _take_down(context, link: str, token: str):
    return context.client.post(_TAKEDOWNS, headers=_auth(token), json={"link": link})


@pytest.mark.parametrize(
    "as_pasted",
    [
        lambda token: f"https://agents.example.com/s/{token}",
        lambda token: f"https://agents.example.com/s/{token}?utm_source=slack",
        lambda token: f"  /s/{token}  ",
        lambda token: token,
    ],
    ids=["url", "url-with-query", "path", "bare-token"],
)
def test_a_platform_administrator_takes_a_share_link_down_from_what_they_paste(as_pasted):
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        created = _shared(context)
        admin_token, admin_email = _platform_admin_token(context)

        with when("a Platform Administrator pastes the Share Link"):
            response = _take_down(context, as_pasted(created["token"]), admin_token)

        with then("it is taken down, saying only which conversation it was"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
            assert_that(
                response.json(),
                equal_to(
                    {
                        "title": "How do I rotate my API key?",
                        "agent_name": context.agent.name,
                        "organization_name": context.organization.name,
                        "already_revoked": False,
                    }
                ),
            )

        with then("the Share Link no longer reads"):
            read = context.client.get(_PUBLIC.format(token=created["token"]))
            assert_that(read.status_code, equal_to(status.HTTP_404_NOT_FOUND))

        with then("the Organization's list shows it revoked"):
            listed = context.client.get(
                f"/api/v1/organizations/{context.organization.id}/shared-transcripts",
                headers=_auth(context.access_token),
            ).json()["items"]
            assert_that(listed[0]["revoked_at"] is not None, is_(True))

        with then("one Security Audit Record names the Platform Administrator, not a Member"):
            events = _events(context, "shared_transcript.taken_down")
            assert_that(events, has_length(1))
            assert_that(
                events[0].payload,
                has_entries(
                    shared_transcript_id=created["shared_transcript"]["id"],
                    agent_id=str(context.agent.id),
                    actor_display=admin_email,
                ),
            )
            assert_that(events[0].organization_id, equal_to(context.organization.id))
            assert_that(events[0].actor, has_entries(type=ActorIdentityType.USER.value, organization_id=None))
            assert_that(_events(context, "shared_transcript.revoked"), has_length(0))


def test_taking_down_again_changes_nothing_and_records_nothing():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        created = _shared(context)
        admin_token, _ = _platform_admin_token(context)
        _take_down(context, created["path"], admin_token)

        with when("the Platform Administrator takes it down again"):
            again = _take_down(context, created["path"], admin_token)

        with then("it says it was already revoked, and only the first takedown is recorded"):
            assert_that(again.status_code, equal_to(200))
            assert_that(again.json()["already_revoked"], is_(True))
            assert_that(_events(context, "shared_transcript.taken_down"), has_length(1))


def test_taking_down_a_link_its_sharer_revoked_still_holds_it_down():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        created = _shared(context)
        transcript_id = created["shared_transcript"]["id"]
        _revoke(context, transcript_id)
        admin_token, _ = _platform_admin_token(context)

        with when("a Platform Administrator takes it down, then the sharer tries to restore it"):
            taken = _take_down(context, created["path"], admin_token)
            restored = context.client.post(
                f"/api/v1/organizations/{context.organization.id}/shared-transcripts/{transcript_id}/restore",
                headers=_auth(context.access_token),
            )

        with then("the takedown is recorded, the restore refused, and the link stays down"):
            assert_that(taken.json()["already_revoked"], is_(True))
            assert_that(_events(context, "shared_transcript.taken_down"), has_length(1))
            assert_that(restored.status_code, equal_to(status.HTTP_409_CONFLICT))
            assert_that(context.client.get(_PUBLIC.format(token=created["token"])).status_code, equal_to(404))


def test_an_unknown_link_is_not_found_and_anything_else_is_rejected():
    with given([*_given()]) as context:
        admin_token, _ = _platform_admin_token(context)

        with when("the Platform Administrator pastes links that hold no live token"):
            unknown = _take_down(context, "https://agents.example.com/s/" + "A" * 43, admin_token)
            malformed = _take_down(context, "https://agents.example.com/dashboard/settings", admin_token)
            short = _take_down(context, "/s/abc", admin_token)

        with then("an unknown token is not found and the others are rejected"):
            assert_that(unknown.status_code, equal_to(status.HTTP_404_NOT_FOUND))
            assert_that([malformed.status_code, short.status_code], equal_to([400, 400]))


def test_only_a_platform_administrator_can_take_a_link_down():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        created = _shared(context)
        member_token, _ = _member_token(context, OrganizationRole.MEMBER)

        with when("the sharing Owner and a Member try the platform takedown"):
            owner = _take_down(context, created["path"], context.access_token)
            member = _take_down(context, created["path"], member_token)

        with then("both are forbidden and the link still reads"):
            assert_that([owner.status_code, member.status_code], equal_to([403, 403]))
            read = context.client.get(_PUBLIC.format(token=created["token"]))
            assert_that(read.status_code, equal_to(status.HTTP_200_OK))
