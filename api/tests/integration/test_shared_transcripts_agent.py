"""Shared Transcripts on an Agent's page: its Agent Owners see every share of it, and
rename or revoke any of them."""

from fastapi import status
from hamcrest import assert_that, contains_exactly, equal_to, has_entries, has_length

from api.domains.rbac.catalog import AGENT_EDITOR_ROLE_ID, AGENT_OWNER_ROLE_ID
from api.domains.users.organization_users.models import OrganizationRole
from api.tests.core.givenpy import given, then, when
from api.tests.integration.test_shared_transcripts import (
    _AGENT,
    _THREAD,
    _auth,
    _events,
    _given,
    _member_token,
    _rename,
    _revoke,
    _shared,
    web_chat_thread_has_messages,
)
from api.tests.steps.agent import there_is_an_agent


def _list(context, token: str | None = None, agent_id=None):
    return context.client.get(
        _AGENT.format(organization_id=context.organization.id, agent_id=agent_id or context.agent.id)
        + "/shared-transcripts",
        headers=_auth(token or context.access_token),
    )


def _other_agents_share(context) -> dict:
    """A share of a second Agent, leaving the scenario's Agent in place."""
    agent = context.agent
    there_is_an_agent(name="Other Agent")(context)
    web_chat_thread_has_messages([("user", "Unrelated"), ("agent", "Sure.")])(context)
    other = _shared(context)
    other_agent_id = context.agent.id
    context.agent = agent
    return {**other, "agent_id": other_agent_id}


def test_an_agent_owner_sees_every_share_of_their_agent_and_no_other():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        owners_share = _shared(context, title="The Owner's share")
        _other_agents_share(context)
        agent_owner, _ = _member_token(context, OrganizationRole.MEMBER, AGENT_OWNER_ROLE_ID)

        with when("the Agent Owner, a Member, lists the Agent's shares"):
            response = _list(context, agent_owner)

        with then("they see the share someone else made, with who made it"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
            body = response.json()
            assert_that(body["total"], equal_to(1))
            assert_that(
                body["items"],
                contains_exactly(
                    has_entries(
                        id=owners_share["shared_transcript"]["id"],
                        title="The Owner's share",
                        status="LIVE",
                        shared_by_display=context.user.email,
                        shared_by_me=False,
                    )
                ),
            )


def test_only_an_agents_owners_may_list_its_shares():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        _shared(context)
        editor, _ = _member_token(context, OrganizationRole.MEMBER, AGENT_EDITOR_ROLE_ID)
        stranger, _ = _member_token(context, OrganizationRole.MEMBER)
        admin, _ = _member_token(context, OrganizationRole.ADMIN)

        with when("an Editor, a Member without access and an Admin list them"):
            codes = [_list(context, token).status_code for token in (editor, stranger, admin)]

        with then("the Editor is forbidden, the Agent is hidden from the stranger, and the Admin sees them"):
            assert_that(codes, equal_to([403, 404, 200]))


def test_an_agent_owner_renames_and_revokes_a_share_someone_else_made():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        transcript_id = _shared(context)["shared_transcript"]["id"]
        agent_owner, member = _member_token(context, OrganizationRole.MEMBER, AGENT_OWNER_ROLE_ID)

        with when("the Agent Owner renames it, then revokes it"):
            renamed = _rename(context, transcript_id, "Renamed by the Agent Owner", agent_owner)
            revoked = _revoke(context, transcript_id, agent_owner)

        with then("both work, and the revocation is recorded as theirs"):
            assert_that([renamed.status_code, revoked.status_code], equal_to([200, 204]))
            listed = _list(context).json()["items"]
            assert_that(listed[0], has_entries(title="Renamed by the Agent Owner", status="REVOKED"))
            events = _events(context, "shared_transcript.revoked")
            assert_that(events, has_length(1))
            assert_that(events[0].payload, has_entries(actor_display=member.email))


def test_an_agent_owner_cannot_touch_another_agents_shares():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        other = _other_agents_share(context)
        agent_owner, _ = _member_token(context, OrganizationRole.MEMBER, AGENT_OWNER_ROLE_ID)

        with when("the Agent Owner tries to rename and revoke a share of an Agent they don't own"):
            transcript_id = other["shared_transcript"]["id"]
            renamed = _rename(context, transcript_id, "Not mine", agent_owner)
            revoked = _revoke(context, transcript_id, agent_owner)

        with then("it reads as not found and stays live"):
            assert_that([renamed.status_code, revoked.status_code], equal_to([404, 404]))
            assert_that(_events(context, "shared_transcript.revoked"), has_length(0))
