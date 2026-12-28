"""An Agent acts for the Member it is chatting with: grants come only from a Member's recent message."""

from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID, uuid4

import pytest
from fastapi import Depends, FastAPI, status
from fastapi_injector import attach_injector
from hamcrest import assert_that, calling, contains_string, equal_to, raises
from sqlalchemy import text
from sqlmodel import Session, col, delete, select
from starlette.testclient import TestClient

from api.domains.agents.models import AgentStatus
from api.domains.agents.repository import AgentRepository
from api.domains.auth.models import CredentialClass
from api.domains.chat_grants.contract import CHAT_GRANT_HEADER, ChatGrantRejected, ChattingMember, chatting_member
from api.domains.chat_grants.models import ChatGrantRequest
from api.domains.chat_grants.service import ChatGrantService
from api.domains.communications.delivery_repository import CommunicationDeliveryRepository
from api.domains.communications.models import CommunicationConnection, CommunicationDelivery
from api.domains.rbac.catalog import OrganizationRole
from api.domains.users.models import User
from api.domains.users.organization_users.models import OrganizationUser
from api.infrastructure.crypto import encrypt_token
from api.infrastructure.postgres.repository import PostgresRepositoryDelegate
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
from api.tests.steps.organization import there_is_an_organization_with_user_and_access_token
from api.tests.steps.user import there_is_a_user

_KEY = "test-ingest-key-chat"
_GIVEN = [
    set_env_variable({"AGENT_TOKEN_ENCRYPTION_KEY": TEST_ENCRYPTION_KEY}),
    prepare_injector(modules=[MockK8sModule(), MockLiteLLMModule()]),
    prepare_api_server(),
    create_test_client(),
    database_repo_is_ready(),
    database_is_clean(),
    there_is_an_organization_with_user_and_access_token(),
    use_org_for_auth(),
]


def an_agent_with_an_ingest_key(key: str = _KEY):
    def step(context):
        there_is_an_agent(status=AgentStatus.RUNNING)(context)
        repository = context.injector.get(AgentRepository)
        agent = repository.get_by_id(context.agent.id)
        assert agent is not None
        agent.ingest_key_encrypted = encrypt_token(key, TEST_ENCRYPTION_KEY)
        repository.save(agent)
        context.agent = agent
        context.ingest_client = TestClient(create_internal_app(injector=context.injector))

    return step


def send_and_claim(context, text: str = "start the weekly report", thread_id: str = "thread-a") -> str:
    """A Member sends a Web Chat message and the Agent's runtime picks it up; returns its session key."""
    response = context.client.post(
        f"/api/v1/organizations/{context.organization.id}/agents/{context.agent.id}/web-chat/messages",
        headers={"Authorization": f"Bearer {context.access_token}"},
        json={"text": text, "thread_id": thread_id},
    )
    assert_that(response.status_code, equal_to(status.HTTP_202_ACCEPTED))
    claimed = context.injector.get(CommunicationDeliveryRepository).claim_next_inbound(agent_id=context.agent.id)
    assert claimed is not None
    return f"connection:{claimed.connection_id}:{context.user.id}:{thread_id}"


def request_grant(context, session_key: str, key: str = _KEY):
    return context.ingest_client.post(
        f"/ingest/v1/agents/{context.agent.id}/chat-grants",
        headers={"Authorization": f"Bearer {key}"},
        json={"session_key": session_key},
    )


def verify(context, grant: str) -> ChattingMember:
    return context.injector.get(ChatGrantService).verify(context.agent, grant)


def test_a_grant_acts_for_the_member_who_just_messaged_and_only_in_their_organization():
    with given([*_GIVEN, an_agent_with_an_ingest_key()]) as context:
        session_key = send_and_claim(context)
        with when("the Agent asks for a grant for that conversation, under the runtime's session prefix"):
            response = request_grant(context, f"agent:main:{session_key}")
        with then("it acts for the sender, in the Agent's Organization only"):
            assert_that(response.status_code, equal_to(status.HTTP_200_OK))
            member = verify(context, response.json()["grant"])
            assert_that(member.context.user.id, equal_to(context.user.id))
            assert_that(member.context.credential_class, equal_to(CredentialClass.CHAT_GRANT))
            assert_that(member.context.organization_ids, equal_to([context.organization.id]))
            assert_that(member.origin.location, equal_to(str(context.user.id)))
            assert_that(member.origin.thread, equal_to("thread-a"))
            assert_that(response.json()["member_name"], equal_to(context.user.full_name or context.user.email))


def test_no_grant_without_a_recent_message_the_runtime_picked_up():
    with given([*_GIVEN, an_agent_with_an_ingest_key()]) as context:
        session_key = send_and_claim(context)
        with then("another conversation has no Member to act for"):
            other = session_key.rsplit(":", 1)[0] + ":thread-b"
            refused = request_grant(context, other)
            assert_that(refused.status_code, equal_to(status.HTTP_403_FORBIDDEN))
            assert_that(refused.json()["detail"], contains_string("ask them to make the request there"))
        with then("a session key that names no conversation is refused, saying where to ask instead"):
            refused = request_grant(context, "cron:weekly")
            assert_that(refused.status_code, equal_to(status.HTTP_403_FORBIDDEN))
            assert_that(refused.json()["detail"], contains_string("Agent Barn Web Chat or in Slack"))
        with when("the message is older than the window"):
            with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
                for delivery in session.exec(select(CommunicationDelivery)).all():
                    delivery.claimed_at = datetime.now(UTC) - timedelta(minutes=31)
                    session.add(delivery)
                session.commit()
        with then("silence has ended the authority"):
            assert_that(request_grant(context, session_key).status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_a_message_waiting_for_the_runtime_grants_nothing():
    with given([*_GIVEN, an_agent_with_an_ingest_key()]) as context:
        context.client.post(
            f"/api/v1/organizations/{context.organization.id}/agents/{context.agent.id}/web-chat/messages",
            headers={"Authorization": f"Bearer {context.access_token}"},
            json={"text": "not picked up yet", "thread_id": "thread-a"},
        )
        with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
            connection_id = session.exec(select(CommunicationDelivery.connection_id)).one()
        session_key = f"connection:{connection_id}:{context.user.id}:thread-a"
        assert_that(request_grant(context, session_key).status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_only_the_agent_s_own_key_asks_and_a_grant_is_only_for_that_agent():
    with given([*_GIVEN, an_agent_with_an_ingest_key()]) as context:
        session_key = send_and_claim(context)
        assert_that(
            request_grant(context, session_key, key="wrong").status_code, equal_to(status.HTTP_401_UNAUTHORIZED)
        )
        grant = request_grant(context, session_key).json()["grant"]
        first = context.agent
        there_is_an_agent(status=AgentStatus.RUNNING)(context)
        assert_that(
            calling(context.injector.get(ChatGrantService).verify).with_args(context.agent, grant),
            raises(ChatGrantRejected),
        )
        context.agent = first


def test_a_grant_stops_when_the_member_leaves_or_their_sessions_are_reset():
    with given([*_GIVEN, an_agent_with_an_ingest_key()]) as context:
        grant = request_grant(context, send_and_claim(context)).json()["grant"]
        other = request_grant(context, send_and_claim(context, text="again", thread_id="thread-b")).json()["grant"]
        engine = context.injector.get(PostgresRepositoryDelegate).engine

        def set_stamp(stamp: str) -> None:
            with Session(engine) as session:
                user = session.get(User, context.user.id)
                assert user is not None
                user.security_stamp = stamp
                session.add(user)
                session.commit()

        with when("the Member's sessions are reset, as a password change does"):
            original = context.user.security_stamp
            set_stamp("reset")
        with then("the grant no longer works"):
            assert_that(calling(verify).with_args(context, grant), raises(ChatGrantRejected))
        with when("the stamp is back but the Member leaves the Organization"):
            set_stamp(original)
            assert_that(verify(context, other).context.user.id, equal_to(context.user.id))
            with Session(engine) as session:
                session.exec(delete(OrganizationUser).where(col(OrganizationUser.user_id) == context.user.id))
                session.commit()
        with then("that grant no longer works either"):
            assert_that(calling(verify).with_args(context, other), raises(ChatGrantRejected))


def test_an_expired_grant_is_refused():
    with given([*_GIVEN, an_agent_with_an_ingest_key()]) as context:
        session_key = send_and_claim(context)
        service = context.injector.get(ChatGrantService)
        stale = service.issue(
            context.agent, ChatGrantRequest(session_key=session_key), now=datetime.now(UTC) - timedelta(minutes=16)
        )
        assert_that(calling(verify).with_args(context, stale.grant), raises(ChatGrantRejected))


def test_a_grant_is_not_a_sign_in_token():
    with given([*_GIVEN, an_agent_with_an_ingest_key()]) as context:
        grant = request_grant(context, send_and_claim(context)).json()["grant"]
        response = context.client.get(
            f"/api/v1/organizations/{context.organization.id}/agents", headers={"Authorization": f"Bearer {grant}"}
        )
        assert_that(response.status_code, equal_to(status.HTTP_401_UNAUTHORIZED))


def test_routes_that_need_a_member_refuse_requests_without_a_grant():
    with given([*_GIVEN, an_agent_with_an_ingest_key()]) as context:
        app = FastAPI()
        attach_injector(app, context.injector)

        @app.get("/agents/{agent_id}/whoami")
        def whoami(member: Annotated[ChattingMember, Depends(chatting_member)]) -> dict[str, str]:
            return {"user_id": str(member.context.user.id)}

        client = TestClient(app)
        url = f"/agents/{context.agent.id}/whoami"
        headers = {"Authorization": f"Bearer {_KEY}"}
        grant = request_grant(context, send_and_claim(context)).json()["grant"]
        with then("no grant, a forged grant and a valid grant"):
            assert_that(client.get(url, headers=headers).status_code, equal_to(status.HTTP_403_FORBIDDEN))
            forged = client.get(url, headers={**headers, CHAT_GRANT_HEADER: "forged"})
            assert_that(forged.status_code, equal_to(status.HTTP_403_FORBIDDEN))
            valid = client.get(url, headers={**headers, CHAT_GRANT_HEADER: grant})
            assert_that(valid.status_code, equal_to(status.HTTP_200_OK))
            assert_that(UUID(valid.json()["user_id"]), equal_to(context.user.id))


def lose_agent_update(context) -> None:
    """The Member stays in the Organization but can no longer work with the Agent."""
    with context.injector.get(PostgresRepositoryDelegate).engine.begin() as connection:
        connection.execute(
            text("UPDATE user_organization SET role = 'MEMBER' WHERE user_id = :user_id"), {"user_id": context.user.id}
        )
        connection.execute(text("DELETE FROM agent_access WHERE agent_id = :agent_id"), {"agent_id": context.agent.id})
        connection.execute(
            text("UPDATE agent SET general_access_role_id = NULL WHERE id = :agent_id"), {"agent_id": context.agent.id}
        )


def test_a_member_who_can_no_longer_update_the_agent_gets_no_grant_and_cannot_use_one():
    with given([*_GIVEN, an_agent_with_an_ingest_key()]) as context:
        app = FastAPI()
        attach_injector(app, context.injector)

        @app.get("/agents/{agent_id}/whoami")
        def whoami(member: Annotated[ChattingMember, Depends(chatting_member)]) -> dict[str, str]:
            return {"user_id": str(member.context.user.id)}

        client = TestClient(app)
        session_key = send_and_claim(context)
        grant = request_grant(context, session_key).json()["grant"]
        use = {"Authorization": f"Bearer {_KEY}", CHAT_GRANT_HEADER: grant}
        assert_that(client.get(f"/agents/{context.agent.id}/whoami", headers=use).status_code, equal_to(200))
        with when("the Member loses agent.update on the Agent"):
            lose_agent_update(context)
        with then("no new grant is issued for their message"):
            assert_that(request_grant(context, session_key).status_code, equal_to(status.HTTP_403_FORBIDDEN))
        with then("the grant they had stops working"):
            used = client.get(f"/agents/{context.agent.id}/whoami", headers=use)
            assert_that(used.status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_a_message_whose_sender_is_not_the_conversation_s_member_grants_nothing():
    with given([*_GIVEN, an_agent_with_an_ingest_key()]) as context:
        session_key = send_and_claim(context)
        conversation_owner = context.user
        there_is_a_user(
            email=f"admin-{uuid4()}@example.com", role=OrganizationRole.ADMIN, organization_id=context.organization.id
        )(context)
        another_member, context.user = context.user, conversation_owner
        with when("the message names another Member, who may work with the Agent, as its sender"):
            with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
                delivery = session.exec(select(CommunicationDelivery)).one()
                envelope = dict(delivery.envelope)
                envelope["sender"] = {**envelope["sender"], "id": str(another_member.id)}
                delivery.envelope = envelope
                session.add(delivery)
                session.commit()
        with then("it carries no Member's authority"):
            assert_that(request_grant(context, session_key).status_code, equal_to(status.HTTP_403_FORBIDDEN))


def test_a_grant_names_the_message_it_rests_on():
    with given([*_GIVEN, an_agent_with_an_ingest_key()]) as context:
        response = request_grant(context, send_and_claim(context))
        with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
            delivery_id = session.exec(select(CommunicationDelivery.id)).one()
        assert_that(response.json()["message_id"], equal_to(str(delivery_id)))


def _connect(context, platform_key: str, settings: dict, agent_id: UUID | None = None, enabled: bool = True) -> None:
    connection = CommunicationConnection(
        organization_id=context.organization.id,
        agent_id=agent_id or context.agent.id,
        platform_key=platform_key,
        display_name=platform_key,
        credentials_encrypted=encrypt_token("{}", TEST_ENCRYPTION_KEY),
        settings=settings,
        enabled=enabled,
    )
    context.injector.get(PostgresRepositoryDelegate).save(connection)


@pytest.mark.parametrize(
    ("platform_key", "settings", "granted"),
    [
        ("telegram", {"group_policy": "allowlist", "dm_policy": "off"}, True),
        ("telegram", {"group_policy": "allowlist", "dm_policy": "open"}, False),
        ("slack", {"group_policy": "open", "dm_policy": "off"}, False),
        ("slack", {"group_policy": "allowlist", "dm_policy": "off", "bot_policy": "allowlist"}, True),
        ("slack", {"group_policy": "allowlist", "dm_policy": "off", "bot_policy": "open"}, True),
        ("teams", {"group_policy": "allowlist", "dm_policy": "open"}, False),
        ("whatsapp", {"group_policy": "off", "dm_policy": "allowlist"}, True),
        ("whatsapp", {"group_policy": "open", "dm_policy": "off"}, False),
        ("discord", {"allow_all_users": False}, True),
        ("discord", {"allow_all_users": True}, False),
        ("email", {"sender_policy": "allowlist"}, True),
        ("email", {"sender_policy": "open"}, False),
    ],
)
def test_a_connection_anyone_can_talk_to_stops_grants_in_every_conversation(
    platform_key: str, settings: dict, granted: bool
):
    with given([*_GIVEN, an_agent_with_an_ingest_key()]) as context:
        session_key = send_and_claim(context)
        with when("the Agent also has a Connection on another platform"):
            _connect(context, platform_key, settings)
        response = request_grant(context, session_key)
        with then("anyone it lets in could steer the Agent into another conversation, so no grant is issued"):
            assert_that(response.status_code, equal_to(200 if granted else 403), response.text)
            if not granted:
                assert_that(response.text, contains_string("allowlists"))


def test_a_bot_s_open_connection_stops_its_parent_agent_s_grants_until_it_is_disabled():
    with given([*_GIVEN, an_agent_with_an_ingest_key()]) as context:
        session_key = send_and_claim(context)
        parent = context.agent
        there_is_an_agent(status=AgentStatus.RUNNING, parent_agent_id=parent.id, bot_slot=1)(context)
        bot, context.agent = context.agent, parent
        with when("a Bot sharing the Agent's runtime lets anyone message it"):
            _connect(context, "telegram", {"group_policy": "allowlist", "dm_policy": "open"}, agent_id=bot.id)
        assert_that(request_grant(context, session_key).status_code, equal_to(403))
        with when("that Connection is disabled"):
            with Session(context.injector.get(PostgresRepositoryDelegate).engine) as session:
                session.connection().execute(
                    text("UPDATE communication_connection SET enabled = false WHERE agent_id = :bot"),
                    {"bot": bot.id},
                )
                session.commit()
        assert_that(request_grant(context, session_key).status_code, equal_to(200))
