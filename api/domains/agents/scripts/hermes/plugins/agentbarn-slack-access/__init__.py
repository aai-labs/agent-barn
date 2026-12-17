"""Scope Slack authorization to the Connection's channel, DM and bot policy.

Hermes' native user allowlist covers both channels and DMs. Its dispatch hooks
run too late to protect attachment fetches, so enforce the Connection policy
at the authorization seam shared by adapter intake and the gateway runner.
"""

import logging
import os
import time
from dataclasses import dataclass, field
from functools import wraps
from pathlib import Path

logger = logging.getLogger(__name__)

BOT_MESSAGE_LIMIT = 10
QUIET_SECONDS = 3600
PAUSE_NOTE = "I'm pausing my chat with other bots in this channel. @mention me in this thread to carry on."


@dataclass
class _BotChat:
    messages: int = 0
    threads: set[str | None] = field(default_factory=set)
    last_at: float = 0.0
    paused: bool = False


class BotGate:
    """Which Slack bots reach the Agent, and how long they can talk in a channel without a person."""

    def __init__(self, allowed: frozenset[str], mention_text):
        self._allowed = allowed
        self._mention_text = mention_text
        self._chats: dict[tuple[str | None, str], _BotChat] = {}
        self._people: set[tuple[str | None, str]] = set()

    async def admits(self, adapter, event, payload) -> bool:
        """Whether a raw Slack message may come in: it is from a person, or an allowed bot in a channel."""
        message = event.get("message") if event.get("subtype") == "message_changed" else event
        if not isinstance(message, dict):
            return True
        channel_id, user_id = event.get("channel", ""), message.get("user") or ""
        team_id = adapter._event_team_id(event, payload)
        agent_id = adapter._team_bot_user_ids.get(team_id) or adapter._bot_user_id
        if user_id and user_id == agent_id:
            return True
        if user_id in self._allowed:
            if channel_id.startswith("D"):
                logger.info("agentbarn-slack-access ignored a direct message from bot %s", user_id)
                return False
            return True
        is_bot = adapter._event_declares_bot_sender(message)
        if not is_bot and self._allowed and user_id:
            is_bot = await adapter._resolve_user_is_bot(user_id, chat_id=channel_id, team_id=team_id)
        if is_bot and agent_id and f"<@{agent_id}>" in self._mention_text(message):
            logger.info(
                "agentbarn-slack-access ignored bot %s in %s: not in Allowed bots",
                user_id or message.get("bot_id"),
                channel_id,
            )
        return not is_bot

    async def answers(self, adapter, event) -> bool:
        """Whether the Agent should answer an admitted message. Counts bots; a person in their thread restarts them."""
        source = event.source
        if event.internal or source.chat_type == "dm":
            return True
        key = (source.scope_id, source.chat_id)
        if source.user_id in self._allowed:
            event.allow_gateway_control = False
            return await self._count(adapter, source, key)
        chat = self._chats.get(key)
        if chat and source.thread_id in chat.threads and await self._is_person(adapter, event):
            self._chats.pop(key, None)
        return True

    async def _count(self, adapter, source, key) -> bool:
        now = time.monotonic()
        chat = self._chats.get(key)
        if chat is None or (not chat.paused and now - chat.last_at >= QUIET_SECONDS):
            chat = self._chats[key] = _BotChat()
        chat.last_at = now
        if chat.paused:
            return False
        chat.threads.add(source.thread_id)
        chat.messages += 1
        if chat.messages <= BOT_MESSAGE_LIMIT:
            return True
        chat.paused = True
        logger.info("agentbarn-slack-access paused bots in %s after %d messages", source.chat_id, BOT_MESSAGE_LIMIT)
        try:
            result = await adapter.send(
                chat_id=source.chat_id, content=PAUSE_NOTE, metadata={"thread_id": source.thread_id}
            )
            if not result.success:
                logger.warning("agentbarn-slack-access could not post the pause note: %s", result.error)
        except Exception:
            logger.exception("agentbarn-slack-access could not post the pause note")
        return False

    async def _is_person(self, adapter, event) -> bool:
        """True only when Slack confirms it. Hermes' own lookup treats a failure as a person."""
        source, raw = event.source, event.raw_message
        if isinstance(raw, dict) and raw.get("_hermes_force_process"):
            return False
        key = (source.scope_id, source.user_id)
        if key in self._people:
            return True
        try:
            client = adapter._get_client(source.chat_id, team_id=source.scope_id)
            user = (await client.users_info(user=source.user_id)).get("user") or {}
        except Exception:
            logger.warning("agentbarn-slack-access could not look up %s", source.user_id, exc_info=True)
            return False
        bot = user.get("is_bot") or user.get("is_workflow_bot") or (user.get("profile") or {}).get("bot_id")
        if not user or bot:
            return False
        self._people.add(key)
        return True


def _is_bot_profile(path: Path) -> bool:
    """Whether this copy is installed in a Bot's profile. Bots can't have Allowed bots."""
    return len(path.parents) > 3 and path.parents[3].name == "profiles"


# The pinned-image hermes_slack_access_driver.py contract guards these private
# Hermes APIs; run it whenever updating the Hermes image.
def register(ctx):
    from gateway.authz_mixin import GatewayAuthorizationMixin, _platform_gate_env  # ty: ignore[unresolved-import]
    from plugins.platforms.slack.adapter import (  # ty: ignore[unresolved-import]
        SlackAdapter,
        _slack_mention_detection_text,
    )

    original = GatewayAuthorizationMixin._is_user_authorized
    private_channels = set()

    async def supported_location(adapter, channel_id, team_id=""):
        # Legacy private channels and group DMs both have G-prefixed IDs.
        # Resolve provider metadata before admission; never infer the kind from G.
        if not channel_id.startswith("G"):
            return channel_id.startswith(("C", "D"))
        if channel_id in private_channels:
            return True
        try:
            result = await adapter._get_client(channel_id, team_id=team_id).conversations_info(channel=channel_id)
            channel = result.get("channel", {})
            if (
                result.get("ok")
                and channel.get("is_mpim") is False
                and (channel.get("is_group") or channel.get("is_channel"))
            ):
                private_channels.add(channel_id)
                return True
        except Exception:
            pass
        return False

    @wraps(original)
    def authorize(self, source, **kwargs):
        if getattr(source.platform, "value", source.platform) != "slack":
            return original(self, source, **kwargs)
        if not source.user_id:
            return False
        if source.chat_type == "dm":
            if not source.chat_id.startswith("D"):
                return False
            policy = _platform_gate_env("AGENTBARN_SLACK_DM_POLICY", "off")
            allowed = _platform_gate_env("AGENTBARN_SLACK_DM_ALLOWED_USERS")
            identity = source.user_id
        elif source.chat_type in {"group", "channel", "forum", "thread"}:
            if not (source.chat_id.startswith("C") or source.chat_id in private_channels):
                return False
            policy = _platform_gate_env("AGENTBARN_SLACK_GROUP_POLICY", "allowlist")
            allowed = _platform_gate_env("SLACK_ALLOWED_CHANNELS")
            identity = source.chat_id
        else:
            return False
        if policy == "open":
            return True
        return policy == "allowlist" and identity in {item.strip() for item in allowed.split(",") if item.strip()}

    GatewayAuthorizationMixin._is_user_authorized = authorize

    is_parent = not _is_bot_profile(Path(__file__).resolve())
    allowed_bots = os.environ.get("AGENTBARN_SLACK_ALLOWED_BOTS", "").split(",") if is_parent else []
    gate = BotGate(frozenset(filter(None, allowed_bots)), _slack_mention_detection_text)

    def handles_bots(adapter):
        return is_parent and adapter._owner_profile is None

    async def handle_message(adapter, event):
        if handles_bots(adapter) and not await gate.answers(adapter, event):
            return
        await super(SlackAdapter, adapter).handle_message(event)

    if is_parent:
        SlackAdapter.handle_message = handle_message

    intake = SlackAdapter._handle_slack_message

    @wraps(intake)
    async def receive(adapter, event, payload=None):
        if event.get("channel_type") == "mpim":
            return
        if not await supported_location(adapter, event.get("channel", ""), adapter._event_team_id(event, payload)):
            return
        if handles_bots(adapter) and not await gate.admits(adapter, event, payload):
            return
        return await intake(adapter, event, payload)

    SlackAdapter._handle_slack_message = receive
    actions = {}

    def guard_action(handler):
        @wraps(handler)
        async def handle(adapter, ack, body, action):
            await ack()
            channel_id = (body.get("channel") or {}).get("id", "")
            if not await supported_location(adapter, channel_id, adapter._event_team_id({}, body)):
                return

            async def acknowledged():
                pass

            return await handler(adapter, acknowledged, body, action)

        return handle

    for name in ("_handle_approval_action", "_handle_slash_confirm_action", "_handle_clarify_action"):
        handler = getattr(SlackAdapter, name)
        guarded = guard_action(handler)
        actions[name] = (handler, guarded)
        setattr(SlackAdapter, name, guarded)

    def restore():
        if GatewayAuthorizationMixin._is_user_authorized is authorize:
            GatewayAuthorizationMixin._is_user_authorized = original
        if SlackAdapter._handle_slack_message is receive:
            SlackAdapter._handle_slack_message = intake
        if SlackAdapter.__dict__.get("handle_message") is handle_message:
            del SlackAdapter.handle_message
        for name, (handler, guarded) in actions.items():
            if getattr(SlackAdapter, name) is guarded:
                setattr(SlackAdapter, name, handler)

    ctx.on_unload(restore)
