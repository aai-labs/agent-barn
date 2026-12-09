"""Slack Links: who a Slack user is in Agent Barn, so an Agent in Slack can act for them.

Agent Barn never receives Slack's events itself: each Agent's Slack app runs in its pod. What
links a Slack user to a Member is therefore settled with Slack directly, using the Slack
Connection's own bot token: when a Slack user asks an Agent (or types `/agentbarn link` in an older
app), Agent Barn itself sends the link into that Slack user's direct messages with the app, so only they get it, and an email match uses the
profile Slack returns for that user.
"""

import hashlib
import json
import logging
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import HTTPException, status
from injector import inject, singleton

from api.core.config import Config
from api.domains.agents.models import Agent
from api.domains.auth.models import CurrentUserContext
from api.domains.communications.models import CommunicationConnection
from api.domains.communications.plugins.slack import SlackPlatformPlugin, SlackSettings
from api.domains.communications.repository import CommunicationConnectionRepository
from api.domains.rbac.catalog import PermissionKey
from api.domains.rbac.policy import PermissionPolicy
from api.domains.slack_links.models import (
    SlackCommandReply,
    SlackLinkAsk,
    SlackLinkCommand,
    SlackLinkMethod,
    SlackLinkRead,
    SlackLinkRequestRead,
    SlackLinkToken,
)
from api.domains.slack_links.repository import SlackIdentity, SlackLinkRepository
from api.domains.users.organization_users.models import OrganizationUser
from api.infrastructure.crypto import decrypt_token
from api.infrastructure.slack.client import SlackClient, SlackFetchError

logger = logging.getLogger(__name__)

LINK_LIFETIME = timedelta(minutes=10)
# How recently the person must have asked the Agent: long enough for a turn that works a while first.
ASK_WINDOW = timedelta(minutes=30)
_SENT = (
    "Agent Barn sent you a link in your direct messages with this app. Open it within 10 minutes, signed in "
    "to Agent Barn, to link your Slack account."
)
_DM = (
    "Link your Slack account to Agent Barn so its Agents here can act for you: <{url}|Open Agent Barn to "
    "confirm>. The link works once, for 10 minutes. Don't share it: whoever opens it while signed in becomes "
    "you for these Agents."
)
_NOT_A_PERSON = "Only a person's own Slack account can be linked to Agent Barn."
_UNREACHABLE = "Agent Barn could not reach Slack just now, so nothing was sent. Try again shortly."
_NOT_ASKED = (
    "Agent Barn sends a link only to the person who just asked for it in this conversation, so nothing was "
    "sent. Ask them to ask again here."
)
_NO_DM = (
    "Agent Barn could not send you a direct message from this app, so nothing was sent. Check that the app "
    "can message you, then try again."
)
_GONE = (
    "This link has expired or was already used. For a new one, ask an Agent of the Organization in Slack to "
    "link your Slack account."
)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass(frozen=True)
class SlackMemberConversation:
    """A linked Member's Slack conversation with an Agent's app, ready to write to."""

    client: SlackClient
    slack_user_id: str


@dataclass(frozen=True)
class SlackMemberMessage:
    ts: str
    text: str


@singleton
class SlackClients:
    """Builds the Slack Web API client for a Connection's tokens; tests replace it."""

    def for_tokens(self, bot_token: str, app_token: str | None, api_url: str | None = None) -> SlackClient:
        return SlackClient(bot_token, app_token, api_url=api_url)


def _at_or_after(ts: object, since: datetime) -> bool:
    """Whether a Slack timestamp is a real time no earlier than `since`."""
    try:
        return isinstance(ts, str) and float(ts) >= since.timestamp()
    except ValueError:
        return False


@inject
@singleton
@dataclass
class SlackLinkService:
    repository: SlackLinkRepository
    clients: SlackClients
    connections: CommunicationConnectionRepository
    policy: PermissionPolicy
    config: Config

    # --- the Member's own links ---------------------------------------------------------------

    def _membership(self, organization_id: UUID, context: CurrentUserContext) -> OrganizationUser:
        self.policy.require_organization(context, organization_id, PermissionKey.ORGANIZATION_READ)
        membership = context.user_organization_map.get(organization_id)
        if membership is None:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "You don't have permission for this organization.")
        return membership

    def read_request(
        self, organization_id: UUID, data: SlackLinkToken, context: CurrentUserContext
    ) -> SlackLinkRequestRead:
        """The Slack user a link from Slack would make the signed-in Member, before they confirm."""
        self._membership(organization_id, context)
        request = self.repository.pending_request(organization_id, hash_token(data.token), datetime.now(UTC))
        if request is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, _GONE)
        return SlackLinkRequestRead.model_validate(request, from_attributes=True)

    def confirm(self, organization_id: UUID, data: SlackLinkToken, context: CurrentUserContext) -> SlackLinkRead:
        """Link the signed-in Member to the Slack user Agent Barn sent this link to."""
        membership = self._membership(organization_id, context)
        link = self.repository.spend_request(
            organization_id=organization_id,
            token_hash=hash_token(data.token),
            membership_id=membership.id,
            now=datetime.now(UTC),
        )
        if link is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, _GONE)
        return SlackLinkRead.model_validate(link, from_attributes=True)

    def list_links(self, organization_id: UUID, context: CurrentUserContext) -> list[SlackLinkRead]:
        membership = self._membership(organization_id, context)
        return [
            SlackLinkRead.model_validate(link, from_attributes=True) for link in self.repository.links_of(membership.id)
        ]

    def unlink(self, organization_id: UUID, link_id: UUID, context: CurrentUserContext) -> None:
        membership = self._membership(organization_id, context)
        if not self.repository.unlink(link_id, membership.id, datetime.now(UTC)):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Slack link not found")

    # --- the Agent's side -----------------------------------------------------------------------

    def ask_link(self, agent: Agent, ask: SlackLinkAsk) -> SlackCommandReply:
        """Send a link to the person who asked the Agent for one, once Slack shows they wrote last there.

        The runtime names the conversation and the person its turn answers; the check keeps the link
        from going to someone else, such as whoever started a thread another person then asked in.
        """
        channel_id, user_id = ask.channel_id.upper(), ask.user_id.upper()
        since = datetime.now(UTC) - ASK_WINDOW
        if self.recent_message(agent, channel_id, user_id, ask.thread_ts, since) is None:
            return SlackCommandReply(message=_NOT_ASKED)
        return self.request_link(agent, SlackLinkCommand(user_id=user_id))

    def request_link(self, agent: Agent, command: SlackLinkCommand) -> SlackCommandReply:
        """Send the Slack user the runtime names a one-time link, into their own direct messages.

        They typed `/agentbarn link`, or asked the Agent and `ask_link` checked it. Agent Barn sends the
        link itself, so it reaches that Slack user and nobody else, whoever the runtime names.
        """
        connection, client = self._slack(agent)
        try:
            user = client.get_user(command.user_id)
        except SlackFetchError:
            return SlackCommandReply(message=_UNREACHABLE)
        if user.get("deleted") or user.get("is_bot") or user.get("is_app_user"):
            return SlackCommandReply(message=_NOT_A_PERSON)
        try:
            team_id, team_name = self._workspace(connection, client)
        except SlackFetchError:
            return SlackCommandReply(message=_UNREACHABLE)
        identity = SlackIdentity(team_id, team_name, command.user_id, self._user_name(user))
        token = secrets.token_urlsafe(32)
        now = datetime.now(UTC)
        self.repository.create_request(
            organization_id=agent.organization_id,
            identity=identity,
            token_hash=hash_token(token),
            expires_at=now + LINK_LIFETIME,
            now=now,
        )
        # The secret rides in the fragment, which browsers never send to a server.
        url = f"{self.config.web_app_url.rstrip('/')}/dashboard/{agent.organization_id}/slack-link#{token}"
        try:
            client.post_message(client.open_dm(command.user_id), _DM.format(url=url))
        except Exception:
            logger.warning("Could not send a Slack link to a user of Agent %s", agent.id, exc_info=True)
            return SlackCommandReply(message=_NO_DM)
        return SlackCommandReply(message=_SENT)

    def recent_message(
        self, agent: Agent, channel_id: str, user_id: str, thread_ts: str | None, since: datetime
    ) -> tuple[CommunicationConnection, dict] | None:
        """This Slack user's message, when it is the newest one a person wrote in this conversation since a moment.

        Only the person who wrote last in a conversation is the one its turn answers: a message
        someone else wrote after theirs moves the conversation on to that person. Only a
        conversation this Agent's app may work in counts: the Connection's DM and channel rules
        apply here too, as the runtime applies them.
        """
        connection, client = self._slack(agent)
        settings = SlackSettings.model_validate(connection.settings)
        if not self._allowed(settings, channel_id, user_id):
            return None
        try:
            messages = client.recent_messages(channel_id, f"{since.timestamp():.6f}", thread_ts)
        except SlackFetchError:
            return None
        # Slack returns a thread's parent with its replies however old it is, so the window is checked here too.
        people = [
            item
            for item in messages
            if item.get("user")
            and not item.get("bot_id")
            and not item.get("subtype")
            and _at_or_after(item.get("ts"), since)
        ]
        if not people:
            return None
        newest = max(people, key=lambda item: float(item["ts"]))
        return (connection, newest) if newest.get("user") == user_id else None

    @staticmethod
    def _allowed(settings: SlackSettings, channel_id: str, user_id: str) -> bool:
        if channel_id.startswith("D"):
            return settings.dm_policy == "open" or (
                settings.dm_policy == "allowlist" and user_id in settings.dm_user_ids
            )
        return settings.group_policy == "open" or channel_id in settings.channel_ids

    def member_for(self, agent: Agent, slack_user_id: str) -> OrganizationUser | None:
        """The Member a Slack user of this Agent's workspace is: by their link, or else by a verified email.

        An email match is linked from then on. Guests, other workspaces' users (Slack Connect),
        bots and deactivated users are never matched by email; they can still link by asking an Agent.
        """
        connection, client = self._slack(agent)
        team_id = self._team_id(connection, client)
        link = self.repository.active(agent.organization_id, team_id, slack_user_id)
        if link is not None:
            return self.repository.membership(link.membership_id)
        try:
            user = client.get_user(slack_user_id)
        except SlackFetchError:
            return None
        email = (user.get("profile") or {}).get("email")
        if (
            not isinstance(email, str)
            or user.get("deleted")
            or user.get("is_bot")
            or user.get("is_restricted")
            or user.get("is_ultra_restricted")
            or user.get("team_id") != team_id
        ):
            return None
        membership = self.repository.member_with_verified_email(agent.organization_id, email)
        if membership is None:
            return None
        self.repository.link(
            organization_id=agent.organization_id,
            membership_id=membership.id,
            identity=SlackIdentity(team_id, self._team_name(connection, client), slack_user_id, self._user_name(user)),
            method=SlackLinkMethod.EMAIL,
            now=datetime.now(UTC),
        )
        return membership

    def linked_slack_user(self, organization_id: UUID, team_id: str, membership_id: UUID) -> str | None:
        """The Slack user the Member is linked as in this workspace; never found by email."""
        link = self.repository.link_of_member(organization_id, team_id, membership_id)
        return link.slack_user_id if link is not None else None

    def member_conversation(
        self, agent_id: UUID, connection_id: UUID, membership_id: UUID, channel_id: str
    ) -> SlackMemberConversation | None:
        """Where the Agent may still write to a Member about their work, in a conversation they started.

        Only while the conversation's Connection is still the Agent's Slack Connection, in the same
        workspace, the Member is still linked there, and the Connection's DM and channel rules
        still allow the conversation.
        """
        connection = self.connections.get_active_by_platform_key(agent_id, SlackPlatformPlugin.key)
        # The workspace is forgotten when the credentials change: the new app may be in another one.
        if connection is None or connection.id != connection_id or not connection.external_workspace_id:
            return None
        link = self.repository.link_of_member(
            connection.organization_id, connection.external_workspace_id, membership_id
        )
        if link is None or not self._allowed(
            SlackSettings.model_validate(connection.settings), channel_id, link.slack_user_id
        ):
            return None
        return SlackMemberConversation(self._client(connection), link.slack_user_id)

    def member_message(
        self, agent_id: UUID, connection_id: UUID, membership_id: UUID, channel_id: str, ts: str, thread_ts: str | None
    ) -> SlackMemberMessage | None:
        """A message the Member wrote in a Slack conversation with the Agent's app, as Slack holds it.

        None unless the conversation is still the Member's ([`member_conversation`]) and Slack
        returns that message as the linked Slack user's own (no bot, no subtype such as an edit by
        someone else).
        """
        conversation = self.member_conversation(agent_id, connection_id, membership_id, channel_id)
        if conversation is None:
            return None
        try:
            found = conversation.client.get_message(channel_id, ts, thread_ts)
        except SlackFetchError:
            return None
        if (
            not found
            or found.get("user") != conversation.slack_user_id
            or found.get("bot_id")
            or found.get("subtype")
            or not found.get("ts")
        ):
            return None
        return SlackMemberMessage(ts=str(found["ts"]), text=str(found.get("text") or ""))

    # --- Slack ----------------------------------------------------------------------------------

    def _slack(self, agent: Agent) -> tuple[CommunicationConnection, SlackClient]:
        connection = self.connections.get_active_by_platform_key(agent.id, SlackPlatformPlugin.key)
        if connection is None:
            raise HTTPException(status.HTTP_409_CONFLICT, "This Agent has no Slack connection")
        return connection, self._client(connection)

    def _client(self, connection: CommunicationConnection) -> SlackClient:
        credentials = json.loads(
            decrypt_token(connection.credentials_encrypted, self.config.agent_token_encryption_key)
        )
        # A Custom Slack Connection's calls go to its own server.
        api_url = (connection.settings or {}).get("api_url") or None
        return self.clients.for_tokens(credentials["bot_token"], credentials.get("app_token"), api_url)

    def _team_id(self, connection: CommunicationConnection, client: SlackClient) -> str:
        """The workspace id, kept once Slack has said it; asks Slack only before that."""
        if connection.external_workspace_id:
            return connection.external_workspace_id
        try:
            return self._workspace(connection, client)[0]
        except SlackFetchError:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Slack could not be reached") from None

    def _team_name(self, connection: CommunicationConnection, client: SlackClient) -> str | None:
        try:
            return self._workspace(connection, client)[1]
        except SlackFetchError:
            return None

    def _workspace(self, connection: CommunicationConnection, client: SlackClient) -> tuple[str, str | None]:
        """The id and name of the workspace the Connection's app is installed in, from one `auth.test`.

        The id is kept once Slack has said it, so only the name is lost when Slack can't be
        reached later; before that, an unreachable Slack raises SlackFetchError.
        """
        try:
            workspace = client.get_workspace()
        except SlackFetchError:
            if connection.external_workspace_id:
                return connection.external_workspace_id, None
            raise
        if connection.external_workspace_id:
            return connection.external_workspace_id, workspace["team"] or None
        self.connections.remember_workspace(connection.id, workspace["team_id"])
        return workspace["team_id"], workspace["team"] or None

    @staticmethod
    def _user_name(user: dict) -> str | None:
        profile = user.get("profile") or {}
        name = profile.get("display_name") or profile.get("real_name") or user.get("name")
        return str(name)[:255] if name else None
