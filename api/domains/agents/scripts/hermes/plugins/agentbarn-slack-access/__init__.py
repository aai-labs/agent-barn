"""Scope Slack authorization to the Connection's channel, DM and bot policy.

Hermes' native user allowlist covers both channels and DMs. Its dispatch hooks
run too late to protect attachment fetches, so enforce the Connection policy
at the authorization seam shared by adapter intake and the gateway runner.
"""

import asyncio
import logging
import os
import time
from collections import deque
from dataclasses import dataclass, field
from functools import wraps
from pathlib import Path
from weakref import WeakKeyDictionary

logger = logging.getLogger(__name__)

BOT_MESSAGE_LIMIT = 10
QUIET_SECONDS = 3600
BUSY_CHECK_SECONDS = 1
PAUSE_NOTE = "I'm pausing my chat with other bots in this channel. @mention me in this thread to carry on."
HELD_HEADER = "[Last bot message you did not answer because you had paused. Background for the new message:]"


@dataclass
class _BotChat:
    messages: int = 0
    threads: set[str | None] = field(default_factory=set)
    last_at: float = 0.0
    paused: bool = False
    held: dict[str | None, str] = field(default_factory=dict)


class BotGate:
    """Which Slack bots reach the Agent, and how long they can talk in a channel without a person."""

    def __init__(self, allowed: frozenset[str], mention_text, inline_text):
        self._allowed = allowed
        self._mention_text = mention_text
        self._inline_text = inline_text
        self._chats: dict[tuple[str | None, str], _BotChat] = {}
        self._people: set[tuple[str | None, str]] = set()

    def is_from_bot(self, event) -> bool:
        return event.source.user_id in self._allowed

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
        if self.is_from_bot(event):
            event.allow_gateway_control = False
            return await self._count(adapter, event, key)
        chat = self._chats.get(key)
        if chat and source.thread_id in chat.threads and await self._is_person(adapter, event):
            self._chats.pop(key, None)
            if held := chat.held.get(source.thread_id):
                event.channel_context = "\n\n".join(filter(None, (event.channel_context, f"{HELD_HEADER}\n{held}")))
        return True

    async def _count(self, adapter, event, key) -> bool:
        source = event.source
        now = time.monotonic()
        chat = self._chats.get(key)
        if chat is None or (not chat.paused and now - chat.last_at >= QUIET_SECONDS):
            chat = self._chats[key] = _BotChat()
        chat.last_at = now
        if not chat.paused:
            chat.threads.add(source.thread_id)
            chat.messages += 1
            if chat.messages <= BOT_MESSAGE_LIMIT:
                return True
        name = self._inline_text(source.user_name or "bot")
        chat.held[source.thread_id] = f"{name} (<@{source.user_id}>): {self._inline_text(event.text, max_chars=0)}"
        if chat.paused:
            return False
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


class BotTurns:
    """Gives each bot message a turn of its own.

    Hermes would add it to the running turn or queue it behind one. Both keep the
    identity of whoever started that turn, so a bot could act as a person.
    """

    def __init__(self, start, questions):
        self._start = start
        self._questions = questions
        self._waiting: dict[str, deque] = {}
        self._asked_by: WeakKeyDictionary = WeakKeyDictionary()

    async def run(self, adapter, event, key) -> None:
        if self._answer(adapter, event, key):
            return
        if key in self._waiting:
            self._waiting[key].append(event)
        elif key in adapter._active_sessions:
            self._waiting[key] = deque([event])
            task = asyncio.create_task(self._run_waiting(adapter, key))
            adapter._background_tasks.add(task)
            task.add_done_callback(adapter._background_tasks.discard)
        else:
            await self._begin(adapter, event, key)

    def person_joined(self, adapter, key) -> None:
        """A person wrote into this turn, so its questions are theirs to answer."""
        if task := adapter._session_tasks.get(key):
            self._asked_by.pop(task, None)

    async def _begin(self, adapter, event, key) -> None:
        await self._start(adapter, event)
        if task := adapter._session_tasks.get(key):
            self._asked_by[task] = event.source.user_id

    async def _run_waiting(self, adapter, key) -> None:
        waiting = self._waiting[key]
        try:
            while waiting:
                while key in adapter._active_sessions and not adapter._heal_stale_session_lock(key):
                    await asyncio.sleep(BUSY_CHECK_SECONDS)
                try:
                    await self._begin(adapter, waiting.popleft(), key)
                except Exception:
                    logger.exception("agentbarn-slack-access could not start a bot's turn")
        finally:
            del self._waiting[key]

    def _answer(self, adapter, event, key) -> bool:
        """Pass the message to a question the Agent asked in this bot's own turn, if one is open."""
        task = adapter._session_tasks.get(key)
        if task is None or self._asked_by.get(task) != event.source.user_id:
            return False
        question = self._questions.get_pending_for_session(key, include_choice_prompts=True)
        if question is None:
            return False
        if not self._questions.resolve_text_response_for_session(key, event.text):
            self._questions.resolve_gateway_clarify(question.clarify_id, event.text)
        adapter.resume_typing_for_chat(event.source.chat_id)
        return True


def _is_bot_profile(path: Path) -> bool:
    """Whether this copy is installed in a Bot's profile. Bots can't have Allowed bots."""
    return len(path.parents) > 3 and path.parents[3].name == "profiles"


# The pinned-image hermes_slack_access_driver.py contract guards these private
# Hermes APIs; run it whenever updating the Hermes image.
def register(ctx):
    from gateway.authz_mixin import GatewayAuthorizationMixin, _platform_gate_env  # ty: ignore[unresolved-import]
    from gateway.session import (  # ty: ignore[unresolved-import]
        build_session_key,
        neutralize_untrusted_inline_text,
    )
    from plugins.platforms.slack.adapter import (  # ty: ignore[unresolved-import]
        SlackAdapter,
        _slack_mention_detection_text,
    )
    from tools import clarify_gateway  # ty: ignore[unresolved-import]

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
    bot_ids = os.environ.get("AGENTBARN_SLACK_ALLOWED_BOTS", "") if is_parent else ""
    allowed_bots = frozenset(filter(None, bot_ids.split(",")))
    gate = BotGate(allowed_bots, _slack_mention_detection_text, neutralize_untrusted_inline_text)

    def handles_bots(adapter):
        return is_parent and adapter._owner_profile is None

    def session_key(adapter, source):
        return build_session_key(
            source,
            group_sessions_per_user=adapter.config.extra.get("group_sessions_per_user", True),
            thread_sessions_per_user=adapter.config.extra.get("thread_sessions_per_user", False),
            profile=adapter._session_key_profile(source),
        )

    async def start(adapter, event):
        await super(SlackAdapter, adapter).handle_message(event)

    turns = BotTurns(start, clarify_gateway)

    async def handle_message(adapter, event):
        if event.internal or not handles_bots(adapter):
            return await start(adapter, event)
        source = event.source
        is_bot = gate.is_from_bot(event)
        if is_bot and not adapter._is_sender_authorized(source.user_id, source.chat_type, source.chat_id):
            return
        if not await gate.answers(adapter, event):
            return
        key = session_key(adapter, source)
        if is_bot:
            return await turns.run(adapter, event, key)
        turns.person_joined(adapter, key)
        await start(adapter, event)

    if allowed_bots:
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
