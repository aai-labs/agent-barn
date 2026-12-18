"""Prove independent Slack channel, DM and bot admission in the pinned Hermes image.

Usage: python hermes_slack_access_driver.py IMAGE
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

MESSAGES = [
    ("listed DM", "im", "D1", "U1", "hello"),
    ("unlisted DM", "im", "D2", "U2", "hello"),
    ("channel mention", "channel", "C1", "U2", "<@UBOT> hello"),
    ("other channel mention", "channel", "C2", "U1", "<@UBOT> hello"),
    ("group DM listed user", "mpim", "GMPIM", "U1", "<@UBOT> hello"),
    ("group DM other user", "mpim", "GMPIM", "U2", "<@UBOT> hello"),
    ("private channel mention", "group", "GPRIVATE", "U2", "<@UBOT> hello"),
    ("channel without mention", "channel", "C1", "U2", "hello"),
]
BOT_ENV = {
    "AGENTBARN_SLACK_BOT_POLICY": "allowlist",
    "AGENTBARN_SLACK_ALLOWED_BOTS": "UBOTLISTED",
    "AGENT_ID": "bot-1",
    "INGEST_API_KEY": "bot-key",
}


def _run(image: str, settings: dict, expected: list[str], mode: str) -> None:
    from api.domains.agents.builders.hermes import (
        build_hermes_config_map,
        build_hermes_gateway_config,
        native_slack_env,
        slack_bot_policy,
    )

    config = build_hermes_gateway_config(
        "m/m", "http://x", native_slack=True, slack_allowed_bots=slack_bot_policy(settings) != "off"
    )
    data = build_hermes_config_map(UUID(int=1), UUID(int=2), "test", "", "", "", "", "", "", "", config).data
    env = native_slack_env(settings, {"bot_token": "xoxb-test", "app_token": "xapp-test"})
    with TemporaryDirectory() as directory:
        # Linux bind mounts preserve the host's 0700 temporary-directory
        # mode; Hermes' non-root user must be able to traverse /config.
        Path(directory).chmod(0o755)
        for name, content in data.items():
            Path(directory, name).write_text(content, encoding="utf-8")
        subprocess.run(
            [
                "docker", "run", "--rm", "--network", "none",
                *[arg for key, value in env.items() for arg in ("-e", f"{key}={value}")],
                "-e", f"SLACK_CASE={json.dumps({'settings': settings, 'expected': expected})}",
                "-v", f"{directory}:/config:ro",
                "-v", f"{Path(__file__).resolve()}:/driver.py:ro",
                "--entrypoint", "python3", image, "/driver.py", mode,
            ],
            check=True,
        )  # fmt: skip


def host(image: str) -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    for group_policy, channels in [("open", []), ("allowlist", ["C1"]), ("allowlist", [])]:
        for dm_policy, users in [("off", []), ("open", []), ("allowlist", ["U1"]), ("allowlist", [])]:
            settings = {
                "group_policy": group_policy,
                "channel_ids": channels,
                "dm_policy": dm_policy,
                "dm_user_ids": users,
            }
            expected = set()
            if dm_policy == "open":
                expected.update(["listed DM", "unlisted DM"])
            elif dm_policy == "allowlist" and users:
                expected.add("listed DM")
            if group_policy == "open":
                expected.update(["channel mention", "other channel mention", "private channel mention"])
            elif channels:
                expected.add("channel mention")
            _run(image, settings, sorted(expected), "--check")
    listed = {"bot_policy": "allowlist", "allowed_bot_ids": ["UALLOWED"]}
    _run(image, {"group_policy": "open", **listed}, [], "--check-bots")
    _run(image, {"group_policy": "allowlist", **listed}, [], "--check-bots")
    _run(image, {"group_policy": "open", "bot_policy": "open"}, [], "--check-bots")
    _run(image, {"group_policy": "open", "allowed_bot_ids": ["UALLOWED"]}, [], "--check-bots")
    _run(image, {"group_policy": "open", **listed}, [], "--check-unread")
    for group_policy in ("open", "allowlist"):
        _run(image, {"group_policy": group_policy}, [], "--check-guard")
    print("hermes slack access contract ok")


def _runtime():
    import shutil
    import tempfile
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    home = Path(tempfile.mkdtemp())
    os.environ["HERMES_HOME"] = str(home)
    (home / "config.yaml").write_text(Path("/config/hermes-config.yaml").read_text())
    # Materialize the same ConfigMap plugin pair that start.sh installs.
    if Path("/config/slack-access-init.py").exists():
        plugin = home / "plugins" / "agentbarn-slack-access"
        plugin.mkdir(parents=True)
        (plugin / "__init__.py").write_text(Path("/config/slack-access-init.py").read_text())
        (plugin / "plugin.yaml").write_text(Path("/config/slack-access-plugin.yaml").read_text())
    sys.path.insert(0, "/opt/hermes")
    from gateway.config import Platform, load_gateway_config  # ty: ignore[unresolved-import]
    from gateway.pairing import PairingStore  # ty: ignore[unresolved-import]
    from gateway.run import GatewayRunner  # ty: ignore[unresolved-import]
    from hermes_cli.plugins import discover_plugins  # ty: ignore[unresolved-import]
    from hermes_constants import (  # ty: ignore[unresolved-import]
        reset_hermes_home_override,
        set_hermes_home_override,
    )

    received = []

    class AdmissionRunner(GatewayRunner):
        async def receive(self, event):
            if self._is_user_authorized(event.source):
                received.append(event)

    discover_plugins()
    config = load_gateway_config()
    runner = object.__new__(AdmissionRunner)
    runner.config = config
    # Build it the way the gateway does. Importing SlackAdapter gives another copy, which Hermes never runs.
    adapter = runner._create_adapter(Platform.SLACK, config.platforms[Platform.SLACK])
    if adapter is None:
        return None, runner, received

    # A Bot's profile loads its own copies of the adapter and the plugin into the same process.
    bot = home / "profiles" / "bot"
    bot.mkdir(parents=True)
    shutil.copy(home / "config.yaml", bot)
    shutil.copytree(home / "plugins", bot / "plugins")
    bot_env = {**BOT_ENV, "INGEST_URL": os.environ.get("INGEST_URL", "")}
    (bot / ".env").write_text("".join(f"{name}={value}\n" for name, value in bot_env.items()))
    token = set_hermes_home_override(str(bot))
    discover_plugins()
    bot_adapter = runner._create_adapter(Platform.SLACK, config.platforms[Platform.SLACK])
    reset_hermes_home_override(token)
    assert bot_adapter and type(bot_adapter) is not type(adapter), "the Bot has no protected adapter of its own"
    bot_adapter.set_owner_profile("bot")

    client = AsyncMock()
    for each in (adapter, bot_adapter):
        each._bot_user_id = "UBOT"
        each._client = client
        each._app = SimpleNamespace(client=client)
    adapter._client.users_info.return_value = {"user": {"name": "test", "is_bot": False}}

    async def channel_info(*, channel):
        if channel == "GERROR":
            raise RuntimeError("provider unavailable")
        return {
            "ok": True,
            "channel": {
                "name": "test",
                "is_mpim": channel == "GMPIM",
                "is_group": channel == "GPRIVATE",
            },
        }

    adapter._client.conversations_info.side_effect = channel_info
    runner.adapters = {Platform.SLACK: adapter}
    runner.pairing_store = PairingStore()
    for each in (adapter, bot_adapter):
        each._message_handler = runner.receive
        each.set_authorization_check(runner._make_adapter_auth_check(Platform.SLACK))
    runner.bot_adapter = bot_adapter
    return adapter, runner, received


def check() -> None:
    import asyncio
    from unittest.mock import AsyncMock, patch

    adapter, runner, received = _runtime()
    from gateway.config import Platform  # ty: ignore[unresolved-import]

    async def replay():
        for label, channel_type, channel, user, text in MESSAGES:
            await adapter._handle_slack_message(
                {
                    "type": "message",
                    "channel_type": channel_type,
                    "channel": channel,
                    "user": user,
                    "text": text,
                    "ts": label,
                }
            )

    async def thread_context():
        adapter._client.conversations_replies.return_value = {
            "ok": True,
            "messages": [
                {"user": "U1", "text": "earlier context", "ts": "100.0"},
                {"user": "U2", "text": "more context", "ts": "101.0"},
            ],
        }
        for channel in ("C1", "C2", "GPRIVATE"):
            context = await adapter._fetch_thread_context(channel, "100.0", "102.0")
            settings = json.loads(os.environ["SLACK_CASE"])["settings"]
            allowed = settings["group_policy"] == "open" or channel in settings["channel_ids"]
            assert "earlier context" in context and "more context" in context, context
            assert ("[unverified]" not in context) == allowed, context

    async def approval_buttons():
        settings = json.loads(os.environ["SLACK_CASE"])["settings"]
        for channel in ("GMPIM", "GPRIVATE", "GUNKNOWN", "GERROR"):
            ack = AsyncMock()
            adapter._approval_resolved["200.0"] = False
            body = {"channel": {"id": channel}, "user": {"id": "U2"}, "message": {"ts": "200.0"}}
            with patch("tools.approval.resolve_gateway_approval", return_value=1) as resolve:
                await adapter._handle_approval_action(
                    ack,
                    body,
                    {"action_id": "hermes_approve_once", "value": "test-session"},
                )
                allowed = channel == "GPRIVATE" and settings["group_policy"] == "open"
                assert resolve.called == allowed, (channel, settings)
            ack.assert_awaited_once()
        # The other gated button handlers must also reject group DMs before
        # interpreting action values or changing state, while acknowledging Slack.
        for name in ("_handle_slash_confirm_action", "_handle_clarify_action"):
            ack = AsyncMock()
            await getattr(adapter, name)(ack, {"channel": {"id": "GMPIM"}}, {})
            ack.assert_awaited_once()

    asyncio.run(replay())
    asyncio.run(thread_context())
    asyncio.run(approval_buttons())
    case = json.loads(os.environ["SLACK_CASE"])
    got = {event.message_id for event in received}
    if got != set(case["expected"]):
        raise SystemExit(
            f"Slack access broken for {case['settings']}: received {sorted(got)}, expected {case['expected']}"
        )
    from gateway.session import SessionSource  # ty: ignore[unresolved-import]

    source = SessionSource(platform=Platform.TELEGRAM, chat_id="123", chat_type="dm", user_id="123")
    if runner._is_user_authorized(source):
        raise SystemExit("Slack's startup allow-all signal widened another Platform's access")
    # Native/global grants must not widen the Connection policy. Buttons use
    # the same early authorization seam, even without ordinary message intake.
    os.environ["GATEWAY_ALLOW_ALL_USERS"] = "true"
    os.environ["SLACK_ALLOW_ALL_USERS"] = "true"
    os.environ["SLACK_ALLOWED_USERS"] = "U1,U2"
    for label, _, channel, user, _ in MESSAGES:
        expected = ("channel mention" if label == "channel without mention" else label) in case["expected"]
        actual = adapter._is_interactive_user_authorized(user, channel_id=channel)
        if actual != expected:
            raise SystemExit(f"Slack interactive access broken for {case['settings']}: {label} allowed={actual}")
    # Other Platforms retain Hermes' original authorization behavior.
    if not runner._is_user_authorized(source):
        raise SystemExit("Slack policy changed another Platform's authorization")
    print(f"PASS {case['settings']}")


def check_guard() -> None:
    from unittest.mock import patch

    settings = json.loads(os.environ["SLACK_CASE"])["settings"]
    if settings["group_policy"] == "open":
        adapter, runner, _ = _runtime()
        type(adapter)._handle_slack_message = lambda *_: None
    else:
        sys.path.insert(0, "/opt/hermes")
        import gateway.run  # noqa: F401  # ty: ignore[unresolved-import]

        with patch.dict(sys.modules, {"gateway.response_filters": None}):
            adapter, runner, _ = _runtime()
        assert adapter is None, "Slack started although the plugin failed"
    from gateway.config import Platform  # ty: ignore[unresolved-import]

    again = runner._create_adapter(Platform.SLACK, runner.config.platforms[Platform.SLACK])
    assert again is None, "Slack started without the access rules"
    print("PASS Slack stays off without the access rules")


def _check_api() -> list:
    """Stands in for the ingest API: judges a conversation by its latest message, and keeps what it was asked."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    asked = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            messages = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["messages"]
            asked.append((self.path, self.headers["Authorization"], messages))
            latest = messages[-1]["text"]
            verdict = "finished" if "thanks" in latest else "stuck" if "again" in latest else "progress"
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({"verdict": verdict}).encode())

        def log_message(self, format, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    os.environ["INGEST_URL"] = f"http://127.0.0.1:{server.server_port}/ingest/v1"
    os.environ["AGENT_ID"], os.environ["INGEST_API_KEY"] = "agent-1", "test-key"
    return asked


async def _ask(adapter, event) -> str:
    """The Agent asks a question in the running turn, and gets the answer."""
    import asyncio

    from tools import clarify_gateway  # ty: ignore[unresolved-import]

    (key,) = adapter._active_sessions
    clarify_gateway.register(event.message_id, key, "Where?", ["staging", "production"])
    return await asyncio.to_thread(clarify_gateway.wait_for_response, event.message_id, 5)


async def _settled(condition) -> None:
    import asyncio

    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.01)


def check_bots() -> None:
    import asyncio
    import contextvars
    import itertools
    import threading
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    asked = _check_api()
    adapter, runner, received = _runtime()
    from gateway.session_context import clear_session_vars, set_session_vars  # ty: ignore[unresolved-import]
    from hermes_cli.plugins import invoke_hook  # ty: ignore[unresolved-import]
    from tools import clarify_gateway  # ty: ignore[unresolved-import]

    bots = {"UALLOWED", "UOTHER", "UUNMARKED", "UBOTLISTED"}
    adapter.send = AsyncMock(return_value=SimpleNamespace(success=True, error=None))
    runner.bot_adapter.send = AsyncMock(return_value=SimpleNamespace(success=True, error=None))
    adapter._client.users_info.side_effect = lambda *, user: {"user": {"name": user, "is_bot": user in bots}}
    adapter._client.conversations_replies.return_value = {"ok": True, "messages": []}
    clock = itertools.count(1)
    finish = asyncio.Event()
    busy = AsyncMock(return_value=True)
    adapter.set_busy_session_handler(busy)
    replies = []

    async def turn(event):
        await runner.receive(event)
        source = event.source
        key = next(key for key in adapter._active_sessions if source.thread_id in key)
        place = {"chat_id": source.chat_id, "scope_id": source.scope_id or "", "thread_id": source.thread_id}
        tokens = set_session_vars(platform="slack", session_key=key.replace(":main:", ":bot:", 1), **place)
        invoke_hook("post_llm_call", platform="slack", assistant_response="a Bot's reply")
        clear_session_vars(tokens)
        tokens = set_session_vars(platform="slack", session_key=key, **place)
        for platform, reply in (("subagent", "a helper's result"), ("slack", "NO_REPLY"), ("slack", "my reply")):
            invoke_hook("post_llm_call", platform=platform, assistant_response=reply)
        review = threading.Thread(
            target=contextvars.copy_context().run,
            args=(lambda: invoke_hook("post_llm_call", platform="slack", assistant_response="a review's notes"),),
            name="bg-review",
        )
        review.start()
        review.join()
        clear_session_vars(tokens)
        if "long job" in event.text:
            await finish.wait()
        if "ask me" in event.text:
            replies.append(await _ask(adapter, event))

    adapter._message_handler = turn
    settled = _settled

    async def post(user, text="<@UBOT> hello", *, to=adapter, deliveries=1, wait=True, **fields):
        before = len(received)
        event = {"type": "message", "channel_type": "channel", "channel": "C1", "user": user, "text": text}
        event |= {"ts": f"{next(clock)}.0", "client_msg_id": "c", **fields}
        for _ in range(deliveries):
            await to._handle_slack_message(dict(event))
        if wait:
            await settled(lambda: not to._active_sessions)
        return received[before:]

    async def scenario():
        marked = {"bot_id": "B1", "app_id": "A1"}
        assert not await post("UOTHER", bot_id="B2"), "a bot outside Allowed bots came in"
        assert not await post("UUNMARKED"), "an unmarked bot came in as a person"
        assert not await post("UALLOWED", "hello", **marked), "an allowed bot came in without a mention"
        assert not await post("UALLOWED", channel="D1", channel_type="im", **marked), "a bot's DM came in"
        edited = {"ts": "90.0", "user": "UOTHER", "bot_id": "B2", "text": "<@UBOT> hello"}
        assert not await post("", "", subtype="message_changed", message=edited), "an edit let a bot in"

        for text in ("/new", "!new"):
            (command,) = await post("UALLOWED", f"<@UBOT> {text}", thread_ts="100.0", **marked)
            assert not command.is_command() and not command.allow_gateway_control, "a bot can run commands"
        for number in range(12):
            assert len(await post("UALLOWED", deliveries=2, thread_ts=f"{100 + number % 2}.0", **marked)) == 1, number
        assert len(asked) == 13, "every bot message after the first is checked once"
        path, key, messages = asked[-1]
        assert (path, key) == ("/ingest/v1/agents/agent-1/bot-conversation/check", "Bearer test-key")
        assert [message["role"] for message in messages[-3:]] == ["bot", "agent", "bot"], messages
        assert {message["text"] for message in messages if message["role"] == "agent"} == {"my reply"}
        assert not await post("UALLOWED", "<@UBOT> thanks", thread_ts="100.0", **marked), "a thank-you got an answer"
        adapter.send.assert_not_awaited()
        for _ in range(3):
            refused = await post("UALLOWED", "<@UBOT> again", thread_ts="100.0", **marked)
            assert not refused, "bots were not paused"
        assert len(asked) == 15, "a paused conversation was checked"
        adapter.send.assert_awaited_once()
        assert adapter.send.await_args.kwargs["metadata"] == {"thread_id": "100.0"}

        assert len(await post("U1")) == 1, "a person was not answered during a pause"
        refused = await post("UALLOWED", thread_ts="100.0", **marked)
        assert not refused, "a person elsewhere restarted the bots"
        (person,) = await post("U1", "<@UBOT> carry on", thread_ts="100.0")
        assert person.allow_gateway_control, "a person lost commands"
        assert len(await post("UALLOWED", thread_ts="100.0", **marked)) == 1, "a person did not restart the bots"

    async def waiting():
        marked = {"bot_id": "B1", "app_id": "A1", "channel": "C2", "thread_ts": "200.0", "wait": False}
        person = {"channel": "C2", "thread_ts": "200.0", "wait": False}
        before = len(received)
        await post("U1", "<@UBOT> long job", **person)
        await settled(lambda: len(received) == before + 1)
        for number in (1, 2):
            await post("UALLOWED", f"<@UBOT> bot {number}", **marked)
        await asyncio.sleep(1.5)
        assert len(received) == before + 1, "a bot did not wait for a person's turn"
        busy.assert_not_awaited()
        assert not adapter._pending_messages, "Hermes queued a bot behind a person's turn"
        await post("U1", "<@UBOT> also this", **person)
        busy.assert_awaited_once()
        finish.set()
        await settled(lambda: len(received) == before + 3 and not adapter._active_sessions)
        assert [event.source.user_id for event in received[before:]] == ["U1", "UALLOWED", "UALLOWED"]
        assert ["bot 1" in received[-2].text, "bot 2" in received[-1].text] == [True, True], "bots lost their order"

    async def questions():
        bot = {"bot_id": "B1", "app_id": "A1", "channel": "C3", "thread_ts": "300.0", "wait": False}
        for answer, expected in (("2", "production"), ("the test server, thanks", "the test server, thanks")):
            await post("UALLOWED", "<@UBOT> ask me", **bot)
            await settled(lambda: clarify_gateway._entries)
            await post("UALLOWED", f"<@UBOT> {answer}", **bot)
            await settled(lambda: not adapter._active_sessions)
            assert replies.pop() == expected, "a bot could not answer its question"

        person = {"channel": "C3", "thread_ts": "300.0", "wait": False}
        for asker, fields in (("U1", person), ("UALLOWED", bot)):
            await post(asker, "<@UBOT> ask me", **fields)
            await settled(lambda: clarify_gateway._entries)
            if asker == "UALLOWED":
                await post("U1", "<@UBOT> hold on", **person)
            await post("UALLOWED", "<@UBOT> 2", **bot)
            for question in list(clarify_gateway._entries):
                clarify_gateway.resolve_gateway_clarify(question, "staging")
            await settled(lambda: replies)
            assert replies.pop() == "staging", f"a bot answered a question in {asker}'s turn that wasn't for it"
            await settled(lambda: "2" in received[-1].text and not adapter._active_sessions)

    async def bot_profiles():
        bot = runner.bot_adapter
        marked = {"to": bot, "channel": "C4", "bot_id": "B1", "app_id": "A1"}
        before = len(asked)
        assert not await post("UALLOWED", **marked), "a Bot let in a bot only its Parent Agent allows"
        for number in range(3):
            answered = await post("UBOTLISTED", "<@UBOT> again", thread_ts=f"40{number}.0", **marked)
            assert len(answered) == (1 if number == 0 else 0), f"the Bot's own bot rules failed at {number}"
        assert len(asked) == before + 1, "the Bot did not check its own conversation once before its pause"
        path, key, _ = asked[-1]
        assert (path, key) == ("/ingest/v1/agents/bot-1/bot-conversation/check", "Bearer bot-key")
        bot.send.assert_awaited_once()
        sent = adapter.send.await_count
        assert len(await post("UALLOWED", channel="C4", bot_id="B1", app_id="A1")) == 1, (
            "the Bot's pause reached its Parent"
        )
        assert adapter.send.await_count == sent and len(asked) == before + 1
        adapter.set_owner_profile("bot")
        for _ in range(2):
            await post("UALLOWED", "<@UBOT> again", channel="C6", bot_id="B1", app_id="A1")
        adapter.set_owner_profile(None)
        assert len(asked) == before + 1, "a copy applied its bot rules to another profile's adapter"

    async def closed():
        for _ in range(12):
            refused = await post("UALLOWED", "<@UBOT> again", thread_ts="100.0", bot_id="B1", app_id="A1")
            assert not refused, "a closed channel let a bot in"
        adapter.send.assert_not_awaited()

    async def open_to_bots():
        marked = {"bot_id": "B2", "app_id": "A2", "channel": "C5"}
        (bot,) = await post("UOTHER", **marked)
        assert not bot.allow_gateway_control, "a bot Open let in can run commands"
        (unmarked,) = await post("UUNMARKED", channel="C5")
        assert not unmarked.allow_gateway_control, "an unmarked bot came in as a person"
        assert not await post("UOTHER", "hello", **marked), "a bot came in without a mention"
        assert not await post("UOTHER", channel="D1", channel_type="im", bot_id="B2"), "a bot's DM came in"
        assert len(asked) == 1, "the second bot message was not checked"

    async def off():
        assert not await post("UALLOWED", bot_id="B1", app_id="A1"), "Bot access Off let a listed bot in"
        adapter.send.assert_not_awaited()

    async def everything():
        settings = json.loads(os.environ["SLACK_CASE"])["settings"]
        if settings.get("bot_policy", "off") == "off":
            return await off()
        if settings["bot_policy"] == "open":
            return await open_to_bots()
        if settings["group_policy"] == "allowlist":
            return await closed()
        await scenario()
        await waiting()
        await questions()
        await bot_profiles()

    asyncio.run(everything())
    print("PASS allowed bots")


def check_unread() -> None:
    import asyncio
    import itertools
    import tempfile
    import time
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, patch

    _check_api()
    adapter, runner, received = _runtime()
    from gateway.session import SessionStore  # ty: ignore[unresolved-import]
    from tools import clarify_gateway  # ty: ignore[unresolved-import]

    store = SessionStore(Path(tempfile.mkdtemp()), runner.config)
    adapter.set_session_store(store)
    adapter.send = AsyncMock(return_value=SimpleNamespace(success=True, error=None))
    adapter._client.users_info.side_effect = lambda *, user: {"user": {"name": user, "is_bot": user == "UALLOWED"}}
    clock = itertools.count(1001)
    threads = {}

    async def thread_messages(*, ts, **_):
        return {"ok": True, "messages": list(threads[ts])}

    adapter._client.conversations_replies.side_effect = thread_messages

    async def turn(event):
        store.get_or_create_session(event.source)
        await runner.receive(event)
        if "ask me" in event.text:
            await _ask(adapter, event)

    adapter._message_handler = turn

    async def post(user, text, thread=None, wait=True):
        ts, before = f"{next(clock)}.000000", len(received)
        event = {"type": "message", "channel_type": "channel", "channel": "C1", "user": user, "text": text, "ts": ts}
        event["team"] = "T1"
        if user == "UALLOWED":
            event |= {"bot_id": "B1", "app_id": "A1"}
        if thread:
            event["thread_ts"] = thread
        threads.setdefault(thread or ts, []).append(event)
        await adapter._handle_slack_message(dict(event))
        if wait:
            await _settled(lambda: not adapter._active_sessions)
        return ts, received[before:]

    async def refused(thread):
        _, turns = await post("UALLOWED", "<@UBOT> thanks", thread)
        assert not turns, "a thank-you got an answer"

    async def scenario():
        now = time.monotonic
        for case, refusals, later in (
            ("nothing in between", 0, 0),
            ("a refused bot message", 1, 0),
            ("two refused bot messages", 2, 0),
            ("a refused bot message and a quiet hour", 1, 4000),
            ("a bot's answer to a question", 0, 0),
        ):
            asks = "question" in case
            thread, _ = await post("U1", "<@UBOT> hello")
            await post("UALLOWED", f"<@UBOT> {'ask me' if asks else 'first'}", thread, wait=not asks)
            if asks:
                await _settled(lambda: clarify_gateway._entries)
            await post("U1", "use staging, not production", thread, wait=not asks)
            if asks:
                await post("UALLOWED", "<@UBOT> 2", thread)
            for _ in range(refusals):
                await refused(thread)
            with patch("time.monotonic", lambda later=later: now() + later):
                _, (person,) = await post("U1", "<@UBOT> now deploy it", thread)
            context = person.channel_context or ""
            assert "use staging, not production" in context, f"{case} hid a person's message"
            assert context.count("thanks") == refusals, f"{case}: {context}"

        await post("UALLOWED", "<@UBOT> first", thread)
        await refused(thread)
        _, (bot,) = await post("UALLOWED", "<@UBOT> next item", thread)
        assert "thanks" in bot.channel_context, "the Agent did not get the message it left unanswered"
        _, (bot,) = await post("UALLOWED", "<@UBOT> another item", thread)
        assert not bot.channel_context, "the Agent got a message twice"
        await refused(thread)
        adapter.config.extra["thread_require_mention"] = False
        _, (person,) = await post("U1", "what did it say?", thread)
        assert "thanks" in (person.channel_context or ""), "an untagged reply hid the message left unanswered"

    asyncio.run(scenario())
    print("PASS unread messages")


if __name__ == "__main__":
    modes = {"--check": check, "--check-bots": check_bots, "--check-unread": check_unread, "--check-guard": check_guard}
    modes.get(sys.argv[1], lambda: host(sys.argv[1]))()
