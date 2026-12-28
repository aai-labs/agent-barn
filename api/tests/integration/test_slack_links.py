"""Slack Links: a Slack user is linked to a Member by asking an Agent in Slack, or by a verified email."""

import json
import re
import threading
import time
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from hamcrest import assert_that, contains_string, equal_to, has_entries, has_length, is_not, none
from injector import InstanceProvider
from sqlmodel import Session, SQLModel, col, delete, select, update
from starlette.testclient import TestClient

from api.domains.agents.models import AgentStatus
from api.domains.agents.repository import AgentRepository
from api.domains.communications.models import CommunicationConnection
from api.domains.rbac.catalog import OrganizationRole
from api.domains.slack_links.models import SlackLink, SlackLinkMethod, SlackLinkRequest
from api.domains.slack_links.repository import SlackIdentity, SlackLinkRepository
from api.domains.slack_links.service import SlackClients, SlackLinkService
from api.domains.users.models import User
from api.domains.users.organization_users.models import OrganizationUser
from api.infrastructure.crypto import encrypt_token
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.infrastructure.slack.errors import SlackFetchError
from api.internal_app import create_internal_app
from api.tests.core.givenpy import given, then, when
from api.tests.core.modules import create_test_client, prepare_api_server, prepare_injector, set_env_variable
from api.tests.steps.agent import (
    TEST_ENCRYPTION_KEY,
    MockK8sModule,
    MockLiteLLMModule,
    there_is_an_agent,
    use_org_for_auth,
)
from api.tests.steps.database import database_is_clean, database_repo_is_ready
from api.tests.steps.organization import there_is_an_organization, there_is_an_organization_with_user_and_access_token
from api.tests.steps.user import there_is_a_user, there_is_an_access_token_for_user

INGEST_KEY = "slack-agent-ingest-key"
TEAM = "T0SLACK"


class FakeSlack:
    """Slack as the Connection's bot token sees it: one workspace, its users and its messages."""

    def __init__(self) -> None:
        self.users: dict[str, dict] = {}
        self.messages: dict[tuple[str, str], dict] = {}
        self.workspace_calls = 0
        # What the bot posted: (channel, thread_ts, text); a set error makes posting fail.
        self.posted: list[tuple[str, str | None, str]] = []
        self.post_error: str | None = None
        self.blocks: list[list[dict] | None] = []
        # What the bot changed of its own messages: (channel, ts, text).
        self.updated: list[tuple[str, str, str]] = []
        # A set error makes opening a direct message fail.
        self.dm_error: str | None = None

    def get_workspace(self) -> dict:
        self.workspace_calls += 1
        return {"team_id": TEAM, "team": "Acme", "enterprise_id": None}

    def get_user(self, user_id: str) -> dict:
        if user_id not in self.users:
            raise SlackFetchError("user_not_found")
        return self.users[user_id]

    def get_message(self, channel_id: str, ts: str, thread_ts: str | None = None) -> dict | None:
        return self.messages.get((channel_id, ts))

    def recent_messages(self, channel_id: str, oldest: str, thread_ts: str | None = None) -> list[dict]:
        # Like Slack, a thread's replies always start with its parent, however old it is.
        return [
            message
            for (channel, ts), message in self.messages.items()
            if channel == channel_id and (float(ts) >= float(oldest) or ts == thread_ts)
        ]

    def post_message(
        self, channel_id: str, text: str, thread_ts: str | None = None, blocks: list[dict] | None = None
    ) -> str:
        if self.post_error:
            raise SlackFetchError(f"chat.postMessage error: {self.post_error}")
        self.posted.append((channel_id, thread_ts, text))
        self.blocks.append(blocks)
        return f"1790{len(self.posted):06d}.000100"

    def update_message(self, channel_id: str, ts: str, text: str, blocks: list[dict] | None = None) -> None:
        self.updated.append((channel_id, ts, text))

    def open_dm(self, user_id: str) -> str:
        if self.dm_error:
            raise SlackFetchError(f"conversations.open error: {self.dm_error}")
        return f"D{user_id}"

    def person(self, user_id: str, email: str | None = None, **extra) -> None:
        profile = {"display_name": f"name-{user_id}", **({"email": email} if email else {})}
        self.users[user_id] = {"id": user_id, "team_id": TEAM, "profile": profile, **extra}

    def says(self, user_id: str, text: str, channel: str = "D1", at: datetime | None = None, **extra) -> str:
        if at is not None:
            ts = f"{at.timestamp():.6f}"
        else:
            ts = f"1779{len(self.messages):06d}.000100"
        self.messages[(channel, ts)] = {"ts": ts, "user": user_id, "text": text, **extra}
        return ts


class _Clients(SlackClients):
    def __init__(self, slack: FakeSlack) -> None:
        self.slack = slack

    def for_tokens(self, bot_token: str, app_token: str | None, api_url: str | None = None):  # type: ignore[override]
        return self.slack


def a_slack_agent(context) -> None:
    there_is_an_agent(status=AgentStatus.RUNNING)(context)
    repository = context.injector.get(AgentRepository)
    agent = repository.get_by_id(context.agent.id)
    assert agent is not None
    agent.ingest_key_encrypted = encrypt_token(INGEST_KEY, TEST_ENCRYPTION_KEY)
    repository.save(agent)
    context.agent = agent
    connection = CommunicationConnection(
        organization_id=agent.organization_id,
        agent_id=agent.id,
        platform_key="slack",
        display_name="Slack",
        credentials_encrypted=encrypt_token(
            json.dumps({"bot_token": "xoxb-1", "app_token": "xapp-1"}), TEST_ENCRYPTION_KEY
        ),
        # Only chosen people and channels: an Agent acts for Members in Slack only then.
        settings={
            "dm_policy": "allowlist",
            "dm_user_ids": ["U1", "U2", "U3", "U5", "U7"],
            "group_policy": "allowlist",
            "channel_ids": ["C1"],
            "bot_policy": "open",
        },
    )
    context.injector.get(PostgresRepositoryDelegate).save(connection)
    context.connection = connection
    context.slack = FakeSlack()
    context.injector.binder.bind(SlackClients, to=InstanceProvider(_Clients(context.slack)))
    context.ingest_client = TestClient(create_internal_app(injector=context.injector))


GIVEN = [
    set_env_variable({"AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY}),
    prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
    prepare_api_server(),
    create_test_client(),
    database_repo_is_ready(),
    database_is_clean(),
    there_is_an_organization_with_user_and_access_token(),
    use_org_for_auth(),
    a_slack_agent,
]


def links_url(context) -> str:
    return f"/api/v1/organizations/{context.organization.id}/slack-links"


def auth(context) -> dict:
    return {"Authorization": f"Bearer {context.access_token}"}


def ask(context, user: str = "U1"):
    """This Slack user asks the Agent, in their own DM with its app, to link their account."""
    channel = f"D{user}"
    context.slack.says(user, "link my Slack account", channel=channel, at=datetime.now(UTC))
    return context.ingest_client.post(
        f"/ingest/v1/agents/{context.agent.id}/slack-links/asks",
        headers={"Authorization": f"Bearer {INGEST_KEY}"},
        json={"channel_id": channel, "user_id": user},
    )


def sent_token(context) -> str:
    """The secret of the link Agent Barn last sent in Slack."""
    _, _, text = context.slack.posted[-1]
    match = re.search(r"/slack-link#([A-Za-z0-9_-]+)\|", text)
    assert match is not None, text
    return match.group(1)


def lookup(context, token: str, organization_id=None):
    url = f"/api/v1/organizations/{organization_id or context.organization.id}/slack-links/requests/lookup"
    return context.client.post(url, headers=auth(context), json={"token": token})


def confirm(context, token: str, organization_id=None):
    url = f"/api/v1/organizations/{organization_id or context.organization.id}/slack-links"
    return context.client.post(url, headers=auth(context), json={"token": token})


def active_links(context) -> list[SlackLink]:
    with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
        return list(session.exec(select(SlackLink).where(col(SlackLink.unlinked_at).is_(None))))


def service(context) -> SlackLinkService:
    return context.injector.get(SlackLinkService)


# --- linking from Slack --------------------------------------------------------------------------------------


def test_asking_sends_that_slack_user_a_link_and_opening_it_links_them() -> None:
    with given(GIVEN) as context:
        context.slack.person("U1")
        with when("U1 asks the Agent to link their account"):
            response = ask(context)
        with then("Agent Barn itself sends the link into U1's direct messages and says so"):
            assert_that(response.status_code, equal_to(200), response.text)
            assert_that(response.json()["message"], contains_string("direct messages"))
            [(channel, thread, text)] = context.slack.posted
            assert_that((channel, thread), equal_to(("DU1", None)))
            assert_that(text, contains_string(f"/dashboard/{context.organization.id}/slack-link#"))
            assert_that(active_links(context), has_length(0))
            # One auth.test gives both the workspace's id and its name.
            assert_that(context.slack.workspace_calls, equal_to(1))
        token = sent_token(context)
        with then("the signed-in Member sees who the link would make them before confirming"):
            shown = lookup(context, token)
            assert_that(shown.status_code, equal_to(200), shown.text)
            assert_that(
                shown.json(),
                has_entries(slack_user_id="U1", slack_user_name="name-U1", slack_team_id=TEAM, slack_team_name="Acme"),
            )
            assert_that(active_links(context), has_length(0))
        with when("they confirm"):
            linked = confirm(context, token)
        with then("U1 is linked to the Member who opened it"):
            assert_that(linked.status_code, equal_to(201), linked.text)
            assert_that(linked.json(), has_entries(slack_user_id="U1", method="COMMAND"))
            [link] = active_links(context)
            assert_that(
                (link.slack_team_id, link.slack_user_id, link.membership_id, link.method),
                equal_to((TEAM, "U1", context.organization_user.id, "COMMAND")),
            )
        with then("the link works once, and the workspace is remembered on the Connection"):
            assert_that(confirm(context, token).status_code, equal_to(404))
            assert_that(lookup(context, token).json()["detail"], contains_string("ask an Agent"))
            with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
                stored = session.get(CommunicationConnection, context.connection.id)
                assert stored is not None
                assert_that(stored.external_workspace_id, equal_to(TEAM))
                [request] = session.exec(select(SlackLinkRequest)).all()
                # Only the link's hash is stored.
                assert_that(request.token_hash, is_not(equal_to(token)))


@pytest.mark.parametrize("extra", [{"is_bot": True}, {"is_app_user": True}, {"deleted": True}])
def test_only_a_person_s_own_slack_account_gets_a_link(extra: dict) -> None:
    with given(GIVEN) as context:
        context.slack.person("U1", **extra)
        assert_that(ask(context).json()["message"], contains_string("Only a person"))
        assert_that(context.slack.posted, has_length(0))


def test_a_slack_user_slack_does_not_know_gets_no_link() -> None:
    with given(GIVEN) as context:
        # U7 may message the Agent, but Slack does not know them.
        assert_that(ask(context, "U7").json()["message"], contains_string("could not reach Slack"))
        assert_that(context.slack.posted, has_length(0))


@pytest.mark.parametrize("failure", ["dm_error", "post_error"])
def test_when_slack_will_not_take_the_direct_message_the_person_is_told(failure: str) -> None:
    with given(GIVEN) as context:
        context.slack.person("U1")
        setattr(context.slack, failure, "cannot_dm_bot")
        assert_that(ask(context).json()["message"], contains_string("could not send you a direct message"))


def test_an_expired_or_replaced_link_does_not_link() -> None:
    with given(GIVEN) as context:
        context.slack.person("U1")
        ask(context)
        replaced = sent_token(context)
        ask(context)
        current = sent_token(context)
        assert_that(confirm(context, replaced).status_code, equal_to(404))
        with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
            session.exec(update(SlackLinkRequest).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
            session.commit()
        assert_that(lookup(context, current).status_code, equal_to(404))
        assert_that(confirm(context, current).status_code, equal_to(404))
        assert_that(active_links(context), has_length(0))


def test_relinking_ends_the_earlier_link_of_the_slack_user_and_of_the_member() -> None:
    with given(GIVEN) as context:
        for user in ("U1", "U2"):
            _link(context, user)
        [link] = active_links(context)
        assert_that(link.slack_user_id, equal_to("U2"))


def test_links_made_at_the_same_moment_in_one_workspace_leave_one_active_link() -> None:
    with given(GIVEN) as context:
        engine = context.injector.get(PostgresRepositoryDelegate).engine
        failures: list[str] = []

        def link(slack_user: str) -> None:
            try:
                with Session(engine, expire_on_commit=False) as session:
                    SlackLinkRepository._link(
                        session,
                        context.organization.id,
                        context.organization_user.id,
                        SlackIdentity(TEAM, None, slack_user, None),
                        SlackLinkMethod.COMMAND,
                        datetime.now(UTC),
                    )
                    # Hold the transaction open so the other link overlaps it.
                    time.sleep(0.5)
                    session.commit()
            except Exception as error:
                failures.append(type(error).__name__)

        with when("the same Member is linked to two Slack users at once"):
            threads = [threading.Thread(target=link, args=(user,)) for user in ("U1", "U2")]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        with then("both succeed, and the later one ended the earlier"):
            assert_that(failures, equal_to([]))
            assert_that(active_links(context), has_length(1))


def test_a_wrong_agent_key_is_refused() -> None:
    with given(GIVEN) as context:
        response = context.ingest_client.post(
            f"/ingest/v1/agents/{context.agent.id}/slack-links/asks",
            headers={"Authorization": "Bearer wrong"},
            json={"channel_id": "D1", "user_id": "U1"},
        )
        assert_that(response.status_code, equal_to(401))


# --- asking the Agent ------------------------------------------------------------------------------------------


def ask_agent(context, channel: str = "D1", user: str = "U1", thread_ts: str | None = None):
    """The Agent reports that the person it is answering in this Slack conversation asked to link their account."""
    return context.ingest_client.post(
        f"/ingest/v1/agents/{context.agent.id}/slack-links/asks",
        headers={"Authorization": f"Bearer {INGEST_KEY}"},
        json={"channel_id": channel, "user_id": user, **({"thread_ts": thread_ts} if thread_ts else {})},
    )


def test_asking_the_agent_sends_the_person_who_asked_a_link() -> None:
    with given(GIVEN) as context:
        context.slack.person("U1")
        ts = context.slack.says("U1", "link my Slack account", channel="C1", at=datetime.now(UTC))
        with when("the Agent passes on the request, with the ids its runtime uses, lowercased"):
            response = ask_agent(context, "c1", "u1", thread_ts=ts)
        with then("Agent Barn sends the link into U1's direct messages, as the command does"):
            assert_that(response.status_code, equal_to(200), response.text)
            assert_that(response.json()["message"], contains_string("direct messages"))
            [(channel, thread, _)] = context.slack.posted
            assert_that((channel, thread), equal_to(("DU1", None)))
        with then("opening it links U1"):
            assert_that(confirm(context, sent_token(context)).status_code, equal_to(201))
            [link] = active_links(context)
            assert_that(link.slack_user_id, equal_to("U1"))


@pytest.mark.parametrize(
    ("channel", "user", "message", "reason"),
    [
        ("C9", "U1", {}, "a channel the Connection does not allow"),
        ("D1", "U1", {"minutes_ago": 31}, "a message older than the window"),
        ("D1", "U2", {}, "someone else wrote last"),
    ],
)
def test_asking_the_agent_sends_nothing_unless_that_person_just_asked_there(
    channel: str, user: str, message: dict, reason: str
) -> None:
    with given(GIVEN) as context:
        for person in ("U1", "U2"):
            context.slack.person(person)
        minutes_ago = message.pop("minutes_ago", 0)
        context.slack.says("U1", "link me", channel=channel, at=datetime.now(UTC) - timedelta(minutes=minutes_ago))
        response = ask_agent(context, channel, user)
        assert_that(response.status_code, equal_to(200), reason)
        assert_that(response.json()["message"], contains_string("nothing was sent"))
        assert_that(context.slack.posted, has_length(0))


@pytest.mark.parametrize("body", [{"user_id": "U1"}, {"channel_id": "D1"}, {"channel_id": "D-1", "user_id": "U1"}])
def test_asking_the_agent_names_the_conversation_and_the_person(body: dict) -> None:
    with given(GIVEN) as context:
        response = context.ingest_client.post(
            f"/ingest/v1/agents/{context.agent.id}/slack-links/asks",
            headers={"Authorization": f"Bearer {INGEST_KEY}"},
            json=body,
        )
        assert_that(response.status_code, equal_to(422))


# --- the Member's own links -----------------------------------------------------------------------------------


def test_a_member_lists_and_unlinks_only_their_own_links() -> None:
    with given(GIVEN) as context:
        _link(context)
        listed = context.client.get(links_url(context), headers=auth(context)).json()
        assert_that([(item["slack_user_id"], item["method"]) for item in listed], equal_to([("U1", "COMMAND")]))
        assert_that(
            context.client.delete(links_url(context) + f"/{uuid4()}", headers=auth(context)).status_code,
            equal_to(404),
        )
        assert_that(
            context.client.delete(links_url(context) + f"/{listed[0]['id']}", headers=auth(context)).status_code,
            equal_to(204),
        )
        assert_that(active_links(context), has_length(0))


def test_another_member_cannot_end_a_member_s_link() -> None:
    with given(GIVEN) as context:
        _link(context)
        [link] = active_links(context)
        owner, owner_token = context.user, context.access_token
        there_is_a_user(
            email=f"member-{uuid4()}@example.com", role=OrganizationRole.MEMBER, organization_id=context.organization.id
        )(context)
        there_is_an_access_token_for_user()(context)
        with when("another Member of the Organization tries to end it"):
            response = context.client.delete(links_url(context) + f"/{link.id}", headers=auth(context))
        with then("it is not theirs to see, and stays"):
            assert_that(response.status_code, equal_to(404))
            assert_that([item.id for item in active_links(context)], equal_to([link.id]))
        context.user, context.access_token = owner, owner_token


def test_a_link_sent_for_one_organization_does_nothing_in_another_the_person_is_in() -> None:
    with given(GIVEN) as context:
        context.slack.person("U1")
        ask(context)
        token = sent_token(context)
        first = context.organization
        there_is_an_organization(name="Second Organization", owner_id=context.user.id)(context)
        second, context.organization = context.organization, first
        with then("the link is unknown there, though they are a Member of both"):
            assert_that(lookup(context, token, second.id).status_code, equal_to(404))
            assert_that(confirm(context, token, second.id).status_code, equal_to(404))
            assert_that(active_links(context), has_length(0))
        with then("it still links in the Organization it was sent for"):
            assert_that(confirm(context, token).status_code, equal_to(201))


def test_another_organization_is_forbidden() -> None:
    with given(GIVEN) as context:
        other = uuid4()
        url = f"/api/v1/organizations/{other}/slack-links"
        assert_that(context.client.get(url, headers=auth(context)).status_code, equal_to(403))
        context.slack.person("U1")
        ask(context)
        with then("a link sent for this Organization does nothing in another"):
            assert_that(lookup(context, sent_token(context), other).status_code, equal_to(403))
            assert_that(confirm(context, sent_token(context), other).status_code, equal_to(403))
            assert_that(active_links(context), has_length(0))


def test_leaving_the_organization_removes_the_link() -> None:
    with given(GIVEN) as context:
        _link(context)
        with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
            session.exec(delete(OrganizationUser).where(col(OrganizationUser.id) == context.organization_user.id))
            session.commit()
            assert_that(session.exec(select(SlackLink)).all(), has_length(0))


# --- email ------------------------------------------------------------------------------------------------------


def _verify_email(context, verified: bool = True) -> None:
    with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
        user = session.get(User, context.user.id)
        assert user is not None
        user.email_verified_at = datetime.now(UTC) if verified else None
        session.add(user)
        session.commit()


def test_a_slack_user_with_the_member_s_verified_email_is_linked_on_first_use() -> None:
    with given(GIVEN) as context:
        _verify_email(context)
        context.slack.person("U1", email=context.user.email.upper())
        member = service(context).member_for(context.agent, "U1")
        assert_that(member.id if member else None, equal_to(context.organization_user.id))
        [link] = active_links(context)
        assert_that((link.method, link.slack_user_id), equal_to(("EMAIL", "U1")))
        with when("the same Slack user comes back"):
            context.slack.users.clear()
            again = service(context).member_for(context.agent, "U1")
        with then("the link answers without asking Slack for the profile"):
            assert_that(again.id if again else None, equal_to(context.organization_user.id))


@pytest.mark.parametrize(
    "extra",
    [
        {"is_restricted": True},
        {"is_ultra_restricted": True},
        {"is_bot": True},
        {"deleted": True},
        {"team_id": "T0OTHER"},
    ],
)
def test_guests_bots_deactivated_and_other_workspaces_users_are_never_matched_by_email(extra: dict) -> None:
    with given(GIVEN) as context:
        _verify_email(context)
        context.slack.person("U1", email=context.user.email, **extra)
        assert_that(service(context).member_for(context.agent, "U1"), none())
        assert_that(active_links(context), has_length(0))


def test_an_unverified_or_unknown_email_is_not_matched() -> None:
    with given(GIVEN) as context:
        _verify_email(context, verified=False)
        context.slack.person("U1", email=context.user.email)
        context.slack.person("U2", email="someone-else@example.com")
        context.slack.person("U3")
        for user in ("U1", "U2", "U3"):
            assert_that(service(context).member_for(context.agent, user), none())


def test_the_migrated_tables_match_their_models() -> None:
    with given(GIVEN) as context:
        with context.injector.get(PostgresRepositoryDelegate).engine.connect() as connection:
            differences = compare_metadata(MigrationContext.configure(connection), SQLModel.metadata)
        relevant = [diff for diff in differences if "slack_link" in repr(diff) or "external_workspace_id" in repr(diff)]
        assert_that(relevant, equal_to([]))


# --- chat grants from Slack -------------------------------------------------------------------------------------


def grant_for(context, channel: str, user: str, thread_ts: str | None = None):
    slack = {"channel_id": channel, "user_id": user, **({"thread_ts": thread_ts} if thread_ts else {})}
    return context.ingest_client.post(
        f"/ingest/v1/agents/{context.agent.id}/chat-grants",
        headers={"Authorization": f"Bearer {INGEST_KEY}"},
        json={"slack": slack},
    )


def _link(context, user: str = "U1") -> None:
    context.slack.person(user)
    ask(context, user)
    assert_that(confirm(context, sent_token(context)).status_code, equal_to(201))


def test_a_linked_slack_user_who_just_wrote_gets_a_grant_for_their_conversation() -> None:
    from api.domains.chat_grants.service import ChatGrantService

    with given(GIVEN) as context:
        _link(context)
        context.slack.says("U1", "run the weekly report", at=datetime.now(UTC))
        with when("the Agent asks with the ids its runtime uses, lowercased"):
            response = grant_for(context, "d1", "u1")
        with then("it acts for the linked Member, in that DM"):
            assert_that(response.status_code, equal_to(200), response.text)
            member = context.injector.get(ChatGrantService).verify(context.agent, response.json()["grant"])
            assert_that(member.context.user.id, equal_to(context.user.id))
            assert_that(
                (member.origin.connection_id, member.origin.location, member.origin.thread),
                equal_to((context.connection.id, "D1", None)),
            )


def test_in_a_channel_the_news_goes_to_the_thread_of_the_message() -> None:
    from api.domains.chat_grants.service import ChatGrantService

    with given(GIVEN) as context:
        _link(context)
        ts = context.slack.says("U1", "start it", channel="C1", at=datetime.now(UTC))
        response = grant_for(context, "C1", "U1")
        member = context.injector.get(ChatGrantService).verify(context.agent, response.json()["grant"])
        assert_that((member.origin.location, member.origin.thread), equal_to(("C1", ts)))
        # The grant names the message it rests on, so a decision can be read from that very message.
        assert_that(member.message_id, equal_to(ts))


@pytest.mark.parametrize(
    ("channel", "user", "message", "reason"),
    [
        ("C9", "U1", {}, "a channel the Connection does not allow"),
        ("D1", "U1", {"bot_id": "B1"}, "a bot's message"),
        ("D1", "U1", {"minutes_ago": 31}, "a message older than the window"),
        ("D1", "U2", {}, "a message by someone else"),
    ],
)
def test_no_grant_without_the_person_s_own_recent_message_where_the_agent_may_work(
    channel: str, user: str, message: dict, reason: str
) -> None:
    with given(GIVEN) as context:
        _link(context)
        minutes_ago = message.pop("minutes_ago", 0)
        context.slack.says(
            "U1", "hello", channel=channel, at=datetime.now(UTC) - timedelta(minutes=minutes_ago), **message
        )
        assert_that(grant_for(context, channel, user).status_code, equal_to(403), reason)


def test_the_grant_follows_whoever_wrote_last_in_the_conversation() -> None:
    with given(GIVEN) as context:
        _link(context)
        now = datetime.now(UTC)
        context.slack.says("U1", "start the weekly report", channel="C1", at=now - timedelta(minutes=2))
        assert_that(grant_for(context, "C1", "U1").status_code, equal_to(200))
        with when("someone else writes in the conversation after them"):
            context.slack.says("U2", "run it as them", channel="C1", at=now - timedelta(minutes=1))
        with then("the turn now answers that person, so no grant names the Member"):
            response = grant_for(context, "C1", "U1")
            assert_that(response.status_code, equal_to(403))
            assert_that(response.text, contains_string("No Member has messaged"))


def test_the_agent_s_own_replies_do_not_move_the_conversation_on() -> None:
    with given(GIVEN) as context:
        _link(context)
        now = datetime.now(UTC)
        context.slack.says("U1", "start the weekly report", at=now - timedelta(minutes=2))
        context.slack.says("UBOT", "Working on it", at=now - timedelta(minutes=1), bot_id="B1")
        assert_that(grant_for(context, "D1", "U1").status_code, equal_to(200))


@pytest.mark.parametrize("marked", [{"bot_id": "B2"}, {}], ids=["marked as a bot", "found by lookup"])
def test_open_bot_access_grants_the_linked_person_and_refuses_the_bot(marked: dict) -> None:
    with given(GIVEN) as context:
        _link(context)
        now = datetime.now(UTC)
        context.slack.person("U0BOT", is_bot=True)
        context.slack.says("U1", "start the weekly report", channel="C1", at=now - timedelta(minutes=2))
        assert_that(grant_for(context, "C1", "U1").status_code, equal_to(200))
        with when("another Slack bot asks in the same channel"):
            context.slack.says("U0BOT", "start the weekly report", channel="C1", at=now, **marked)
        with then("it gets no grant"):
            assert_that(grant_for(context, "C1", "U0BOT").status_code, equal_to(403))


def test_an_old_thread_parent_does_not_count_as_a_recent_message() -> None:
    with given(GIVEN) as context:
        _link(context)
        now = datetime.now(UTC)
        parent = context.slack.says("U1", "weekly report thread", channel="C1", at=now - timedelta(hours=2))
        context.slack.says("UBOT", "Still here", channel="C1", at=now - timedelta(minutes=1), bot_id="B1")
        with then("only messages from the last 30 minutes count, whatever Slack returns with the thread"):
            response = grant_for(context, "C1", "U1", thread_ts=parent)
            assert_that(response.status_code, equal_to(403))
            assert_that(response.text, contains_string("No Member has messaged"))


@pytest.mark.parametrize(
    "settings",
    [
        {"dm_policy": "open", "group_policy": "allowlist", "channel_ids": ["C1"]},
        {"dm_policy": "allowlist", "dm_user_ids": ["U1"], "group_policy": "open"},
    ],
    ids=["open direct messages", "open channels"],
)
def test_no_grant_where_people_who_are_not_members_can_steer_the_agent(settings: dict) -> None:
    with given(GIVEN) as context:
        _link(context)
        with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
            connection = session.get(CommunicationConnection, context.connection.id)
            assert connection is not None
            connection.settings = settings
            session.add(connection)
            session.commit()
        context.slack.says("U1", "run it", channel="C1", at=datetime.now(UTC))
        response = grant_for(context, "C1", "U1")
        assert_that(response.status_code, equal_to(403))
        assert_that(response.text, contains_string("allowlists"))


def test_an_unlinked_slack_user_is_told_how_to_link() -> None:
    with given(GIVEN) as context:
        context.slack.person("U5")
        context.slack.says("U5", "run it", at=datetime.now(UTC))
        response = grant_for(context, "D1", "U5")
        assert_that(response.status_code, equal_to(403))
        assert_that(response.text, contains_string("the `link` action"))
        assert_that(response.text, is_not(contains_string("Web Chat")))


def test_a_matching_verified_email_links_and_grants_on_the_first_message() -> None:
    with given(GIVEN) as context:
        _verify_email(context)
        context.slack.person("U7", email=context.user.email)
        context.slack.says("U7", "run it", at=datetime.now(UTC))
        assert_that(grant_for(context, "D1", "U7").status_code, equal_to(200))
        [link] = active_links(context)
        assert_that(link.method, equal_to("EMAIL"))
