"""Slack Links: who a Slack user is in Agent Barn, so an Agent in Slack can act for them.

Agent Barn never receives Slack's events itself: each Agent's Slack app runs in its pod. What
links a Slack user to a Member is therefore checked with Slack directly, using the Slack
Connection's own bot token: a link code is only spent from a message Slack says that user
wrote, and an email match uses the profile Slack returns for that user.
"""

import hashlib
import json
import logging
import re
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
    SlackLinkCodeMessage,
    SlackLinkCodeRead,
    SlackLinkMethod,
    SlackLinkRead,
    SlackLinkResult,
)
from api.domains.slack_links.repository import SlackIdentity, SlackLinkRepository
from api.domains.users.organization_users.models import OrganizationUser
from api.infrastructure.crypto import decrypt_token
from api.infrastructure.slack.client import SlackClient, SlackFetchError

logger = logging.getLogger(__name__)

CODE_LIFETIME = timedelta(minutes=10)
# Unambiguous characters only, shown as two groups of four: "K7QM-3XPA".
_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_CODE = re.compile(r"\b([A-HJ-NP-Z2-9]{4})-?([A-HJ-NP-Z2-9]{4})\b")
_LINKED = "Linked. In this Slack workspace you are now {name} in Agent Barn."
_NO_CODE = "That code is not valid or has expired. Get a new one under Account → Slack in Agent Barn."
_UNREADABLE = "Agent Barn could not read that message from Slack, so nothing was linked. Try again shortly."


def hash_code(code: str) -> str:
    return hashlib.sha256(code.replace("-", "").upper().encode()).hexdigest()


def _new_code() -> str:
    raw = "".join(secrets.choice(_ALPHABET) for _ in range(8))
    return f"{raw[:4]}-{raw[4:]}"


@dataclass(frozen=True)
class SlackMemberConversation:
    """A linked Member's Slack conversation with an Agent's app, ready to write to."""

    client: SlackClient
    slack_user_id: str


@singleton
class SlackClients:
    """Builds the Slack Web API client for a Connection's tokens; tests replace it."""

    def for_tokens(self, bot_token: str, app_token: str | None) -> SlackClient:
        return SlackClient(bot_token, app_token)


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

    def issue_code(self, organization_id: UUID, context: CurrentUserContext) -> SlackLinkCodeRead:
        membership = self._membership(organization_id, context)
        now = datetime.now(UTC)
        code = _new_code()
        saved = self.repository.create_code(
            organization_id=organization_id,
            membership_id=membership.id,
            code_hash=hash_code(code),
            expires_at=now + CODE_LIFETIME,
            now=now,
        )
        return SlackLinkCodeRead(code=code, expires_at=saved.expires_at)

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

    def spend_code(self, agent: Agent, message: SlackLinkCodeMessage) -> SlackLinkResult:
        """Link the Slack user who sent a link code to this Agent's bot, as Slack reports the message."""
        connection, client = self._slack(agent)
        try:
            found = client.get_message(message.channel_id, message.message_ts, message.thread_ts)
        except SlackFetchError:
            return SlackLinkResult(linked=False, message=_UNREADABLE)
        # Only a person's own message: a bot, an app or an edit by someone else cannot carry a code.
        if not found or found.get("bot_id") or found.get("subtype") or not isinstance(found.get("user"), str):
            return SlackLinkResult(linked=False, message=_NO_CODE)
        codes = [f"{first}-{second}" for first, second in _CODE.findall(str(found.get("text") or "").upper())]
        if not codes:
            return SlackLinkResult(linked=False, message=_NO_CODE)
        identity = self._identity(connection, client, found["user"])
        if identity is None:
            return SlackLinkResult(linked=False, message=_UNREADABLE)
        now = datetime.now(UTC)
        for code in codes:
            link = self.repository.spend_code(
                organization_id=agent.organization_id, code_hash=hash_code(code), identity=identity, now=now
            )
            if link is not None:
                return SlackLinkResult(linked=True, message=_LINKED.format(name=self._member_name(link.membership_id)))
        return SlackLinkResult(linked=False, message=_NO_CODE)

    def recent_message(
        self, agent: Agent, channel_id: str, user_id: str, thread_ts: str | None, since: datetime
    ) -> tuple[CommunicationConnection, dict] | None:
        """The newest message this Slack user wrote in this conversation since a moment, as Slack has it.

        Only a conversation this Agent's app may work in counts: the Connection's DM and channel
        rules apply here too, as the runtime applies them.
        """
        connection, client = self._slack(agent)
        settings = SlackSettings.model_validate(connection.settings)
        if not self._allowed(settings, channel_id, user_id):
            return None
        try:
            messages = client.recent_messages(channel_id, f"{since.timestamp():.6f}", thread_ts)
        except SlackFetchError:
            return None
        own = [
            item
            for item in messages
            if item.get("user") == user_id and not item.get("bot_id") and not item.get("subtype") and item.get("ts")
        ]
        if not own:
            return None
        return connection, max(own, key=lambda item: float(item["ts"]))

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
        bots and deactivated users are never matched by email; they can still link with a code.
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
            identity=SlackIdentity(team_id, self._team_name(client), slack_user_id, self._user_name(user)),
            method=SlackLinkMethod.EMAIL,
            now=datetime.now(UTC),
        )
        return membership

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
        return self.clients.for_tokens(credentials["bot_token"], credentials.get("app_token"))

    def _team_id(self, connection: CommunicationConnection, client: SlackClient) -> str:
        """The workspace the Connection's app is installed in: kept once Slack has said it."""
        if connection.external_workspace_id:
            return connection.external_workspace_id
        try:
            team_id = client.get_workspace()["team_id"]
        except SlackFetchError:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Slack could not be reached") from None
        self.repository.remember_workspace(connection.id, team_id)
        return team_id

    @staticmethod
    def _team_name(client: SlackClient) -> str | None:
        try:
            return client.get_workspace()["team"] or None
        except SlackFetchError:
            return None

    def _identity(self, connection: CommunicationConnection, client: SlackClient, user_id: str) -> SlackIdentity | None:
        try:
            team_id = self._team_id(connection, client)
        except HTTPException:
            return None
        try:
            name = self._user_name(client.get_user(user_id))
        except SlackFetchError:
            name = None
        return SlackIdentity(team_id, self._team_name(client), user_id, name)

    @staticmethod
    def _user_name(user: dict) -> str | None:
        profile = user.get("profile") or {}
        name = profile.get("display_name") or profile.get("real_name") or user.get("name")
        return str(name)[:255] if name else None

    def _member_name(self, membership_id: UUID) -> str:
        return self.repository.member_name(membership_id) or "your Member"
