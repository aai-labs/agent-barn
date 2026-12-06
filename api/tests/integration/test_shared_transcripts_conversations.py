"""Shared Transcripts from the Conversations tab: a channel, direct message or thread,
shared by the Agent's Owners only, with every sender but the Agent anonymized."""

from datetime import UTC, datetime, timedelta
from uuid import uuid7

from fastapi import status
from hamcrest import (
    assert_that,
    contains_exactly,
    contains_string,
    equal_to,
    has_entries,
    not_,
)
from sqlmodel import Session

from api.domains.communications.models import CommunicationConnection
from api.domains.conversations.models import AgentChatMessage, ConversationType, MessageDirection
from api.domains.conversations.repository import ConversationRepository
from api.domains.rbac.catalog import AGENT_EDITOR_ROLE_ID, AGENT_OWNER_ROLE_ID, AGENT_VIEWER_ROLE_ID
from api.domains.shared_transcripts.models import SharedTranscript, SharedTranscriptSourceKind
from api.domains.users.organization_users.models import OrganizationRole
from api.tests.core.givenpy import given, then, when
from api.tests.integration.test_shared_transcripts import (
    _AGENT,
    _auth,
    _delegate,
    _given,
    _member_token,
    _read_public,
    _web_connection,
    web_chat_thread_has_messages,
)
from api.tests.steps.agent import there_is_an_agent

_ROOT_AT = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)
_CHANNEL = "C0SUPPORT"


def _connection(context, platform_key: str = "slack", agent_id=None) -> CommunicationConnection:
    connection = CommunicationConnection(
        organization_id=context.organization.id,
        agent_id=agent_id or context.agent.id,
        platform_key=platform_key,
        display_name=f"Test {platform_key}",
        credentials_encrypted="test-credentials",
    )
    _delegate(context).save(connection)
    return connection


def _message(
    context,
    connection: CommunicationConnection,
    content: str,
    at: datetime,
    *,
    sender: str | None = None,
    thread_id: str | None = None,
    channel_id: str = _CHANNEL,
    conversation_type: ConversationType = ConversationType.CHANNEL,
) -> AgentChatMessage:
    """``sender`` None is the Agent; otherwise a person's display name (their id is derived from it)."""
    message = AgentChatMessage(
        id=uuid7(),
        agent_id=context.agent.id,
        connection_id=connection.id,
        openclaw_msg_id=f"msg-{uuid7()}",
        session_key=f"agent:main:{connection.platform_key}:channel:{channel_id.lower()}",
        channel_id=channel_id,
        channel_name="support-escalations",
        thread_id=thread_id,
        direction=MessageDirection.OUTBOUND if sender is None else MessageDirection.INBOUND,
        conversation_type=conversation_type,
        sender_id=None if sender is None else f"U-{sender.upper()}",
        sender_name=sender,
        content=content,
        occurred_at=at,
    )
    context.injector.get(ConversationRepository).upsert_messages([message])
    return message


def a_slack_channel_with_a_thread():
    """Two top-level messages; the first starts a thread with three replies.

    The thread's replies carry the root's provider timestamp as their thread id, the way
    Slack does, which is how the Conversations tab finds the root.
    """

    def step(context):
        connection = _connection(context)
        thread_id = f"{_ROOT_AT.timestamp():.6f}"
        context.connection = connection
        context.root = _message(context, connection, "Billing export is failing", _ROOT_AT, sender="Alice")
        context.replies = [
            _message(context, connection, "Which account?", _ROOT_AT + timedelta(minutes=1), thread_id=thread_id),
            _message(
                context,
                connection,
                "Acme, since Monday",
                _ROOT_AT + timedelta(minutes=2),
                sender="Bob",
                thread_id=thread_id,
            ),
            _message(
                context,
                connection,
                "Same for Globex",
                _ROOT_AT + timedelta(minutes=3),
                sender="Alice",
                thread_id=thread_id,
            ),
        ]
        context.later = _message(context, connection, "Deploy is done", _ROOT_AT + timedelta(hours=1), sender="Carol")

    return step


def _source(context, *, thread: bool = True, **overrides) -> dict:
    source = {
        "kind": "CONVERSATION",
        "connection_id": str(context.connection.id),
        "channel_id": _CHANNEL,
    }
    if thread:
        source["thread_root_id"] = str(context.root.id)
    return {**source, **overrides}


def _share(context, token: str | None = None, *, thread: bool = True, source: dict | None = None, **body):
    return context.client.post(
        _AGENT.format(organization_id=context.organization.id, agent_id=context.agent.id) + "/shared-transcripts",
        headers=_auth(token or context.access_token),
        json={"source": source or _source(context, thread=thread), **body},
    )


def _preview(context, token: str | None = None, *, thread: bool = True, **params):
    query = {"connection_id": str(context.connection.id), "channel_id": _CHANNEL}
    if thread:
        query["thread_root_id"] = str(context.root.id)
    return context.client.get(
        _AGENT.format(organization_id=context.organization.id, agent_id=context.agent.id)
        + "/shared-transcripts/conversation-preview",
        params={**query, **params},
        headers=_auth(token or context.access_token),
    )


def test_sharing_a_thread_publishes_it_with_every_person_anonymized():
    with given([*_given(), a_slack_channel_with_a_thread()]) as context:
        with when("the Owner shares the thread"):
            response = _share(context)

        with then("the snapshot holds the root and its replies, from Slack"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED), response.text)
            created = response.json()
            assert_that(
                created["shared_transcript"],
                has_entries(title="Conversation with Helpful Agent", platform_key="slack", message_count=4),
            )
            with Session(_delegate(context).engine) as session:
                stored = session.get(SharedTranscript, created["shared_transcript"]["id"])
                assert stored is not None
                assert_that(stored.source_kind, equal_to(SharedTranscriptSourceKind.CONVERSATION_THREAD))
                assert_that(stored.source_thread_id, equal_to(str(context.root.id)))

        with then("the public page numbers people and never names them or the channel"):
            public = _read_public(context, created["token"])
            assert_that(public.status_code, equal_to(status.HTTP_200_OK))
            body = public.json()
            assert_that(
                [(message["sender_label"], message["content"]) for message in body["messages"]],
                contains_exactly(
                    ("User 1", "Billing export is failing"),
                    ("Helpful Agent", "Which account?"),
                    ("User 2", "Acme, since Monday"),
                    ("User 1", "Same for Globex"),
                ),
            )
            assert_that(public.text, not_(contains_string("Alice")))
            assert_that(public.text, not_(contains_string("U-BOB")))
            assert_that(public.text, not_(contains_string("support-escalations")))
            assert_that(public.text, not_(contains_string(_CHANNEL)))
            assert_that([message["thread"] for message in body["messages"]], contains_exactly(1, 1, 1, 1))

        with when("a message in the thread is edited afterwards"):
            edited = context.replies[1].model_copy(update={"content": "edited later"})
            context.injector.get(ConversationRepository).upsert_messages([edited])

        with then("the Shared Transcript does not change"):
            again = _read_public(context, created["token"]).json()
            assert_that(again["messages"][2]["content"], equal_to("Acme, since Monday"))


def a_later_thread_whose_root_carries_its_own_thread_id():
    """A third thread the way staging's Slack data stores most threads: the root carries
    its own provider timestamp as its thread id. A late reply to the first thread comes
    after it in time but belongs under the first thread."""

    def step(context):
        release_at = _ROOT_AT + timedelta(hours=2)
        release_thread = f"{release_at.timestamp():.6f}"
        _message(
            context, context.connection, "Release notes are out", release_at, sender="Dan", thread_id=release_thread
        )
        _message(context, context.connection, "Thanks!", release_at + timedelta(minutes=5), thread_id=release_thread)
        _message(
            context,
            context.connection,
            "Fixed for both now",
            _ROOT_AT + timedelta(hours=3),
            thread_id=f"{_ROOT_AT.timestamp():.6f}",
        )

    return step


def test_sharing_a_channel_holds_each_thread_with_its_replies():
    with given([*_given(), a_slack_channel_with_a_thread(), a_later_thread_whose_root_carries_its_own_thread_id()]) as (
        context
    ):
        with when("the Owner previews and shares the whole channel"):
            preview = _preview(context, thread=False)
            response = _share(context, thread=False)

        with then("each thread follows its root, in the order the Conversations tab shows them"):
            assert_that(preview.status_code, equal_to(status.HTTP_200_OK), preview.text)
            assert_that(
                [message["content"] for message in preview.json()["messages"]],
                contains_exactly(
                    "Billing export is failing",
                    "Which account?",
                    "Acme, since Monday",
                    "Same for Globex",
                    "Fixed for both now",
                    "Deploy is done",
                    "Release notes are out",
                    "Thanks!",
                ),
            )
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED), response.text)
            body = _read_public(context, response.json()["token"]).json()
            assert_that(
                [message["sender_label"] for message in body["messages"]],
                contains_exactly(
                    "User 1",
                    "Helpful Agent",
                    "User 2",
                    "User 1",
                    "Helpful Agent",
                    "User 3",
                    "User 4",
                    "Helpful Agent",
                ),
            )

        with then("the preview tells the sharer which thread each message is in, by its root"):
            roots = [message["thread_root_id"] for message in preview.json()["messages"]]
            root = str(context.root.id)
            assert_that(roots[:5], contains_exactly(root, root, root, root, root))
            assert_that(roots[5], equal_to(None))
            assert_that(roots[6], equal_to(roots[7]))
            assert_that(roots[6], not_(equal_to(None)))

        with then("the page can show which thread each message is in; a lone message is in none"):
            assert_that(
                [message["thread"] for message in body["messages"]],
                contains_exactly(1, 1, 1, 1, 1, None, 2, 2),
            )


def test_the_preview_shows_the_sharer_who_each_participant_is():
    with given([*_given(), a_slack_channel_with_a_thread()]) as context:
        with when("the Owner previews the thread"):
            response = _preview(context)

        with then("each message carries its participant number and the sender's name"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
            preview = response.json()
            assert_that(
                [(m["sender_label"], m["participant"], m["sender_name"], m["from_agent"]) for m in preview["messages"]],
                contains_exactly(
                    ("User 1", 1, "Alice", False),
                    ("Helpful Agent", None, None, True),
                    ("User 2", 2, "Bob", False),
                    ("User 1", 1, "Alice", False),
                ),
            )
            assert_that(preview["own_name"], equal_to(None))


def test_a_shared_range_numbers_its_own_participants_from_one():
    with given([*_given(), a_slack_channel_with_a_thread()]) as context:
        with when("the Owner shares from Bob's reply on, leaving out Alice's"):
            response = _share(
                context,
                first_message_id=str(context.replies[1].id),
                last_message_id=str(context.replies[2].id),
                excluded_message_ids=[str(context.replies[2].id)],
            )

        with then("Bob is the first participant in this share"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED), response.text)
            body = _read_public(context, response.json()["token"]).json()
            assert_that(
                [(m["sender_label"], m["content"]) for m in body["messages"]],
                contains_exactly(("User 1", "Acme, since Monday")),
            )


def test_a_direct_message_is_shared_like_a_channel():
    def a_telegram_direct_message(context):
        context.connection = _connection(context, platform_key="telegram")
        for index, (sender, text) in enumerate([("Dana", "Can you reset my password?"), (None, "Done.")]):
            _message(
                context,
                context.connection,
                text,
                _ROOT_AT + timedelta(minutes=index),
                sender=sender,
                conversation_type=ConversationType.DM,
            )

    with given([*_given(), a_telegram_direct_message]) as context:
        with when("the Owner shares the direct message"):
            response = _share(context, thread=False)

        with then("it is anonymized and badged as Telegram"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED), response.text)
            body = _read_public(context, response.json()["token"]).json()
            assert_that(body["platform_key"], equal_to("telegram"))
            assert_that(
                [(m["sender_label"], m["content"]) for m in body["messages"]],
                contains_exactly(("User 1", "Can you reset my password?"), ("Helpful Agent", "Done.")),
            )


def test_an_email_conversation_cannot_be_shared():
    def an_email_thread(context):
        context.connection = _connection(context, platform_key="email")
        for index, (sender, text) in enumerate(
            [("dana@acme.com", "On Monday, jane@globex.com wrote:\n> call me on +1 415 555 1234"), (None, "Done.")]
        ):
            _message(context, context.connection, text, _ROOT_AT + timedelta(minutes=index), sender=sender)

    with given([*_given(), an_email_thread]) as context:
        with when("the Owner previews and shares the email conversation"):
            preview = _preview(context, thread=False)
            shared = _share(context, thread=False)

        with then("both are refused, since quoted replies and signatures can't be anonymized"):
            for response in (preview, shared):
                assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST), response.text)
                assert_that(response.json()["detail"], contains_string("Email conversations can't be shared"))


def test_only_the_agents_owners_may_share_a_conversation():
    with given([*_given(), a_slack_channel_with_a_thread()]) as context:
        editor, _ = _member_token(context, OrganizationRole.MEMBER, AGENT_EDITOR_ROLE_ID)
        viewer, _ = _member_token(context, OrganizationRole.MEMBER, AGENT_VIEWER_ROLE_ID)
        stranger, _ = _member_token(context, OrganizationRole.MEMBER)
        agent_owner, _ = _member_token(context, OrganizationRole.MEMBER, AGENT_OWNER_ROLE_ID)
        admin, _ = _member_token(context, OrganizationRole.ADMIN)

        with then("an Agent Editor or Viewer is refused, and someone without access can't see the Agent"):
            for token in (editor, viewer):
                assert_that(_preview(context, token).status_code, equal_to(status.HTTP_403_FORBIDDEN))
                assert_that(_share(context, token).status_code, equal_to(status.HTTP_403_FORBIDDEN))
            assert_that(_preview(context, stranger).status_code, equal_to(status.HTTP_404_NOT_FOUND))
            assert_that(_share(context, stranger).status_code, equal_to(status.HTTP_404_NOT_FOUND))

        with then("the Agent's Owner and an Organization Admin may share it"):
            for token in (agent_owner, admin):
                assert_that(_preview(context, token).status_code, equal_to(status.HTTP_200_OK))
                assert_that(_share(context, token).status_code, equal_to(status.HTTP_201_CREATED))


def test_a_conversation_never_shows_the_sharers_name():
    with given([*_given(), a_slack_channel_with_a_thread()]) as context:
        with when("the Owner asks to show their name"):
            response = _share(context, show_own_name=True)

        with then("it is refused"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(response.json()["detail"], contains_string("always anonymized"))


def test_a_location_outside_the_agents_conversations_is_not_found():
    with given(
        [
            *_given(),
            a_slack_channel_with_a_thread(),
            web_chat_thread_has_messages([("user", "hi"), ("agent", "hello")]),
        ]
    ) as context:
        web = _web_connection(context)
        first_agent = context.agent
        there_is_an_agent(name="Other Agent")(context)
        other_agents_connection = _connection(context, agent_id=context.agent.id)
        context.agent = first_agent

        with then(
            "the Web Chat Connection, another Agent's Connection, an unknown thread and an empty channel are 404"
        ):
            for source in (
                _source(context, thread=False, connection_id=str(web.id), channel_id=str(context.user.id)),
                _source(context, thread=False, connection_id=str(other_agents_connection.id)),
                _source(context, thread_root_id=str(context.replies[0].id)),
                _source(context, thread=False, channel_id="C0EMPTY"),
            ):
                response = _share(context, source=source)
                assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND), str(source))
                assert_that(response.json()["detail"], equal_to("Conversation not found"))


def test_a_shared_conversation_turns_mentions_into_names_without_ids():
    with given([*_given()]) as context:
        with when("people mention the Agent and each other in Slack markup, and the Owner shares the channel"):
            context.connection = _connection(context)
            at = _ROOT_AT
            _message(context, context.connection, "<@U0BOT> can you check <@U0PERSON|dana>'s PR?", at, sender="Alice")
            _message(context, context.connection, "Looking now, <@U0PERSON>.", at + timedelta(minutes=1))
            _message(context, context.connection, "<@U0BOT> thanks", at + timedelta(minutes=2), sender="Bob")
            preview = _preview(context, thread=False)
            response = _share(context, thread=False)

        with then("the Agent's mention reads as its name, anyone else's as @someone, in the preview and the share"):
            expected = contains_exactly(
                "@Helpful Agent can you check @someone's PR?",
                "Looking now, @someone.",
                "@Helpful Agent thanks",
            )
            assert_that([message["content"] for message in preview.json()["messages"]], expected)
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED), response.text)
            public = _read_public(context, response.json()["token"])
            assert_that([message["content"] for message in public.json()["messages"]], expected)
            assert_that(public.text, not_(contains_string("U0PERSON")))
            assert_that(public.text, not_(contains_string("dana")))


def test_a_reply_that_arrives_after_the_preview_is_never_published():
    with given([*_given(), a_slack_channel_with_a_thread()]) as context:
        previewed = [message["id"] for message in _preview(context, thread=False).json()["messages"]]

        with when("someone replies in the first thread before the Owner creates the link"):
            _message(
                context,
                context.connection,
                "SECRET: card 4242",
                _ROOT_AT + timedelta(minutes=4),
                sender="Bob",
                thread_id=f"{_ROOT_AT.timestamp():.6f}",
            )
            response = _share(
                context,
                thread=False,
                first_message_id=previewed[0],
                last_message_id=previewed[-1],
                included_message_ids=previewed,
            )

        with then("the share is refused, so nothing unseen goes out"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(response.json()["detail"], contains_string("Reopen the preview"))


def test_the_included_ids_must_be_what_the_range_holds():
    with given([*_given(), a_slack_channel_with_a_thread()]) as context:
        previewed = [message["id"] for message in _preview(context, thread=False).json()["messages"]]

        with when("the Owner shares with the included ids matching the range minus one left out"):
            response = _share(
                context,
                thread=False,
                first_message_id=previewed[0],
                last_message_id=previewed[-1],
                excluded_message_ids=[previewed[1]],
                included_message_ids=[previewed[0], *previewed[2:]],
            )

        with then("it is shared"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED), response.text)
            assert_that(response.json()["shared_transcript"]["message_count"], equal_to(len(previewed) - 1))


def test_a_conversation_without_a_title_is_named_after_the_agent_not_a_message():
    with given([*_given(), a_slack_channel_with_a_thread()]) as context:
        with when("the Owner shares the thread without a title"):
            response = _share(context)

        with then("the title names the Agent and quotes no one"):
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED), response.text)
            assert_that(response.json()["shared_transcript"]["title"], equal_to("Conversation with Helpful Agent"))


def test_a_shared_conversation_publishes_no_email_address_or_known_secret():
    with given([*_given()]) as context:
        with when("someone posts an address in Slack markup and a token, and the Owner shares the channel"):
            context.connection = _connection(context)
            token = "xoxb-" + "1234567890-A1b2C3d4E5f6G7h8"
            _message(
                context, context.connection, "Reach me at <mailto:dana@acme.io|dana@acme.io>", _ROOT_AT, sender="Dana"
            )
            _message(context, context.connection, f"Use {token}", _ROOT_AT + timedelta(minutes=1), sender="Dana")
            preview = _preview(context, thread=False)
            response = _share(context, thread=False)

        with then("the preview and the page show placeholders"):
            expected = contains_exactly("Reach me at [email]", "Use [secret]")
            assert_that([message["content"] for message in preview.json()["messages"]], expected)
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED), response.text)
            public = _read_public(context, response.json()["token"])
            assert_that([message["content"] for message in public.json()["messages"]], expected)
            assert_that(public.text, not_(contains_string("acme.io")))
            assert_that(public.text, not_(contains_string(token)))
