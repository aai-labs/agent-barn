"""Chat grants: an Agent acts for the Member it is chatting with, and for nobody else.

The Agent asks for a grant naming the conversation it is in. A grant is issued only when a
Member's message in that conversation reached the Agent's runtime moments ago, and only for
that Member. Every use rechecks the Member against current state, so removing their
Membership or their access to the Agent stops a grant at once.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

import jwt
from injector import inject, singleton
from jwt import InvalidTokenError

from api.core.config import Config
from api.domains.agents.authorization import AgentAuthorization
from api.domains.agents.models import Agent
from api.domains.auth.models import CredentialClass, CurrentUserContext
from api.domains.auth.service import JWT_ENCODING_ALGORITHM
from api.domains.chat_grants.contract import ChatGrantRejected, ChatOrigin, ChattingMember
from api.domains.chat_grants.models import ChatGrantRead, ChatGrantRequest, SlackConversation
from api.domains.communications.delivery_repository import CommunicationDeliveryRepository
from api.domains.communications.models import NormalizedCommunicationEnvelope
from api.domains.communications.plugins.registry import PlatformPluginRegistry
from api.domains.communications.plugins.web import WebPlatformPlugin
from api.domains.communications.repository import CommunicationConnectionRepository
from api.domains.rbac.catalog import PermissionKey
from api.domains.slack_links.service import SlackLinkService
from api.domains.users.organization_users.repository import OrganizationUserRepository
from api.domains.users.repository import UserRepository

TOKEN_TYPE = "chat_grant"
# How recently the Member's message must have reached the Agent: long enough for a turn
# that works for a while before it acts, short enough that silence ends the authority.
MESSAGE_WINDOW = timedelta(minutes=30)
GRANT_LIFETIME = timedelta(minutes=15)
_SESSION_MARKER = "connection:"
# Where the Agent is not talking with a Member, it can only send the person to where it would be.
_ASK_THERE = (
    "Agent Barn acts only for a Member who asked in Agent Barn Web Chat or in Slack: ask them to make the "
    "request there, or to use the dashboard."
)
_NO_MEMBER = f"No Member has messaged this Agent in this conversation recently. {_ASK_THERE}"
_OPEN = (
    "This Agent acts for Members only while every one of its Connections, and its Bots' and Parent Agent's, "
    "admits only chosen people. {platforms} lets anyone talk to it: ask someone who can edit the Agent to "
    "limit it to allowlists."
)


@inject
@singleton
@dataclass
class ChatGrantService:
    config: Config
    deliveries: CommunicationDeliveryRepository
    users: UserRepository
    memberships: OrganizationUserRepository
    authorization: AgentAuthorization
    slack_links: SlackLinkService
    connections: CommunicationConnectionRepository
    plugins: PlatformPluginRegistry

    def issue(self, agent: Agent, request: ChatGrantRequest, now: datetime | None = None) -> ChatGrantRead:
        now = now or datetime.now(UTC)
        self._only_chosen_people(agent)
        if request.slack is not None:
            user_id, origin, anchor = self._slack_member(agent, request.slack, now)
        else:
            assert request.session_key is not None
            user_id, origin, anchor = self._web_chat_member(agent, request.session_key, now)
        context = self._context(agent, user_id)
        expires_at = now + GRANT_LIFETIME
        grant = jwt.encode(
            {
                "token_type": TOKEN_TYPE,
                "agent_id": str(agent.id),
                "user_id": str(user_id),
                "stamp": context.user.security_stamp,
                "connection_id": str(origin.connection_id),
                "location": origin.location,
                "thread": origin.thread,
                # The message the grant rests on: a delivery id, or a Slack message's timestamp.
                "delivery_id": anchor,
                "iat": int(now.timestamp()),
                "exp": int(expires_at.timestamp()),
                "jti": uuid.uuid4().hex,
            },
            self.config.secret_signing_key,
            algorithm=JWT_ENCODING_ALGORITHM,
        )
        user = context.user
        return ChatGrantRead(
            grant=grant, expires_at=expires_at, member_name=user.full_name or user.email, message_id=anchor
        )

    def _web_chat_member(self, agent: Agent, session_key: str, now: datetime) -> tuple[UUID, ChatOrigin, str]:
        found = self.deliveries.latest_claimed_inbound(
            agent_id=agent.id,
            ordering_key=self._ordering_key(session_key),
            platform_key=WebPlatformPlugin.key,
            since=now - MESSAGE_WINDOW,
        )
        if found is None:
            raise ChatGrantRejected(_NO_MEMBER)
        delivery, connection = found
        envelope = NormalizedCommunicationEnvelope.model_validate(delivery.envelope)
        user_id = self._uuid(envelope.sender.id)
        # A Web Chat conversation belongs to the User it is named after; a sender that
        # disagrees is not a Member's own message.
        if user_id is None or envelope.location.id != str(user_id):
            raise ChatGrantRejected(_NO_MEMBER)
        origin = ChatOrigin(connection.id, envelope.location.id, envelope.location.thread_id)
        return user_id, origin, str(delivery.id)

    def _slack_member(self, agent: Agent, slack: SlackConversation, now: datetime) -> tuple[UUID, ChatOrigin, str]:
        """The linked Member who wrote in this Slack conversation moments ago, as Slack itself reports."""
        # Some runtimes lowercase Slack's ids in their session keys; Slack's own are uppercase.
        channel_id, slack_user_id = slack.channel_id.upper(), slack.user_id.upper()
        found = self.slack_links.recent_message(agent, channel_id, slack_user_id, slack.thread_ts, now - MESSAGE_WINDOW)
        if found is None:
            raise ChatGrantRejected(_NO_MEMBER)
        connection, message = found
        membership = self.slack_links.member_for(agent, slack_user_id)
        if membership is None or membership.user_id is None:
            raise ChatGrantRejected(
                "This Slack user is not linked to a Member of this Agent's Organization. Offer to link their Slack "
                "account: the `link` action has Agent Barn send them a link."
            )
        # In a DM a top-level message has no thread; in a channel the news of its work goes in its thread.
        thread = slack.thread_ts or (None if channel_id.startswith("D") else message["ts"])
        return membership.user_id, ChatOrigin(connection.id, channel_id, thread), message["ts"]

    def verify(self, agent: Agent, grant: str) -> ChattingMember:
        try:
            claims = jwt.decode(grant, self.config.secret_signing_key, algorithms=[JWT_ENCODING_ALGORITHM])
        except InvalidTokenError:
            raise ChatGrantRejected("The chat grant is invalid or has expired") from None
        if claims.get("token_type") != TOKEN_TYPE or claims.get("agent_id") != str(agent.id):
            raise ChatGrantRejected("The chat grant is not for this Agent")
        user_id = self._uuid(claims.get("user_id"))
        connection_id = self._uuid(claims.get("connection_id"))
        if user_id is None or connection_id is None or not isinstance(claims.get("location"), str):
            raise ChatGrantRejected("The chat grant is invalid or has expired")
        context = self._context(agent, user_id)
        # A changed password or signed-out sessions end the grants issued before them.
        if claims.get("stamp") != context.user.security_stamp:
            raise ChatGrantRejected("The chat grant is invalid or has expired")
        thread = claims.get("thread")
        return ChattingMember(
            agent=agent,
            context=context,
            origin=ChatOrigin(
                connection_id=connection_id,
                location=claims["location"],
                thread=thread if isinstance(thread, str) else None,
            ),
            message_id=claims["delivery_id"] if isinstance(claims.get("delivery_id"), str) else None,
        )

    def _context(self, agent: Agent, user_id: UUID) -> CurrentUserContext:
        """The User as a Member of the Agent's Organization who may still work with this Agent."""
        user = self.users.get(user_id)
        membership = self.memberships.get_by_user_id_and_organization_id(user_id, agent.organization_id)
        if user is None or membership is None:
            raise ChatGrantRejected("The Member who sent this message is no longer in the Organization")
        # Sending a Web Chat message needs agent.update; acting on one keeps needing it.
        if not self.authorization.membership_has_permission(membership.id, agent.id, PermissionKey.AGENT_UPDATE):
            raise ChatGrantRejected("The Member who sent this message can no longer work with this Agent")
        return CurrentUserContext(
            user=user,
            credential_class=CredentialClass.CHAT_GRANT,
            # Only the Agent's Organization: a grant never reaches the Member's other Organizations.
            organization_ids=[agent.organization_id],
            user_organization_map={agent.organization_id: membership},
            current_user_organization=membership,
        )

    def _only_chosen_people(self, agent: Agent) -> None:
        """Refuses unless only people the Organization chose can talk to this Agent's runtime.

        Anyone who can talk to the Agent can steer its shell, and its shell can ask for a grant
        naming another conversation. Its Parent Agent and Bots share that runtime, so all of their
        Connections count.
        """
        open_platforms: set[str] = set()
        for connection in self.connections.enabled_in_pod(agent):
            try:
                plugin = self.plugins.require(connection.platform_key)
            except KeyError:
                open_platforms.add(connection.platform_key)
                continue
            if not plugin.admits_only_chosen_people(connection.settings or {}):
                open_platforms.add(plugin.display_name)
        if open_platforms:
            raise ChatGrantRejected(_OPEN.format(platforms=" and ".join(sorted(open_platforms))))

    @staticmethod
    def _ordering_key(session_key: str) -> str:
        _, marker, rest = session_key.partition(_SESSION_MARKER)
        if not marker or rest.count(":") < 2:
            raise ChatGrantRejected(f"This conversation cannot carry a Member's authority. {_ASK_THERE}")
        return rest

    @staticmethod
    def _uuid(value: object) -> UUID | None:
        if not isinstance(value, str):
            return None
        try:
            return UUID(value)
        except ValueError:
            return None
