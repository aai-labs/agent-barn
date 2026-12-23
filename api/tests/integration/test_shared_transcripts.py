"""Shared Transcripts: sharing a Web Chat thread and reading it through its Share Link."""

import json
import re
from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import UUID, uuid7

from fastapi import status
from hamcrest import (
    assert_that,
    contains_exactly,
    contains_string,
    equal_to,
    has_entries,
    has_length,
    is_,
    not_,
)
from sqlmodel import Session, col, select

from api.domains.agents.models import Agent
from api.domains.communications.models import CommunicationConnection
from api.domains.conversations.models import AgentChatMessage, ConversationType, MessageDirection
from api.domains.events.models import OutboxMessage
from api.domains.rbac.catalog import AGENT_EDITOR_ROLE_ID, AGENT_VIEWER_ROLE_ID
from api.domains.shared_transcripts.models import SharedTranscript
from api.domains.shared_transcripts.rate_limit import TOTAL_BURST
from api.domains.users.models import User
from api.domains.users.organization_users.models import OrganizationRole
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.tests.core.givenpy import given, then, when
from api.tests.core.modules import create_test_client, prepare_api_server, prepare_injector, set_env_variable
from api.tests.steps.agent import (
    TEST_ENCRYPTION_KEY,
    MockK8sModule,
    MockLiteLLMModule,
    there_is_agent_access,
    there_is_an_agent,
    use_org_for_auth,
)
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.organization import there_is_an_organization_with_user_and_access_token
from api.tests.steps.user import there_is_a_user, there_is_an_access_token_for_user

_AGENT = "/api/v1/organizations/{organization_id}/agents/{agent_id}"
_ORG = "/api/v1/organizations/{organization_id}"
_PUBLIC = "/api/v1/public/shared-transcripts/{token}"
_ENV = {
    "AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY,
    "LITELLM_BASE_URL": "http://litellm:4000",
    "LITELLM_SECRET_NAME": "litellm",
    "AGENT_DEFAULT_MODEL": "litellm/openrouter/gpt-5-mini",
    "AGENT_LITELLM_BASE_URL": "http://litellm:4000",
}


def _given() -> list:
    return [
        set_env_variable(_ENV),
        prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
        prepare_api_server(),
        create_test_client(),
        database_repo_is_ready(),
        database_is_clean(),
        there_is_an_organization_with_user_and_access_token(),
        use_org_for_auth(),
        there_is_an_agent(name="Helpful Agent"),
    ]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _delegate(context) -> PostgresRepositoryDelegate:
    return context.injector.get(PostgresRepositoryDelegate)


def _web_connection(context) -> CommunicationConnection:
    """The Agent's Web Chat Connection, created the way the first sent message creates it."""
    with Session(_delegate(context).engine) as session:
        existing = session.exec(
            select(CommunicationConnection).where(
                CommunicationConnection.agent_id == context.agent.id,
                CommunicationConnection.platform_key == "web",
            )
        ).one_or_none()
    if existing is not None:
        return existing
    response = context.client.post(
        _AGENT.format(organization_id=context.organization.id, agent_id=context.agent.id) + "/web-chat/messages",
        headers=_auth(context.access_token),
        json={"text": "first", "thread_id": "warm-up"},
    )
    assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))
    return _web_connection(context)


def web_chat_thread_has_messages(texts: list[tuple[str, str]], *, thread_id: str = "main", user=None):
    """Store messages in a user's Web Chat thread. Each entry is (``"user"`` or ``"agent"``, text)."""

    def step(context):
        owner = user or context.user
        connection = _web_connection(context)
        start = datetime.now(UTC) - timedelta(hours=1)
        with Session(_delegate(context).engine) as session:
            for index, (who, text) in enumerate(texts):
                session.add(
                    AgentChatMessage(
                        id=uuid7(),
                        agent_id=context.agent.id,
                        connection_id=connection.id,
                        openclaw_msg_id=f"msg-{uuid7()}",
                        session_key=f"web:{owner.id}:{thread_id}",
                        channel_id=str(owner.id),
                        thread_id=thread_id,
                        direction=MessageDirection.OUTBOUND if who == "agent" else MessageDirection.INBOUND,
                        conversation_type=ConversationType.DM,
                        sender_id=None if who == "agent" else str(owner.id),
                        sender_name=None if who == "agent" else owner.email,
                        content=text,
                        occurred_at=start + timedelta(seconds=index),
                    )
                )
            session.commit()

    return step


def _member_token(context, role: OrganizationRole, agent_role=None) -> tuple[str, User]:
    """A second Member's access token, leaving the scenario's own user in place."""
    saved = (context.user, context.organization_user, context.access_token, context.current_user_context)
    member_id = uuid7()
    there_is_a_user(
        id=member_id, email=f"member-{member_id}@example.com", role=role, organization_id=context.organization.id
    )(context)
    there_is_an_access_token_for_user(member_id)(context)
    if agent_role is not None:
        there_is_agent_access(access_role_id=agent_role)(context)
    token, member = context.access_token, context.user
    context.user, context.organization_user, context.access_token, context.current_user_context = saved
    return token, member


def _share(context, token: str | None = None, thread_id: str = "main", title: str | None = None, **selection):
    body: dict = {"source": {"kind": "WEB_CHAT_THREAD", "thread_id": thread_id}, **selection}
    if title is not None:
        body["title"] = title
    return context.client.post(
        _AGENT.format(organization_id=context.organization.id, agent_id=context.agent.id) + "/shared-transcripts",
        headers=_auth(token or context.access_token),
        json=body,
    )


def _shared(context, **kwargs) -> dict:
    response = _share(context, **kwargs)
    assert_that(response.status_code, equal_to(status.HTTP_201_CREATED), response.text)
    return response.json()


def _preview(context, token: str | None = None, thread_id: str = "main"):
    return context.client.get(
        _AGENT.format(organization_id=context.organization.id, agent_id=context.agent.id)
        + f"/shared-transcripts/preview?thread_id={thread_id}",
        headers=_auth(token or context.access_token),
    )


def _rename(context, transcript_id: str, title: str, token: str | None = None):
    return context.client.patch(
        _ORG.format(organization_id=context.organization.id) + f"/shared-transcripts/{transcript_id}",
        headers=_auth(token or context.access_token),
        json={"title": title},
    )


def _set_full_name(context, full_name: str | None) -> None:
    with Session(_delegate(context).engine) as session:
        user = session.get(User, context.user.id)
        assert user is not None
        user.full_name = full_name
        session.add(user)
        session.commit()


def _read_public(context, token: str):
    return context.client.get(_PUBLIC.format(token=token))


def _revoke(context, transcript_id: str, token: str | None = None, organization_id=None):
    return context.client.delete(
        _ORG.format(organization_id=organization_id or context.organization.id)
        + f"/shared-transcripts/{transcript_id}",
        headers=_auth(token or context.access_token),
    )


_THREAD = [("user", "How do I rotate my API key?"), ("agent", "Open **Settings**, then API keys.")]


def test_sharing_a_web_chat_thread_publishes_its_messages_under_a_share_link():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        with when("I share my main Web Chat thread"):
            created = _shared(context)

        with then("I get a Share Link path and a record of what was shared"):
            assert_that(created["path"], equal_to(f"/s/{created['token']}"))
            assert_that(
                created["shared_transcript"],
                has_entries(title="How do I rotate my API key?", platform_key="web", message_count=2, revoked_at=None),
            )

        with then("anyone can read it without signing in, with the sender anonymized"):
            response = _read_public(context, created["token"])
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            body = response.json()
            assert_that(
                body,
                has_entries(title="How do I rotate my API key?", agent_name="Helpful Agent", platform_key="web"),
            )
            assert_that(
                body["messages"],
                contains_exactly(
                    has_entries(from_agent=False, sender_label="User 1", content=_THREAD[0][1]),
                    has_entries(from_agent=True, sender_label="Helpful Agent", content=_THREAD[1][1]),
                ),
            )

        with then("the public read carries no Organization, channel or sharer"):
            text = response.text
            assert_that(text, not_(contains_string(context.user.email)))
            assert_that(text, not_(contains_string(str(context.user.id))))
            assert_that(text, not_(contains_string(context.organization.name)))
            assert_that(response.headers["cache-control"], equal_to("no-store"))
            assert_that(response.headers["x-robots-tag"], contains_string("noindex"))


def test_a_chosen_title_replaces_the_default():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        with when("I share with a title"):
            created = _shared(context, title="  Rotating keys  ")
        with then("the title is the one I chose, trimmed"):
            assert_that(_read_public(context, created["token"]).json()["title"], equal_to("Rotating keys"))


def test_a_shared_transcript_does_not_change_when_its_source_does():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        created = _shared(context)

        with when("the source messages are edited, deleted and added to"):
            with Session(_delegate(context).engine) as session:
                messages = session.exec(
                    select(AgentChatMessage).where(col(AgentChatMessage.agent_id) == context.agent.id)
                ).all()
                for message in messages:
                    if message.content == _THREAD[0][1]:
                        message.content = "edited"
                        session.add(message)
                    elif message.content == _THREAD[1][1]:
                        session.delete(message)
                session.commit()
            web_chat_thread_has_messages([("user", "a later message")])(context)

        with then("the Share Link still shows exactly what was shared"):
            messages = _read_public(context, created["token"]).json()["messages"]
            assert_that([m["content"] for m in messages], equal_to([_THREAD[0][1], _THREAD[1][1]]))


def test_unknown_revoked_and_malformed_links_read_the_same():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        created = _shared(context)
        assert_that(
            _revoke(context, created["shared_transcript"]["id"]).status_code, equal_to(status.HTTP_204_NO_CONTENT)
        )

        with when("I read a revoked, an unknown and a malformed link"):
            responses = [
                _read_public(context, created["token"]),
                _read_public(context, "A" * 43),
                _read_public(context, "not-a-token"),
            ]

        with then("each is the same not-found response"):
            assert_that({r.status_code for r in responses}, equal_to({status.HTTP_404_NOT_FOUND}))
            assert_that({r.text for r in responses}, has_length(1))


def test_revoking_twice_is_recorded_once():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        created = _shared(context)
        transcript_id = created["shared_transcript"]["id"]

        with when("I revoke it twice"):
            first = _revoke(context, transcript_id)
            second = _revoke(context, transcript_id)

        with then("both succeed and only one revocation is recorded"):
            assert_that([first.status_code, second.status_code], equal_to([204, 204]))
            assert_that(_events(context, "shared_transcript.revoked"), has_length(1))


def test_sharing_and_revoking_stage_security_audit_events_without_message_content():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        created = _shared(context)
        _revoke(context, created["shared_transcript"]["id"])

        with then("each staged event names the Agent and the Shared Transcript, but no message text"):
            for name in ("shared_transcript.created", "shared_transcript.revoked"):
                events = _events(context, name)
                assert_that(events, has_length(1))
                assert_that(
                    events[0].payload,
                    has_entries(
                        agent_id=str(context.agent.id),
                        shared_transcript_id=created["shared_transcript"]["id"],
                        message_count=2,
                        actor_display=context.user.email,
                    ),
                )
                assert_that(str(events[0].payload), not_(contains_string(_THREAD[1][1])))


def test_the_page_names_the_share_in_its_card_and_carries_the_transcript_as_data():
    thread = [("user", "Is </script><script>alert(1)</script> safe & sound?"), ("agent", "Yes.")]
    with given([*_given(), web_chat_thread_has_messages(thread)]) as context:
        created = _shared(context, title='Pricing "Q3" <b>')

        with when("the link's page is read as a link preview would, behind the web server"):
            response = context.client.get(
                _PUBLIC.format(token=created["token"]) + "/page",
                headers={"x-forwarded-host": "barn.example", "x-forwarded-proto": "https"},
            )

        with then("it is a page that names the share and the Agent, never a message"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
            assert_that(response.headers["content-type"], contains_string("text/html"))
            head = response.text.split("</head>")[0]
            assert_that(head, contains_string("<title>Pricing &quot;Q3&quot; &lt;b&gt; · Agent Barn</title>"))
            assert_that(head, contains_string('property="og:title" content="Pricing &quot;Q3&quot; &lt;b&gt;"'))
            assert_that(head, contains_string(f"A conversation with {context.agent.name}, shared from Agent Barn."))
            assert_that(head, contains_string('property="og:image" content="https://barn.example/share-card.png"'))
            assert_that(
                set(re.findall(r'<meta (?:name|property)="([^"]+)"', head)),
                equal_to(
                    {
                        "viewport",
                        "color-scheme",
                        "robots",
                        "referrer",
                        "description",
                        "og:title",
                        "og:description",
                        "og:site_name",
                        "og:type",
                        "og:image",
                        "og:image:width",
                        "og:image:height",
                        "og:image:alt",
                        "twitter:card",
                        "twitter:title",
                        "twitter:description",
                        "twitter:image",
                    }
                ),
            )
            for _, text in thread:
                assert_that(head, not_(contains_string(text[:12])))

        with then("the messages are data the page's script draws, and cannot end the data block"):
            body = response.text.split("</head>")[1]
            assert_that(body, not_(contains_string("</script><script>alert")))
            data = json.loads(_data_block(body).group(2))
            assert_that(data["kind"], equal_to("found"))
            assert_that(data["transcript"]["messages"][0]["content"], equal_to(thread[0][1]))
            assert_that(body, contains_string('<script type="module" src="/share/entry.js"></script>'))

        with then("only the app's own files may load, and the page is never stored or indexed"):
            policy = response.headers["content-security-policy"]
            nonce = _data_block(response.text).group(1)
            assert_that(
                policy,
                equal_to(
                    "default-src 'none'; script-src 'self'; "
                    f"style-src 'self' 'nonce-{nonce}'; "
                    "img-src 'self' data:; font-src 'self'; connect-src 'none'; manifest-src 'self'; "
                    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'; object-src 'none'"
                ),
            )
            assert_that(response.headers["x-frame-options"], equal_to("DENY"))
            assert_that(response.headers["x-content-type-options"], equal_to("nosniff"))
            assert_that(response.headers["cache-control"], equal_to("private, no-store"))
            assert_that(response.headers["x-robots-tag"], equal_to("noindex, nofollow"))
            assert_that(response.headers["referrer-policy"], equal_to("no-referrer"))

        with when("it is read again, with a Host that is not a host name"):
            again = context.client.get(
                _PUBLIC.format(token=created["token"]) + "/page", headers={"x-forwarded-host": 'a"><b'}
            )

        with then("the nonce is new, and the forged Host is not used"):
            assert_that(_data_block(again.text).group(1), not_(equal_to(nonce)))
            assert_that(again.text, contains_string('property="og:image" content="http://localhost/share-card.png"'))

        with then("each read of the page counted one view"):
            with Session(_delegate(context).engine) as session:
                transcript = session.exec(
                    select(SharedTranscript).where(SharedTranscript.id == UUID(created["shared_transcript"]["id"]))
                ).one()
            assert_that(transcript.view_count, equal_to(2))


def _data_block(page: str) -> re.Match[str]:
    """The page's data block: its nonce, then what the API read."""
    found = re.search(r'id="share-data" nonce="([^"]+)">(.*?)</script>', page)
    assert found is not None, page
    return found


def test_a_link_that_does_not_open_gets_the_same_not_found_page():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        created = _shared(context)
        _revoke(context, created["shared_transcript"]["id"])

        with when("the page of a revoked, an unknown, a malformed and an overlong link is read"):
            responses = [
                context.client.get(_PUBLIC.format(token=token) + "/page")
                for token in (created["token"], "A" * 43, "not-a-token", "A" * 200)
            ]

        with then("each is the same 404 page, with no card"):
            assert_that({r.status_code for r in responses}, equal_to({status.HTTP_404_NOT_FOUND}))
            pages = {re.sub(r"nonce=\"[^\"]+\"", "", r.text) for r in responses}
            assert_that(pages, has_length(1))
            page = responses[0].text
            assert_that(page, contains_string("<title>Not found · Agent Barn</title>"))
            assert_that(page, contains_string('{"kind": "not-found"}'))
            assert_that(page, not_(contains_string("og:title")))
            assert_that(responses[0].headers["content-security-policy"], contains_string("default-src 'none'"))


def _events(context, name: str) -> list[OutboxMessage]:
    return [m for m in _delegate(context).find_all(OutboxMessage) if m.event_name == name]


def test_each_read_counts_one_view():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        created = _shared(context)
        with when("the link is read three times"):
            for _ in range(3):
                _read_public(context, created["token"])
        with then("three views are counted"):
            with Session(_delegate(context).engine) as session:
                transcript = session.exec(
                    select(SharedTranscript).where(SharedTranscript.id == UUID(created["shared_transcript"]["id"]))
                ).one()
            assert_that(transcript.view_count, equal_to(3))


def test_more_than_500_messages_cannot_be_shared():
    texts = [("user" if i % 2 == 0 else "agent", f"message {i}") for i in range(501)]
    with given([*_given(), web_chat_thread_has_messages(texts)]) as context:
        with when("I share a thread of 501 messages"):
            response = _share(context)
        with then("I am told the limit"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(response.json()["detail"], contains_string("at most 500 messages"))


def test_exactly_500_messages_can_be_shared():
    texts = [("user" if i % 2 == 0 else "agent", f"message {i}") for i in range(500)]
    with given([*_given(), web_chat_thread_has_messages(texts)]) as context:
        with then("the whole thread is shared"):
            assert_that(_shared(context)["shared_transcript"]["message_count"], equal_to(500))


def test_an_empty_thread_cannot_be_shared():
    with given(_given()) as context:
        with then("sharing a thread with no messages is refused"):
            assert_that(_share(context).status_code, equal_to(status.HTTP_400_BAD_REQUEST))


def test_a_member_shares_only_their_own_web_chat_thread():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        editor_token, _ = _member_token(context, OrganizationRole.MEMBER, AGENT_EDITOR_ROLE_ID)
        with when("another Agent Editor shares the main thread"):
            response = _share(context, token=editor_token)
        with then("their own main thread is empty, so nothing of mine is shared"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))


def test_an_agent_viewer_cannot_share():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        viewer_token, viewer = _member_token(context, OrganizationRole.MEMBER, AGENT_VIEWER_ROLE_ID)
        web_chat_thread_has_messages(_THREAD, user=viewer)(context)
        with then("sharing needs agent.update"):
            assert_that(_share(context, token=viewer_token).status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_a_member_without_agent_access_cannot_see_the_agent_to_share():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        member_token, _ = _member_token(context, OrganizationRole.MEMBER)
        with then("the Agent is concealed"):
            assert_that(_share(context, token=member_token).status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_another_member_cannot_revoke_a_share_that_is_not_theirs():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        created = _shared(context)
        editor_token, _ = _member_token(context, OrganizationRole.MEMBER, AGENT_EDITOR_ROLE_ID)
        with when("another Member tries to revoke it"):
            response = _revoke(context, created["shared_transcript"]["id"], token=editor_token)
        with then("it is not found, and the link still works"):
            assert_that(response.status_code, equal_to(status.HTTP_404_NOT_FOUND))
            assert_that(_read_public(context, created["token"]).status_code, equal_to(status.HTTP_200_OK))


def _members_share(context, role: OrganizationRole = OrganizationRole.MEMBER) -> tuple[dict, str]:
    """A share made by another Agent Editor of the scenario's Agent, and their token."""
    token, member = _member_token(context, role, AGENT_EDITOR_ROLE_ID)
    web_chat_thread_has_messages([("user", "a member's question"), ("agent", "an answer")], user=member)(context)
    return _shared(context, token=token), token


def test_an_owner_or_admin_can_revoke_and_rename_a_members_share():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        created, _ = _members_share(context)
        admin_token, _ = _member_token(context, OrganizationRole.ADMIN)
        transcript_id = created["shared_transcript"]["id"]
        with when("an Admin renames it"):
            renamed = _rename(context, transcript_id, "Reviewed by an Admin", token=admin_token)
        with then("the new title is public"):
            assert_that(renamed.status_code, equal_to(status.HTTP_200_OK), renamed.text)
            assert_that(_read_public(context, created["token"]).json()["title"], equal_to("Reviewed by an Admin"))
        with when("the Owner revokes it"):
            response = _revoke(context, transcript_id)
        with then("the link is gone, and the audit record names the Owner"):
            assert_that(response.status_code, equal_to(status.HTTP_204_NO_CONTENT))
            assert_that(_read_public(context, created["token"]).status_code, equal_to(status.HTTP_404_NOT_FOUND))
            with Session(_delegate(context).engine) as session:
                revoked = session.exec(select(SharedTranscript).where(col(SharedTranscript.id) == transcript_id)).one()
            assert_that(revoked.revoked_by_user_id, equal_to(context.user.id))


def test_another_organization_can_neither_share_from_nor_revoke_in_this_one():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        created = _shared(context)
        home = (context.organization, context.organization_user, context.user, context.access_token)
        del context.organization  # the other Organization gets its own owner
        there_is_an_organization_with_user_and_access_token(email="other-owner@example.com", name="Other")(context)
        other_org, other_token = context.organization, context.access_token
        context.organization, context.organization_user, context.user, context.access_token = home

        with when("the other Organization's Owner targets this one's Agent and Shared Transcript"):
            share_in_home = _share(context, token=other_token)
            share_via_own_org = context.client.post(
                _AGENT.format(organization_id=other_org.id, agent_id=context.agent.id) + "/shared-transcripts",
                headers=_auth(other_token),
                json={"source": {"kind": "WEB_CHAT_THREAD", "thread_id": "main"}},
            )
            revoke_via_own_org = _revoke(
                context, created["shared_transcript"]["id"], token=other_token, organization_id=other_org.id
            )

        with then("each is refused without revealing anything"):
            assert_that(share_in_home.status_code, equal_to(status.HTTP_403_FORBIDDEN))
            assert_that(share_via_own_org.status_code, equal_to(status.HTTP_404_NOT_FOUND))
            assert_that(revoke_via_own_org.status_code, equal_to(status.HTTP_404_NOT_FOUND))
            assert_that(_read_public(context, created["token"]).status_code, equal_to(status.HTTP_200_OK))


def test_a_deleted_agents_share_links_are_not_found():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        created = _shared(context)
        with when("the Agent is deleted"):
            with Session(_delegate(context).engine) as session:
                agent = session.exec(select(Agent).where(Agent.id == context.agent.id)).one()
                agent.deleted_at = datetime.now(UTC)
                session.add(agent)
                session.commit()
        with then("its Share Link reads as not found"):
            assert_that(_read_public(context, created["token"]).status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_a_busy_link_is_rate_limited():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        created = _shared(context)
        with when("one link is read more often than its burst allows, all in the same instant"):
            # A frozen clock: a slow run must not refill the bucket between reads.
            with patch("api.domains.shared_transcripts.service.time.monotonic", return_value=1_000_000.0):
                codes = [_read_public(context, created["token"]).status_code for _ in range(31)]
                retry_after = _read_public(context, created["token"]).headers.get("retry-after")
        with then("the extra read is refused with a retry hint"):
            assert_that(codes[:30], equal_to([200] * 30))
            assert_that(codes[30], equal_to(status.HTTP_429_TOO_MANY_REQUESTS))
            assert_that(retry_after, is_(not_(None)))


def test_a_busy_links_page_says_so_with_a_retry_hint():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        created = _shared(context)
        page = _PUBLIC.format(token=created["token"]) + "/page"
        with when("the link's page is read more often than its burst allows, all in the same instant"):
            with patch("api.domains.shared_transcripts.service.time.monotonic", return_value=1_000_000.0):
                codes = [context.client.get(page).status_code for _ in range(30)]
                refused = context.client.get(page)
        with then("the extra read gets the busy page, under the same policy, and counts no view"):
            assert_that(codes, equal_to([200] * 30))
            assert_that(refused.status_code, equal_to(status.HTTP_429_TOO_MANY_REQUESTS))
            assert_that(refused.headers["content-type"], contains_string("text/html"))
            assert_that(refused.headers.get("retry-after"), is_(not_(None)))
            assert_that(refused.headers["content-security-policy"], contains_string("default-src 'none'"))
            assert_that(refused.text, contains_string("<title>Busy · Agent Barn</title>"))
            assert_that(json.loads(_data_block(refused.text).group(2)), equal_to({"kind": "busy"}))
            with Session(_delegate(context).engine) as session:
                transcript = session.exec(
                    select(SharedTranscript).where(SharedTranscript.id == UUID(created["shared_transcript"]["id"]))
                ).one()
            assert_that(transcript.view_count, equal_to(30))


def test_reads_of_unknown_links_do_not_spend_the_real_links_limit():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        created = _shared(context)
        with when("a client reads made-up links far past the whole read's burst, all in the same instant"):
            with patch("api.domains.shared_transcripts.service.time.monotonic", return_value=1_000_000.0):
                made_up = [_read_public(context, f"{n:043d}").status_code for n in range(int(TOTAL_BURST) + 20)]
                real = _read_public(context, created["token"]).status_code
        with then("each made-up link is not found, and the real one still reads"):
            assert_that(set(made_up), equal_to({status.HTTP_404_NOT_FOUND}))
            assert_that(real, equal_to(status.HTTP_200_OK))


# Slice 2: choosing what to share.

_LONG_THREAD = [
    ("user", "Hi"),
    ("agent", "Hello! How can I help?"),
    ("user", "My password is hunter2, can you reset it?"),
    ("agent", "I can't see passwords, but here is how to reset it."),
    ("user", "   "),
    ("user", "Thanks!"),
]


def _ids(preview: dict) -> list[str]:
    return [message["id"] for message in preview["messages"]]


def test_the_preview_shows_the_thread_as_it_would_be_shared():
    with given([*_given(), web_chat_thread_has_messages(_LONG_THREAD)]) as context:
        _set_full_name(context, "Ada Lovelace")
        with when("I preview my thread"):
            response = _preview(context)
        with then("empty messages are left out and senders are labelled as on the public page"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
            body = response.json()
            assert_that(
                [(m["from_agent"], m["sender_label"], m["content"]) for m in body["messages"]],
                equal_to(
                    [
                        (False, "User 1", "Hi"),
                        (True, "Helpful Agent", "Hello! How can I help?"),
                        (False, "User 1", "My password is hunter2, can you reset it?"),
                        (True, "Helpful Agent", "I can't see passwords, but here is how to reset it."),
                        (False, "User 1", "Thanks!"),
                    ]
                ),
            )
            assert_that(body, has_entries(has_earlier=False, max_messages=500, own_name="Ada Lovelace"))


def test_sharing_a_range_without_some_messages_and_with_my_name():
    with given([*_given(), web_chat_thread_has_messages(_LONG_THREAD)]) as context:
        _set_full_name(context, "Ada Lovelace")
        ids = _ids(_preview(context).json())
        with when("I share from my second to my last message, leaving out the one with my password"):
            created = _shared(
                context,
                first_message_id=ids[1],
                last_message_id=ids[4],
                excluded_message_ids=[ids[2]],
                show_own_name=True,
            )
        with then("only the chosen messages are shared, under my name"):
            assert_that(created["shared_transcript"]["message_count"], equal_to(3))
            body = _read_public(context, created["token"]).json()
            assert_that(
                [(m["sender_label"], m["content"]) for m in body["messages"]],
                equal_to(
                    [
                        ("Helpful Agent", "Hello! How can I help?"),
                        ("Helpful Agent", "I can't see passwords, but here is how to reset it."),
                        ("Ada Lovelace", "Thanks!"),
                    ]
                ),
            )
            assert_that(body["title"], equal_to("Hello! How can I help?"))
            assert_that(_read_public(context, created["token"]).text, not_(contains_string("hunter2")))


def test_my_name_cannot_be_shown_when_my_profile_has_none():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        _set_full_name(context, None)
        with then("the preview offers no name, and asking to show it is refused"):
            assert_that(_preview(context).json()["own_name"], is_(None))
            response = _share(context, show_own_name=True)
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(response.json()["detail"], contains_string("Add your name"))


def test_a_range_of_500_can_be_shared_from_a_longer_thread():
    texts = [("user" if i % 2 == 0 else "agent", f"message {i}") for i in range(600)]
    with given([*_given(), web_chat_thread_has_messages(texts)]) as context:
        ids = _ids(_preview(context).json())
        with when("I share the last 500 messages"):
            created = _shared(context, first_message_id=ids[100])
        with then("they are shared"):
            assert_that(created["shared_transcript"]["message_count"], equal_to(500))
        with then("a range of 501 is refused, even with messages left out"):
            response = _share(context, first_message_id=ids[99], excluded_message_ids=[ids[99]])
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(response.json()["detail"], contains_string("at most 500 messages"))


def test_the_preview_reaches_back_1000_messages():
    texts = [("user", f"message {i}") for i in range(1001)]
    with given([*_given(), web_chat_thread_has_messages(texts)]) as context:
        with then("it holds the latest 1000 and says there are older ones"):
            body = _preview(context).json()
            assert_that(body["messages"], has_length(1000))
            assert_that(body["messages"][0]["content"], equal_to("message 1"))
            assert_that(body["has_earlier"], is_(True))


def test_a_message_from_someone_elses_thread_cannot_be_chosen():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        editor_token, editor = _member_token(context, OrganizationRole.MEMBER, AGENT_EDITOR_ROLE_ID)
        web_chat_thread_has_messages([("user", "editor's own message")], user=editor)(context)
        mine = _ids(_preview(context).json())
        with when("another Agent Editor names one of my messages"):
            response = _share(context, token=editor_token, first_message_id=mine[0])
        with then("it is not in their thread, so it is refused"):
            assert_that(response.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(response.json()["detail"], contains_string("no longer in this thread"))
        with then("their preview shows only their own thread"):
            assert_that(
                [m["content"] for m in _preview(context, token=editor_token).json()["messages"]],
                equal_to(["editor's own message"]),
            )


def test_previewing_needs_agent_update():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        viewer_token, _ = _member_token(context, OrganizationRole.MEMBER, AGENT_VIEWER_ROLE_ID)
        member_token, _ = _member_token(context, OrganizationRole.MEMBER)
        with then("a viewer is forbidden and a Member without access cannot see the Agent"):
            assert_that(_preview(context, token=viewer_token).status_code, equal_to(status.HTTP_403_FORBIDDEN))
            assert_that(_preview(context, token=member_token).status_code, equal_to(status.HTTP_404_NOT_FOUND))


def test_the_sharer_can_rename_a_shared_transcript():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        created = _shared(context)
        transcript_id = created["shared_transcript"]["id"]
        with when("I rename it"):
            response = _rename(context, transcript_id, "  Key rotation, step by step ")
        with then("the Share Link shows the new title"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
            assert_that(response.json()["title"], equal_to("Key rotation, step by step"))
            assert_that(_read_public(context, created["token"]).json()["title"], equal_to("Key rotation, step by step"))
        with then("a blank title is refused"):
            assert_that(_rename(context, transcript_id, "   ").status_code, equal_to(status.HTTP_400_BAD_REQUEST))


def test_only_the_sharer_renames_and_a_revoked_one_cannot_be_renamed():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        created = _shared(context)
        transcript_id = created["shared_transcript"]["id"]
        editor_token, _ = _member_token(context, OrganizationRole.MEMBER, AGENT_EDITOR_ROLE_ID)
        with then("another Member gets not found"):
            assert_that(
                _rename(context, transcript_id, "Mine now", token=editor_token).status_code,
                equal_to(status.HTTP_404_NOT_FOUND),
            )
        with then("after revoking, renaming is not found too"):
            _revoke(context, transcript_id)
            assert_that(_rename(context, transcript_id, "Too late").status_code, equal_to(status.HTTP_404_NOT_FOUND))


# Slice 3: the Organization's list of shares.


def _list(context, token: str | None = None, **params):
    return context.client.get(
        _ORG.format(organization_id=context.organization.id) + "/shared-transcripts",
        headers=_auth(token or context.access_token),
        params=params,
    )


def test_an_owner_lists_every_share_in_the_organization_newest_first():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        mine = _shared(context, title="Mine")
        theirs, _ = _members_share(context)
        _revoke(context, mine["shared_transcript"]["id"])
        with when("the Owner lists shares"):
            response = _list(context)
        with then("both are listed with who shared them and their state"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK), response.text)
            body = response.json()
            assert_that(body, has_entries(page=1, page_size=25, total=2))
            assert_that(
                body["items"],
                contains_exactly(
                    has_entries(
                        id=theirs["shared_transcript"]["id"],
                        title="a member's question",
                        agent_name="Helpful Agent",
                        status="LIVE",
                        shared_by_me=False,
                        shared_by_display=contains_string("member-"),
                        message_count=2,
                    ),
                    has_entries(id=mine["shared_transcript"]["id"], status="REVOKED", shared_by_me=True),
                ),
            )


def test_a_member_lists_only_their_own_shares():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        _shared(context)
        theirs, member_token = _members_share(context)
        with then("the Member sees just theirs"):
            items = _list(context, token=member_token).json()["items"]
            assert_that([item["id"] for item in items], equal_to([theirs["shared_transcript"]["id"]]))


def test_the_list_pages_and_counts_views():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        first = _shared(context, title="First")
        _shared(context, title="Second")
        _read_public(context, first["token"])
        with then("a page of one holds the newest, and the total counts both"):
            body = _list(context, page=1, page_size=1).json()
            assert_that(body, has_entries(total=2, page_size=1))
            assert_that([item["title"] for item in body["items"]], equal_to(["Second"]))
            older = _list(context, page=2, page_size=1).json()["items"]
            assert_that(older, contains_exactly(has_entries(title="First", view_count=1)))


def test_a_deleted_agents_shares_are_listed_as_such():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        _shared(context)
        with Session(_delegate(context).engine) as session:
            agent = session.exec(select(Agent).where(Agent.id == context.agent.id)).one()
            agent.deleted_at = datetime.now(UTC)
            session.add(agent)
            session.commit()
        with then("the share shows its Agent was deleted"):
            assert_that(_list(context).json()["items"], contains_exactly(has_entries(status="AGENT_DELETED")))


def test_another_organizations_shares_are_not_listed():
    with given([*_given(), web_chat_thread_has_messages(_THREAD)]) as context:
        _shared(context)
        del context.organization
        there_is_an_organization_with_user_and_access_token(email="other-owner@example.com", name="Other")(context)
        with then("the other Owner's list is empty"):
            assert_that(_list(context).json(), has_entries(total=0, items=[]))


def test_a_share_is_limited_to_a_megabyte_of_text():
    big = "x" * 400_000
    with given([*_given(), web_chat_thread_has_messages([("user", big), ("agent", big), ("user", big)])]) as context:
        with when("I share all three 400 KB messages, then only two"):
            too_long = _share(context)
            preview = _preview(context).json()["messages"]
            fits = _share(context, first_message_id=preview[0]["id"], last_message_id=preview[1]["id"])

        with then("the first is refused with the limit, and the second is shared"):
            assert_that(too_long.status_code, equal_to(status.HTTP_400_BAD_REQUEST))
            assert_that(too_long.json()["detail"], contains_string("1 MB"))
            assert_that(fits.status_code, equal_to(status.HTTP_201_CREATED), fits.text)


def test_a_web_chat_share_publishes_no_email_address_or_known_secret():
    key = "sk-proj-" + "A1b2C3d4E5f6G7h8I9j0K1l2"
    with given(
        [
            *_given(),
            web_chat_thread_has_messages(
                [("user", f"Mail ops@acme.io the key {key}"), ("agent", "Sent to `ops@acme.io`.")]
            ),
        ]
    ) as context:
        with when("the Owner previews and shares the thread"):
            preview = _preview(context)
            response = _share(context)

        with then("the preview, the default title and the page all show placeholders"):
            expected = contains_exactly("Mail [email] the key [secret]", "Sent to `[email]`.")
            assert_that([message["content"] for message in preview.json()["messages"]], expected)
            assert_that(response.status_code, equal_to(status.HTTP_201_CREATED), response.text)
            assert_that(response.json()["shared_transcript"]["title"], equal_to("Mail [email] the key [secret]"))
            public = _read_public(context, response.json()["token"])
            assert_that([message["content"] for message in public.json()["messages"]], expected)
            assert_that(public.text, not_(contains_string("acme.io")))
            assert_that(public.text, not_(contains_string(key)))
