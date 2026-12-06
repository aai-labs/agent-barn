"""Shared Transcripts: the lists filter by Live or Revoked and by title, and count both
tabs, so the Shared chats page can page through each without loading the rest."""

from datetime import UTC, datetime

from fastapi import status
from hamcrest import assert_that, contains_exactly, empty, equal_to, has_entries
from sqlmodel import Session, select

from api.domains.agents.models import Agent
from api.tests.core.givenpy import given, then, when
from api.tests.integration.test_shared_transcripts import (
    _AGENT,
    _THREAD,
    _auth,
    _delegate,
    _given,
    _list,
    _revoke,
    _shared,
    web_chat_thread_has_messages,
)


def _titles(response) -> list[str]:
    assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
    return [item["title"] for item in response.json()["items"]]


def _three_shares_one_revoked(context) -> None:
    _shared(context, title="Billing export")
    revoked = _shared(context, title="API keys")
    _shared(context, title="Billing refunds")
    assert_that(_revoke(context, revoked["shared_transcript"]["id"]).status_code, equal_to(204))


def test_the_list_shows_live_or_revoked_links_and_counts_both():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        _three_shares_one_revoked(context)

        with when("the Owner lists the Live links, then the Revoked ones"):
            live = _list(context, status="LIVE")
            revoked = _list(context, status="REVOKED")

        with then("each holds its own, newest first, with both counts and its own total"):
            assert_that(_titles(live), contains_exactly("Billing refunds", "Billing export"))
            assert_that(live.json(), has_entries(total=2, live_count=2, revoked_count=1))
            assert_that(_titles(revoked), contains_exactly("API keys"))
            assert_that(revoked.json(), has_entries(total=1, live_count=2, revoked_count=1))

        with then("without a status the list holds every link, as before"):
            assert_that(_titles(_list(context)), contains_exactly("Billing refunds", "API keys", "Billing export"))


def test_the_list_finds_links_by_title_and_counts_only_those():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        _three_shares_one_revoked(context)

        with when("the Owner searches for “BILLING”"):
            live = _list(context, status="LIVE", q="  BILLING ")
            revoked = _list(context, status="REVOKED", q="billing")

        with then("only titles holding it are listed and counted, ignoring case"):
            assert_that(_titles(live), contains_exactly("Billing refunds", "Billing export"))
            assert_that(live.json(), has_entries(live_count=2, revoked_count=0))
            assert_that(_titles(revoked), empty())

        with then("a search with nothing in it lists everything"):
            assert_that(
                _titles(_list(context, status="LIVE", q="   ")), contains_exactly("Billing refunds", "Billing export")
            )

        with then("a search is matched literally, never as a pattern"):
            assert_that(_titles(_list(context, q="%")), empty())


def test_a_deleted_agents_links_are_no_longer_live():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        _shared(context, title="Billing export")
        with Session(_delegate(context).engine) as session:
            agent = session.exec(select(Agent).where(Agent.id == context.agent.id)).one()
            agent.deleted_at = datetime.now(UTC)
            session.add(agent)
            session.commit()

        with when("the Owner lists the Live links, then the Revoked ones"):
            live = _list(context, status="LIVE")
            revoked = _list(context, status="REVOKED")

        with then("the link is with the revoked ones, read as its Agent deleted"):
            assert_that(_titles(live), empty())
            assert_that(revoked.json()["items"][0], has_entries(title="Billing export", status="AGENT_DELETED"))


def test_an_agents_list_filters_the_same_way():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        _three_shares_one_revoked(context)

        with when("the Agent Owner lists the Agent's Live links about billing"):
            response = context.client.get(
                _AGENT.format(organization_id=context.organization.id, agent_id=context.agent.id)
                + "/shared-transcripts",
                headers=_auth(context.access_token),
                params={"status": "LIVE", "q": "refunds"},
            )

        with then("only that one is listed, with the Agent's counts"):
            assert_that(_titles(response), contains_exactly("Billing refunds"))
            assert_that(response.json(), has_entries(live_count=1, revoked_count=0))
