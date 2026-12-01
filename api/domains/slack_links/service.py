"""Slack Links: who a Slack user is in Agent Barn, so an Agent in Slack can act for them.

Agent Barn never receives Slack's events itself: each Agent's Slack app runs in its pod. What
links a Slack user to a Member is therefore settled with Slack directly, using the Slack
Connection's own bot token: when the Agent reports that a Slack user asked to link, Agent Barn
itself sends the link into that Slack user's direct messages with the app, so only they get it.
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
from api.domains.communications.plugins.slack import SlackPlatformPlugin
from api.domains.communications.repository import CommunicationConnectionRepository
from api.domains.rbac.catalog import PermissionKey
from api.domains.rbac.policy import PermissionPolicy
from api.domains.slack_links.models import (
    SlackCommandReply,
    SlackLinkCommand,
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
LINK_COMMAND = "/agentbarn link"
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
_NO_DM = (
    "Agent Barn could not send you a direct message from this app, so nothing was sent. Check that the app "
    "can message you, then try again."
)
_GONE = f"This link has expired or was already used. Type {LINK_COMMAND} in Slack for a new one."


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@singleton
class SlackClients:
    """Builds the Slack Web API client for a Connection's tokens; tests replace it."""

    def for_tokens(self, bot_token: str, app_token: str | None, api_url: str | None = None) -> SlackClient:
        return SlackClient(bot_token, app_token, api_url=api_url)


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

    def request_link(self, agent: Agent, command: SlackLinkCommand) -> SlackCommandReply:
        """Send the Slack user who typed `/agentbarn link` a one-time link, into their own direct messages.

        The Agent's runtime only names who typed it. Agent Barn sends the link itself, so it reaches
        that Slack user and nobody else, whoever the runtime names.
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
        self.repository.remember_workspace(connection.id, workspace["team_id"])
        return workspace["team_id"], workspace["team"] or None

    @staticmethod
    def _user_name(user: dict) -> str | None:
        profile = user.get("profile") or {}
        name = profile.get("display_name") or profile.get("real_name") or user.get("name")
        return str(name)[:255] if name else None
