"""Scope Slack authorization to the Connection's channel, DM and bot policy.

Hermes' native user allowlist covers both channels and DMs. Its dispatch hooks
run too late to protect attachment fetches, so enforce the Connection policy
at the authorization seam shared by adapter intake and the gateway runner.
"""

import asyncio
import json
import logging
import os
import sys
import threading
import time
import urllib.request
from collections import deque
from dataclasses import dataclass, field
from functools import partial, wraps
from pathlib import Path
from weakref import WeakKeyDictionary


class _ProfileLogger(logging.LoggerAdapter):
    def process(self, msg, kwargs):
        return f"{msg} [profile {_profile_of(Path(__file__).resolve()) or 'main'}]", kwargs


logger = _ProfileLogger(logging.getLogger(__name__), {})

BOT_MESSAGE_LIMIT = 100
QUIET_SECONDS = 3600
BUSY_CHECK_SECONDS = 1
CHECK_SECONDS = 15
CHECK_FAILURE_LIMIT = 10
CHECK_MESSAGES = 30
CHECK_TEXT_CHARS = 2000
CHECK_SENDER_CHARS = 200
VERDICTS = {"progress", "finished", "stuck"}
REVIEW_THREAD = "bg-review"
PAUSE_NOTE = "I'm pausing my chat with other bots in this channel. @mention me in this thread to carry on."
IDENTITY_NAMES = ("AGENT_ID", "INGEST_URL", "INGEST_API_KEY")


@dataclass
class _BotChat:
    """A channel's bot messages since a person last wrote to the Agent there."""

    opener: dict | None = None
    opener_thread: str | None = None
    lines: list[dict] = field(default_factory=list)
    messages: int = 0
    failures: int = 0
    threads: set[str | None] = field(default_factory=set)
    last_at: float = 0.0
    paused: bool = False
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class BotGate:
    """Which Slack bots reach the Agent, and how long they can talk in a channel without a person."""

    def __init__(self, policy: str, allowed: frozenset[str], mention_text, inline_text, check):
        self._open = policy == "open"
        self._allowed = allowed if policy == "allowlist" else frozenset()
        self._admitted: set[str] = set()
        self._mention_text = mention_text
        self._inline_text = inline_text
        self._check = check
        self._chats: dict[tuple[str, str], _BotChat] = {}
        self._people: set[tuple[str | None, str]] = set()

    def is_from_bot(self, event) -> bool:
        return self.is_bot_user(event.source.user_id)

    def is_bot_user(self, user_id) -> bool:
        return user_id in self._allowed or user_id in self._admitted

    async def admits(self, adapter, event, payload) -> bool:
        """Whether a raw Slack message may come in: it is from a person, or a bot Bot access lets in, in a channel."""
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
        if not is_bot and (self._allowed or self._open) and user_id:
            is_bot = await adapter._resolve_user_is_bot(user_id, chat_id=channel_id, team_id=team_id)
        if is_bot and self._open and user_id:
            if channel_id.startswith("D"):
                logger.info("agentbarn-slack-access ignored a direct message from bot %s", user_id)
                return False
            self._admitted.add(user_id)
            return True
        if is_bot and agent_id and f"<@{agent_id}>" in self._mention_text(message):
            logger.info(
                "agentbarn-slack-access ignored bot %s in %s: Bot access doesn't let it in",
                user_id or message.get("bot_id"),
                channel_id,
            )
        return not is_bot

    async def answers(self, adapter, event, *, expected=False) -> bool:
        """Whether the Agent should answer an admitted message. `expected`: it answers the Agent's own question."""
        source = event.source
        if event.internal or source.chat_type == "dm":
            return True
        key = (source.scope_id or "", source.chat_id)
        if self.is_from_bot(event):
            event.allow_gateway_control = False
            return await self._answers_bot(adapter, event, key, expected)
        chat = self._current(key)
        starts_over = chat is None or not chat.messages or source.thread_id in chat.threads
        if starts_over and await self._is_person(adapter, event):
            self._chats[key] = _BotChat(opener=self._line("person", event), opener_thread=source.thread_id)
        return True

    def heard_agent(self, scope_id, chat_id, thread_id, text) -> None:
        """Remember the Agent's reply, if it belongs to the conversation the check reads."""
        chat = self._chats.get((scope_id or "", chat_id))
        if chat and text and (thread_id in chat.threads or thread_id == chat.opener_thread):
            chat.lines.append({"role": "agent", "text": text[:CHECK_TEXT_CHARS], "thread": thread_id or ""})

    def _current(self, key) -> _BotChat | None:
        chat = self._chats.get(key)
        if chat and chat.messages and not chat.paused and time.monotonic() - chat.last_at >= QUIET_SECONDS:
            return None
        return chat

    async def _answers_bot(self, adapter, event, key, expected) -> bool:
        while True:
            chat = self._current(key)
            if chat is None:
                chat = self._chats[key] = _BotChat()
            async with chat.lock:
                if self._chats.get(key) is not chat:
                    continue
                verdict = await self._judge(chat, event, expected)
                if self._chats.get(key) is not chat:
                    continue
                if verdict == "progress":
                    return True
                if verdict == "stuck" and not chat.paused:
                    await self._pause(adapter, event.source, chat)
                return False

    async def _judge(self, chat, event, expected) -> str:
        chat.last_at = time.monotonic()
        chat.threads.add(event.source.thread_id)
        if chat.paused:
            return "stuck"
        line, earlier = self._line("bot", event), list(chat.lines)
        chat.lines.append(line)
        chat.messages += 1
        if chat.messages > BOT_MESSAGE_LIMIT:
            return "stuck"
        if chat.messages == 1 or expected:
            return "progress"
        opener = [chat.opener] if chat.opener else []
        room = CHECK_MESSAGES - len(opener) - 1
        verdict = await self._ask([*opener, *earlier[-room:], line])
        if verdict is None:
            chat.failures += 1
            return "stuck" if chat.failures >= CHECK_FAILURE_LIMIT else "progress"
        chat.failures = 0
        return verdict

    async def _ask(self, messages) -> str | None:
        try:
            verdict = await asyncio.wait_for(asyncio.to_thread(self._check, messages), CHECK_SECONDS)
        except Exception as error:
            logger.warning("agentbarn-slack-access could not check a bot conversation: %r", error)
            return None
        return verdict if verdict in VERDICTS else None

    async def _pause(self, adapter, source, chat) -> None:
        chat.paused = True
        logger.info(
            "agentbarn-slack-access paused bots in %s after %d messages and %d failed checks",
            source.chat_id,
            chat.messages,
            chat.failures,
        )
        try:
            result = await adapter.send(
                chat_id=source.chat_id, content=PAUSE_NOTE, metadata={"thread_id": source.thread_id}
            )
            if not result.success:
                logger.warning("agentbarn-slack-access could not post the pause note: %s", result.error)
        except Exception:
            logger.exception("agentbarn-slack-access could not post the pause note")

    def _line(self, role, event) -> dict:
        sender = self._inline_text(event.source.user_name or role, max_chars=CHECK_SENDER_CHARS)
        text = event.text.strip()[:CHECK_TEXT_CHARS] or "[no text]"
        return {"role": role, "sender": sender, "text": text, "thread": event.source.thread_id or ""}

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


def _check_with_api(identity, messages) -> str | None:
    if not all(identity.get(name) for name in IDENTITY_NAMES):
        raise RuntimeError("this profile has no ingest identity")
    request = urllib.request.Request(
        f"{identity['INGEST_URL'].rstrip('/')}/agents/{identity['AGENT_ID']}/bot-conversation/check",
        data=json.dumps({"messages": messages}).encode(),
        headers={"Authorization": f"Bearer {identity['INGEST_API_KEY']}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=CHECK_SECONDS) as response:
        return json.load(response)["verdict"]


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

    def question(self, adapter, event, key):
        """The question the Agent asked in this bot's own turn, if one is open."""
        task = adapter._session_tasks.get(key)
        if task is None or self._asked_by.get(task) != event.source.user_id:
            return None
        return self._questions.get_pending_for_session(key, include_choice_prompts=True)

    def _answer(self, adapter, event, key) -> bool:
        question = self.question(adapter, event, key)
        if question is None:
            return False
        if not self._questions.resolve_text_response_for_session(key, event.text):
            self._questions.resolve_gateway_clarify(question.clarify_id, event.text)
        adapter.resume_typing_for_chat(event.source.chat_id)
        return True


def _profile_of(path: Path) -> str | None:
    """The Bot profile this copy is installed in, or None for the Parent Agent's."""
    if len(path.parents) > 3 and path.parents[3].name == "profiles":
        return path.parents[2].name
    return None


def _own_env(profile: str | None, plugin_path: Path) -> dict[str, str]:
    """This profile's settings: the process environment is the Parent Agent's, so a Bot reads its own .env."""
    if profile is None:
        return dict(os.environ)
    try:
        lines = (plugin_path.parents[2] / ".env").read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    values = {}
    for line in lines:
        name, separator, value = line.partition("=")
        if separator:
            values[name] = value[1:-1].replace('\\"', '"').replace("\\\\", "\\") if value.startswith('"') else value
    return values


def _owner(adapter) -> str | None:
    owner = getattr(adapter, "_owner_profile", None)
    return owner if isinstance(owner, str) and owner.strip() and owner != "default" else None


# The pinned-image hermes_slack_access_driver.py contract guards these private
# Hermes APIs; run it whenever updating the Hermes image.
def register(ctx):
    from gateway.platform_registry import platform_registry  # ty: ignore[unresolved-import]

    entry = platform_registry.get("slack")
    if entry is None:
        raise RuntimeError("Hermes has no Slack adapter for agentbarn-slack-access to protect")
    build = entry.adapter_factory
    intake = None

    @wraps(build)
    def build_protected(config):
        adapter = build(config)
        if intake is None or type(adapter)._handle_slack_message is not intake:
            raise RuntimeError("Slack stays off: the agentbarn-slack-access rules are not active on this adapter")
        return adapter

    def restore():
        if entry.adapter_factory is build_protected:
            entry.adapter_factory = build

    # Guard the factory first, so a failure below leaves Slack off instead of open.
    entry.adapter_factory = build_protected
    # Hermes loads the adapter it runs under its own module name, once per profile.
    intake = _apply_rules(ctx, sys.modules[build.__module__])
    ctx.on_unload(restore)


def _apply_rules(ctx, slack):
    """Put the Connection policy on the given Slack adapter module, and return the intake it now has."""
    from gateway.authz_mixin import GatewayAuthorizationMixin, _platform_gate_env  # ty: ignore[unresolved-import]
    from gateway.response_filters import is_intentional_silence_response  # ty: ignore[unresolved-import]
    from gateway.session import (  # ty: ignore[unresolved-import]
        build_session_key,
        neutralize_untrusted_inline_text,
    )
    from gateway.session_context import get_session_env  # ty: ignore[unresolved-import]
    from tools import clarify_gateway  # ty: ignore[unresolved-import]

    SlackAdapter = slack.SlackAdapter
    original = GatewayAuthorizationMixin._is_user_authorized
    # Every profile has its own adapter class but they share this authorization, so they share the channels too.
    private_channels = getattr(original, "private_channels", set())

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

    authorize.private_channels = private_channels  # ty: ignore[unresolved-attribute]
    GatewayAuthorizationMixin._is_user_authorized = authorize

    here = Path(__file__).resolve()
    profile = _profile_of(here)
    env = _own_env(profile, here)
    bot_policy = env.get("AGENTBARN_SLACK_BOT_POLICY", "off")
    allowed_bots = frozenset(filter(None, env.get("AGENTBARN_SLACK_ALLOWED_BOTS", "").split(",")))
    check = partial(_check_with_api, {name: env.get(name, "") for name in IDENTITY_NAMES})
    gate = BotGate(
        bot_policy, allowed_bots, slack._slack_mention_detection_text, neutralize_untrusted_inline_text, check
    )

    def handles_bots(adapter):
        return _owner(adapter) == profile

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
    mark_read = SlackAdapter._set_thread_watermark

    @wraps(mark_read)
    def mark_read_except_bots(adapter, channel_id, thread_ts, user_id, watermark_ts, team_id=""):
        """Hermes marks a thread as read during intake, before the gate has decided on a bot's message."""
        if not gate.is_bot_user(user_id) or not handles_bots(adapter):
            mark_read(adapter, channel_id, thread_ts, user_id, watermark_ts, team_id)

    def mark_bot_message(adapter, event, *, read):
        """Keep the thread unread when the Agent won't read this message, so Hermes adds it to the next one."""
        source = event.source
        thread = (source.chat_id, source.thread_id, source.user_id, source.scope_id or "")
        if not read:
            adapter._thread_rehydration_checked.discard(adapter._thread_rehydration_key(*thread))
        elif event.message_id > adapter._get_thread_watermark(*thread):
            mark_read(adapter, *thread[:3], event.message_id, thread[3])

    async def handle_message(adapter, event):
        if event.internal or not handles_bots(adapter):
            return await start(adapter, event)
        source = event.source
        is_bot = gate.is_from_bot(event)
        if is_bot and not adapter._is_sender_authorized(source.user_id, source.chat_type, source.chat_id):
            return
        key = session_key(adapter, source)
        expected = is_bot and turns.question(adapter, event, key) is not None
        answers = await gate.answers(adapter, event, expected=expected)
        if is_bot:
            mark_bot_message(adapter, event, read=answers and not expected)
        if not answers:
            return
        if is_bot:
            return await turns.run(adapter, event, key)
        turns.person_joined(adapter, key)
        await start(adapter, event)

    def remember_reply(assistant_response=None, platform=None, **_):
        if platform != "slack" or threading.current_thread().name == REVIEW_THREAD:
            return
        if not get_session_env("HERMES_SESSION_KEY").startswith(f"agent:{profile or 'main'}:"):
            return
        if not is_intentional_silence_response(assistant_response):
            gate.heard_agent(
                get_session_env("HERMES_SESSION_SCOPE_ID"),
                get_session_env("HERMES_SESSION_CHAT_ID"),
                get_session_env("HERMES_SESSION_THREAD_ID") or None,
                assistant_response,
            )

    if bot_policy in ("open", "allowlist"):
        SlackAdapter.handle_message = handle_message
        SlackAdapter._set_thread_watermark = mark_read_except_bots
        ctx.register_hook("post_llm_call", remember_reply)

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
        if SlackAdapter._set_thread_watermark is mark_read_except_bots:
            SlackAdapter._set_thread_watermark = mark_read
        for name, (handler, guarded) in actions.items():
            if getattr(SlackAdapter, name) is guarded:
                setattr(SlackAdapter, name, handler)

    ctx.on_unload(restore)
    return receive
