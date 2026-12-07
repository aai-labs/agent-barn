"""Shared Transcripts: the list keeps each Share Link, and a revoked share can be restored
by an Owner, Admin or Agent Owner, or by its sharer when they revoked it themselves."""

from datetime import UTC, datetime
from unittest.mock import patch

from fastapi import status
from hamcrest import assert_that, contains_string, equal_to, has_entries, has_length, not_
from sqlmodel import Session, select

from api.domains.agents.models import Agent, AgentAccess
from api.domains.rbac.catalog import AGENT_EDITOR_ROLE_ID, AGENT_OWNER_ROLE_ID
from api.domains.shared_transcripts.models import SharedTranscript
from api.domains.shared_transcripts.service import SharedTranscriptService
from api.domains.users.organization_users.models import OrganizationRole, OrganizationUser
from api.tests.core.givenpy import given, then, when
from api.tests.integration.test_shared_transcripts import (
    _ORG,
    _THREAD,
    _auth,
    _delegate,
    _events,
    _given,
    _list,
    _member_token,
    _members_share,
    _read_public,
    _revoke,
    _shared,
    web_chat_thread_has_messages,
)
from api.tests.integration.test_shared_transcripts_agent import _list as _list_agent
from api.tests.integration.test_shared_transcripts_takedown import _platform_admin_token, _take_down


def _remove_agent_access(context, user) -> None:
    with Session(_delegate(context).engine) as session:
        membership = session.exec(
            select(OrganizationUser).where(
                OrganizationUser.user_id == user.id, OrganizationUser.organization_id == context.organization.id
            )
        ).one()
        for access in session.exec(select(AgentAccess).where(AgentAccess.membership_id == membership.id)).all():
            session.delete(access)
        session.commit()


def _restore(context, transcript_id: str, token: str | None = None):
    return context.client.post(
        _ORG.format(organization_id=context.organization.id) + f"/shared-transcripts/{transcript_id}/restore",
        headers=_auth(token or context.access_token),
    )


def test_the_lists_keep_each_share_link_but_the_database_holds_no_readable_token():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        created = _shared(context)

        with when("the Organization's and the Agent's lists are read"):
            organization = _list(context).json()["items"]
            agent = _list_agent(context).json()["items"]

        with then("both carry the Share Link's path"):
            assert_that(organization[0], has_entries(path=created["path"]))
            assert_that(agent[0], has_entries(path=created["path"]))

        with then("the stored row holds the token only encrypted"):
            with Session(_delegate(context).engine) as session:
                row = session.exec(select(SharedTranscript)).one()
            assert_that(row.token_encrypted, not_(contains_string(created["token"])))
            assert_that(str(row.model_dump()), not_(contains_string(created["token"])))


def test_restoring_a_revoked_share_reopens_the_same_link_and_is_recorded():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        created = _shared(context)
        transcript_id = created["shared_transcript"]["id"]
        _revoke(context, transcript_id)

        with when("I restore it, then restore it again"):
            first = _restore(context, transcript_id)
            second = _restore(context, transcript_id)

        with then("the same link reads again, and one restoration is recorded"):
            assert_that([first.status_code, second.status_code], equal_to([200, 200]), first.text)
            assert_that(first.json(), has_entries(revoked_at=None))
            assert_that(_read_public(context, created["token"]).status_code, equal_to(status.HTTP_200_OK))
            assert_that(_list(context).json()["items"][0], has_entries(status="LIVE"))
            events = _events(context, "shared_transcript.restored")
            assert_that(events, has_length(1))
            assert_that(events[0].payload, has_entries(actor_display=context.user.email))


def test_a_taken_down_share_shows_as_such_and_cannot_be_restored():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        created = _shared(context)
        admin_token, _ = _platform_admin_token(context)
        _take_down(context, created["path"], admin_token)

        with when("the Owner tries to restore it"):
            response = _restore(context, created["shared_transcript"]["id"])

        with then("it is refused, the link stays down, and the list says it was taken down"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
            assert_that(_read_public(context, created["token"]).status_code, equal_to(status.HTTP_404_NOT_FOUND))
            assert_that(_list(context).json()["items"][0], has_entries(status="TAKEN_DOWN"))
            assert_that(_events(context, "shared_transcript.restored"), has_length(0))


def test_a_deleted_agents_share_cannot_be_restored():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        created = _shared(context)
        _revoke(context, created["shared_transcript"]["id"])
        with Session(_delegate(context).engine) as session:
            agent = session.exec(select(Agent).where(Agent.id == context.agent.id)).one()
            agent.deleted_at = datetime.now(UTC)
            session.add(agent)
            session.commit()

        with when("the Owner tries to restore it"):
            response = _restore(context, created["shared_transcript"]["id"])

        with then("it is refused"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT))
            assert_that(_events(context, "shared_transcript.restored"), has_length(0))


def test_a_sharer_is_told_the_agent_was_deleted_rather_than_that_they_lost_access():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        created, member_token = _members_share(context)
        _revoke(context, created["shared_transcript"]["id"], member_token)
        with Session(_delegate(context).engine) as session:
            agent = session.exec(select(Agent).where(Agent.id == context.agent.id)).one()
            agent.deleted_at = datetime.now(UTC)
            session.add(agent)
            session.commit()

        with when("the Member who shared it tries to restore it"):
            response = _restore(context, created["shared_transcript"]["id"], member_token)

        with then("it is refused because the Agent is gone"):
            assert_that(response.status_code, equal_to(status.HTTP_409_CONFLICT), response.text)
            assert_that(response.json()["detail"], contains_string("Agent was deleted"))


def test_a_sharer_cannot_undo_someone_elses_revocation():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        created, member_token = _members_share(context)
        transcript_id = created["shared_transcript"]["id"]
        _revoke(context, transcript_id)

        with when("the Member who shared it, still an Agent Editor, tries to restore what the Owner revoked"):
            listed = _list(context, member_token).json()["items"]
            refused = _restore(context, transcript_id, member_token)
            restored_by_owner = _restore(context, transcript_id)

        with then("it stays down until the Owner restores it"):
            assert_that(listed[0], has_entries(status="REVOKED", can_restore=False, revoked_by_me=False))
            assert_that(refused.status_code, equal_to(status.HTTP_403_FORBIDDEN), refused.text)
            assert_that(refused.json()["detail"], contains_string("Someone else revoked"))
            assert_that(restored_by_owner.status_code, equal_to(status.HTTP_200_OK), restored_by_owner.text)
            assert_that(_read_public(context, created["token"]).status_code, equal_to(status.HTTP_200_OK))


def test_a_revocation_made_during_a_sharers_restore_is_judged_by_who_made_it():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        created, member_token = _members_share(context)
        transcript_id = created["shared_transcript"]["id"]
        _revoke(context, transcript_id, member_token)
        found_before_the_lock = SharedTranscriptService._changeable

        def owner_restores_and_revokes_meanwhile(service, *args):
            # The sharer's restore has read the row (revoked by them) but not locked it yet.
            transcript = found_before_the_lock(service, *args)
            with Session(_delegate(context).engine) as session:
                row = session.exec(select(SharedTranscript).where(SharedTranscript.id == transcript.id)).one()
                row.revoked_by_user_id = context.user.id
                session.add(row)
                session.commit()
            return transcript

        with when("the Owner revokes it again while the Member's restore is under way"):
            with patch.object(SharedTranscriptService, "_changeable", owner_restores_and_revokes_meanwhile):
                response = _restore(context, transcript_id, member_token)

        with then("the Member's restore is refused, and the link stays down"):
            assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN), response.text)
            assert_that(response.json()["detail"], contains_string("Someone else revoked"))
            assert_that(_read_public(context, created["token"]).status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_restoring_a_live_link_after_losing_access_says_so():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        member_token, member = _member_token(context, OrganizationRole.MEMBER, AGENT_EDITOR_ROLE_ID)
        web_chat_thread_has_messages([("user", "a member's question"), ("agent", "an answer")], user=member)(context)
        created = _shared(context, token=member_token)
        _remove_agent_access(context, member)

        with when("the sharer, without Agent access, restores the live link"):
            response = _restore(context, created["shared_transcript"]["id"], member_token)

        with then("they are told they lost access, not that someone else revoked it"):
            assert_that(response.status_code, equal_to(status.HTTP_403_FORBIDDEN))
            assert_that(response.json()["detail"], contains_string("no longer have access"))


def test_a_sharer_who_lost_access_to_the_agent_can_revoke_but_not_restore():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        member_token, member = _member_token(context, OrganizationRole.MEMBER, AGENT_EDITOR_ROLE_ID)
        web_chat_thread_has_messages([("user", "a member's question"), ("agent", "an answer")], user=member)(context)
        created = _shared(context, token=member_token)
        transcript_id = created["shared_transcript"]["id"]
        _remove_agent_access(context, member)

        with when("they revoke it, list it, and try to restore it"):
            revoked = _revoke(context, transcript_id, member_token)
            listed = _list(context, member_token).json()["items"]
            restored = _restore(context, transcript_id, member_token)

        with then("taking it down works, bringing it back doesn't"):
            assert_that(revoked.status_code, equal_to(status.HTTP_204_NO_CONTENT))
            assert_that(listed[0], has_entries(status="REVOKED", can_restore=False, revoked_by_me=True))
            assert_that(restored.status_code, equal_to(status.HTTP_403_FORBIDDEN))
            assert_that(restored.json()["detail"], contains_string("no longer have access"))
            assert_that(_read_public(context, created["token"]).status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_a_sharer_restores_their_own_revocation():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        created, member_token = _members_share(context)
        transcript_id = created["shared_transcript"]["id"]
        _revoke(context, transcript_id, member_token)

        with when("the Member restores it"):
            response = _restore(context, transcript_id, member_token)

        with then("the link reads again"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            assert_that(
                _list(context, member_token).json()["items"][0], has_entries(status="LIVE", revoked_by_me=False)
            )
            assert_that(_read_public(context, created["token"]).status_code, equal_to(status.HTTP_200_OK))


def test_who_may_restore_follows_who_may_revoke():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        transcript_id = _shared(context)["shared_transcript"]["id"]
        _revoke(context, transcript_id)
        stranger, _ = _member_token(context, OrganizationRole.MEMBER)
        agent_owner, _ = _member_token(context, OrganizationRole.MEMBER, AGENT_OWNER_ROLE_ID)

        with when("a Member without access, then the Agent's Owner, restore it"):
            refused = _restore(context, transcript_id, stranger)
            allowed = _restore(context, transcript_id, agent_owner)

        with then("the Member is told it doesn't exist and the Agent Owner restores it"):
            assert_that([refused.status_code, allowed.status_code], equal_to([404, 200]))


def test_the_list_says_who_may_restore_and_a_deleted_agents_share_reads_as_such():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        owners, member_token = _members_share(context)
        _revoke(context, owners["shared_transcript"]["id"])
        own = _shared(context, token=member_token)
        own_id = own["shared_transcript"]["id"]

        with when("the Member lists their shares after the Owner revoked one and they revoked another"):
            _revoke(context, own_id, member_token)
            listed = {item["id"]: item for item in _list(context, member_token).json()["items"]}

        with then("the Member may restore only the one they revoked; the Owner may restore both"):
            assert_that(
                listed[owners["shared_transcript"]["id"]],
                has_entries(status="REVOKED", can_restore=False, revoked_by_me=False),
            )
            assert_that(listed[own_id], has_entries(status="REVOKED", can_restore=True, revoked_by_me=True))
            assert_that([item["can_restore"] for item in _list(context).json()["items"]], equal_to([True, True]))

        with when("the Agent is deleted"):
            with Session(_delegate(context).engine) as session:
                agent = session.exec(select(Agent).where(Agent.id == context.agent.id)).one()
                agent.deleted_at = datetime.now(UTC)
                session.add(agent)
                session.commit()

        with then("a revoked share of it reads as Agent deleted and can't be restored"):
            items = _list(context).json()["items"]
            assert_that([(i["status"], i["can_restore"]) for i in items], equal_to([("AGENT_DELETED", False)] * 2))


def test_an_agent_owner_who_is_a_member_may_restore_what_an_admin_revoked():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        agent_owner, member = _member_token(context, OrganizationRole.MEMBER, AGENT_OWNER_ROLE_ID)
        web_chat_thread_has_messages([("user", "an owner's question"), ("agent", "an answer")], user=member)(context)
        transcript_id = _shared(context, token=agent_owner)["shared_transcript"]["id"]
        _revoke(context, transcript_id)

        with when("they list their shares, then restore it"):
            listed = _list(context, agent_owner).json()["items"]
            response = _restore(context, transcript_id, agent_owner)

        with then("the list offers what the API allows"):
            assert_that(listed[0], has_entries(status="REVOKED", can_restore=True))
            assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
