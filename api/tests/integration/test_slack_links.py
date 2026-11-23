"""Slack Links: a Slack user is linked to a Member by a code they send, or by a verified email."""

import json
import re
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from hamcrest import assert_that, contains_string, equal_to, has_length, is_, none, not_none
from injector import InstanceProvider
from sqlmodel import Session, SQLModel, col, delete, select, update
from starlette.testclient import TestClient

from api.domains.agents.models import AgentStatus
from api.domains.agents.repository import AgentRepository
from api.domains.communications.models import CommunicationConnection
from api.domains.slack_links.models import SlackLink, SlackLinkCode
from api.domains.slack_links.service import SlackClients, SlackLinkService
from api.domains.users.models import User
from api.domains.users.organization_users.models import OrganizationUser
from api.infrastructure.crypto import encrypt_token
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
from api.infrastructure.slack.errors import SlackFetchError
from api.ingest_app import create_ingest_app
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
from api.tests.steps.organization import there_is_an_organization_with_user_and_access_token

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
        return [
            message
            for (channel, ts), message in self.messages.items()
            if channel == channel_id and float(ts) >= float(oldest)
        ]

    def post_message(self, channel_id: str, text: str, thread_ts: str | None = None) -> str:
        if self.post_error:
            raise SlackFetchError(f"chat.postMessage error: {self.post_error}")
        self.posted.append((channel_id, thread_ts, text))
        return f"1790{len(self.posted):06d}.000100"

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

    def for_tokens(self, bot_token: str, app_token: str | None):  # type: ignore[override]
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
        settings={"dm_policy": "open", "group_policy": "allowlist", "channel_ids": ["C1"]},
    )
    context.injector.get(PostgresRepositoryDelegate).save(connection)
    context.connection = connection
    context.slack = FakeSlack()
    context.injector.binder.bind(SlackClients, to=InstanceProvider(_Clients(context.slack)))
    context.ingest_client = TestClient(create_ingest_app(injector=context.injector))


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


def new_code(context) -> str:
    response = context.client.post(links_url(context) + "/codes", headers=auth(context))
    assert_that(response.status_code, equal_to(201), response.text)
    return response.json()["code"]


def spend(context, ts: str, channel: str = "D1", thread_ts: str | None = None):
    body = {"channel_id": channel, "message_ts": ts, **({"thread_ts": thread_ts} if thread_ts else {})}
    return context.ingest_client.post(
        f"/ingest/v1/agents/{context.agent.id}/slack-links",
        headers={"Authorization": f"Bearer {INGEST_KEY}"},
        json=body,
    )


def active_links(context) -> list[SlackLink]:
    with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
        return list(session.exec(select(SlackLink).where(col(SlackLink.unlinked_at).is_(None))))


def service(context) -> SlackLinkService:
    return context.injector.get(SlackLinkService)


# --- codes ------------------------------------------------------------------------------------------------------


def test_a_code_sent_to_the_agent_links_the_slack_user_who_sent_it() -> None:
    with given(GIVEN) as context:
        code = new_code(context)
        assert_that(re.fullmatch(r"[A-Z2-9]{4}-[A-Z2-9]{4}", code), not_none())
        context.slack.person("U1")
        ts = context.slack.says("U1", f"link {code.lower().replace('-', '')}")
        with when("the Agent reports the message"):
            response = spend(context, ts)
        with then("Agent Barn read it from Slack and linked that Slack user to the Member"):
            assert_that(response.status_code, equal_to(200), response.text)
            assert_that(response.json()["linked"], is_(True))
            [link] = active_links(context)
            assert_that(
                (link.slack_team_id, link.slack_user_id, link.membership_id, link.method, link.slack_team_name),
                equal_to((TEAM, "U1", context.organization_user.id, "CODE", "Acme")),
            )
        with then("the code is spent and the workspace is remembered on the Connection"):
            assert_that(spend(context, ts).json()["linked"], is_(False))
            with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
                stored = session.get(CommunicationConnection, context.connection.id)
                assert stored is not None
                assert_that(stored.external_workspace_id, equal_to(TEAM))


@pytest.mark.parametrize(
    ("extra", "text"),
    [
        ({"bot_id": "B1"}, "{code}"),
        ({"subtype": "message_changed"}, "{code}"),
        ({}, "no code here"),
    ],
)
def test_only_a_person_s_own_message_holding_the_code_links(extra: dict, text: str) -> None:
    with given(GIVEN) as context:
        code = new_code(context)
        context.slack.person("U1")
        ts = context.slack.says("U1", text.format(code=code), **extra)
        assert_that(spend(context, ts).json()["linked"], is_(False))
        assert_that(active_links(context), has_length(0))


def test_a_message_slack_does_not_have_links_nothing() -> None:
    with given(GIVEN) as context:
        new_code(context)
        assert_that(spend(context, "1779000099.000100").json()["linked"], is_(False))


def test_an_expired_or_replaced_code_does_not_link() -> None:
    with given(GIVEN) as context:
        replaced = new_code(context)
        current = new_code(context)
        context.slack.person("U1")
        assert_that(spend(context, context.slack.says("U1", replaced)).json()["linked"], is_(False))
        with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
            session.exec(update(SlackLinkCode).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
            session.commit()
        assert_that(spend(context, context.slack.says("U1", current)).json()["linked"], is_(False))


def test_relinking_ends_the_earlier_link_of_the_slack_user_and_of_the_member() -> None:
    with given(GIVEN) as context:
        for user in ("U1", "U2"):
            context.slack.person(user)
            assert_that(spend(context, context.slack.says(user, new_code(context))).json()["linked"], is_(True))
        [link] = active_links(context)
        assert_that(link.slack_user_id, equal_to("U2"))


def test_a_wrong_agent_key_is_refused() -> None:
    with given(GIVEN) as context:
        response = context.ingest_client.post(
            f"/ingest/v1/agents/{context.agent.id}/slack-links",
            headers={"Authorization": "Bearer wrong"},
            json={"channel_id": "D1", "message_ts": "1779000000.000100"},
        )
        assert_that(response.status_code, equal_to(401))


# --- the Member's own links -----------------------------------------------------------------------------------


def test_a_member_lists_and_unlinks_only_their_own_links() -> None:
    with given(GIVEN) as context:
        context.slack.person("U1")
        spend(context, context.slack.says("U1", new_code(context)))
        listed = context.client.get(links_url(context), headers=auth(context)).json()
        assert_that([(item["slack_user_id"], item["method"]) for item in listed], equal_to([("U1", "CODE")]))
        assert_that(
            context.client.delete(links_url(context) + f"/{uuid4()}", headers=auth(context)).status_code,
            equal_to(404),
        )
        assert_that(
            context.client.delete(links_url(context) + f"/{listed[0]['id']}", headers=auth(context)).status_code,
            equal_to(204),
        )
        assert_that(active_links(context), has_length(0))


def test_another_organization_is_forbidden() -> None:
    with given(GIVEN) as context:
        url = f"/api/v1/organizations/{uuid4()}/slack-links"
        assert_that(context.client.get(url, headers=auth(context)).status_code, equal_to(403))
        assert_that(context.client.post(url + "/codes", headers=auth(context)).status_code, equal_to(403))


def test_leaving_the_organization_removes_the_link() -> None:
    with given(GIVEN) as context:
        context.slack.person("U1")
        spend(context, context.slack.says("U1", new_code(context)))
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


def test_a_link_code_message_is_reported_by_channel_and_timestamp_only() -> None:
    with given(GIVEN) as context:
        response = context.ingest_client.post(
            f"/ingest/v1/agents/{context.agent.id}/slack-links",
            headers={"Authorization": f"Bearer {INGEST_KEY}"},
            json={"channel_id": "D1", "message_ts": "1779000000.000100", "user_id": "U1"},
        )
        assert_that(response.status_code, equal_to(422))
        assert_that(response.text, contains_string("user_id"))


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
    assert_that(spend(context, context.slack.says(user, new_code(context))).json()["linked"], is_(True))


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


def test_an_unlinked_slack_user_is_told_how_to_link() -> None:
    with given(GIVEN) as context:
        context.slack.person("U5")
        context.slack.says("U5", "run it", at=datetime.now(UTC))
        response = grant_for(context, "D1", "U5")
        assert_that(response.status_code, equal_to(403))
        assert_that(response.text, contains_string("Account → Slack"))


def test_a_matching_verified_email_links_and_grants_on_the_first_message() -> None:
    with given(GIVEN) as context:
        _verify_email(context)
        context.slack.person("U7", email=context.user.email)
        context.slack.says("U7", "run it", at=datetime.now(UTC))
        assert_that(grant_for(context, "D1", "U7").status_code, equal_to(200))
        [link] = active_links(context)
        assert_that(link.method, equal_to("EMAIL"))
