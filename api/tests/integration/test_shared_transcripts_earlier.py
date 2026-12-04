"""Shared Transcripts: the share dialog's preview lists the live links already shared from
the same place, so the sharer can copy one again instead of making another."""

from fastapi import status
from hamcrest import assert_that, contains_exactly, empty, equal_to, has_entries

from api.domains.rbac.catalog import AGENT_EDITOR_ROLE_ID
from api.domains.users.organization_users.models import OrganizationRole
from api.tests.core.givenpy import given, then, when
from api.tests.integration.test_shared_transcripts import (
    _THREAD,
    _given,
    _member_token,
    _preview,
    _revoke,
    _shared,
    web_chat_thread_has_messages,
)
from api.tests.integration.test_shared_transcripts_conversations import (
    _ROOT_AT,
    _connection,
    _message,
    _source,
    a_slack_channel_with_a_thread,
)
from api.tests.integration.test_shared_transcripts_conversations import (
    _preview as _conversation_preview,
)
from api.tests.integration.test_shared_transcripts_conversations import (
    _share as _share_conversation,
)


def _titles(preview) -> list[str]:
    assert_that(preview.status_code, equal_to(status.HTTP_200_OK), preview.text)
    return [share["title"] for share in preview.json()["shares"]]


def test_a_web_chat_preview_lists_my_live_links_from_that_thread_newest_first():
    with given(
        [*_given(), web_chat_thread_has_messages(_THREAD), web_chat_thread_has_messages(_THREAD, thread_id="other")]
    ) as context:
        first = _shared(context, title="First")
        revoked = _shared(context, title="Revoked")
        latest = _shared(context, title="Latest")
        _shared(context, title="Other thread", thread_id="other")
        editor_token, editor = _member_token(context, OrganizationRole.MEMBER, AGENT_EDITOR_ROLE_ID)
        web_chat_thread_has_messages(_THREAD, user=editor)(context)
        _shared(context, token=editor_token, title="Someone else's")
        assert_that(_revoke(context, revoked["shared_transcript"]["id"]).status_code, equal_to(204))

        with when("I preview the main thread again"):
            preview = _preview(context)

        with then("it lists my live links from it, each with its path"):
            assert_that(_titles(preview), contains_exactly("Latest", "First"))
            assert_that(
                preview.json()["shares"][0],
                has_entries(path=latest["path"], message_count=2, status="LIVE", shared_by_me=True),
            )
            assert_that(preview.json()["shares"][1], has_entries(path=first["path"]))

        with then("another thread lists only its own"):
            assert_that(_titles(_preview(context, thread_id="other")), contains_exactly("Other thread"))


def test_a_conversation_preview_lists_the_live_links_of_that_place():
    with given([*_given(), a_slack_channel_with_a_thread()]) as context:
        for title, thread in (("Channel", False), ("Thread", True)):
            response = _share_conversation(context, thread=thread, title=title)
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED), response.text)

        with when("the Owner previews the channel, the shared thread and a message outside it"):
            channel = _conversation_preview(context, thread=False)
            thread = _conversation_preview(context)
            other = _conversation_preview(context, thread_root_id=str(context.later.id))

        with then("the channel lists every link from it, its threads' included"):
            assert_that(_titles(channel), contains_exactly("Thread", "Channel"))

        with then("a thread lists only its own links"):
            assert_that(_titles(thread), contains_exactly("Thread"))
            assert_that(_titles(other), empty())


def test_a_conversation_preview_lists_only_its_own_connections_links():
    with given([*_given(), a_slack_channel_with_a_thread()]) as context:
        other = _connection(context, "discord")
        _message(context, other, "Same channel id, another Connection", _ROOT_AT, sender="Dana")
        source = _source(context, thread=False, connection_id=str(other.id))
        response = _share_conversation(context, source=source, title="Other Connection")
        assert_that(response.status_code, equal_to(status.HTTP_201_CREATED), response.text)
        response = _share_conversation(context, thread=False, title="This Connection")
        assert_that(response.status_code, equal_to(status.HTTP_201_CREATED), response.text)

        with when("the Owner previews the channel on the first Connection"):
            preview = _conversation_preview(context, thread=False)

        with then("only that Connection's link is listed, though the other has the same channel id"):
            assert_that(_titles(preview), contains_exactly("This Connection"))
