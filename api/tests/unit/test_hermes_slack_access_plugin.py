import asyncio
import importlib.util
import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

_PLUGIN = Path(__file__).parents[2] / "domains/agents/scripts/hermes/plugins/agentbarn-slack-access/__init__.py"
_AGENT = "UAGENT"
_ALLOWED = "U0BOT1"
_ALLOWED_TOO = "U0BOT2"


@pytest.fixture
def plugin(monkeypatch):
    spec = importlib.util.spec_from_file_location("test_agentbarn_slack_access", _PLUGIN)
    assert spec is not None and spec.loader is not None
    module: Any = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.now = 10_000.0
    monkeypatch.setattr(module.time, "monotonic", lambda: module.now)
    return module


@pytest.fixture
def gate(plugin):
    return plugin.BotGate(frozenset({_ALLOWED, _ALLOWED_TOO}), lambda message: message.get("text", ""))


def _adapter(people=("U1",), bots=()):
    async def users_info(*, user):
        if user not in (*people, *bots):
            raise RuntimeError("lookup failed")
        return {"user": {"id": user, "is_bot": user in bots}}

    async def resolve_user_is_bot(user, **_):
        return user in bots

    adapter: Any = SimpleNamespace(
        _bot_user_id=_AGENT,
        _team_bot_user_ids={"T1": _AGENT},
        _event_team_id=lambda event, payload: "T1",
        _event_declares_bot_sender=lambda message: bool(message.get("bot_id")),
        _resolve_user_is_bot=AsyncMock(side_effect=resolve_user_is_bot),
        _get_client=lambda chat_id, team_id=None: SimpleNamespace(users_info=users_info),
        send=AsyncMock(return_value=SimpleNamespace(success=True, error=None)),
    )
    return adapter


def _slack(user, text=f"<@{_AGENT}> scan", channel="C1", **fields):
    return {"user": user, "text": text, "channel": channel, **fields}


def _event(user, thread="1.0", channel="C1", chat_type="group", raw=None):
    return SimpleNamespace(
        source=SimpleNamespace(
            user_id=user, chat_id=channel, scope_id="T1", thread_id=thread, chat_type=chat_type, profile=None
        ),
        raw_message=raw or {},
        internal=False,
        allow_gateway_control=True,
    )


def _admits(gate, adapter, event) -> bool:
    return asyncio.run(gate.admits(adapter, event, {}))


def _answers(gate, adapter, event) -> bool:
    return asyncio.run(gate.answers(adapter, event))


def _pause(plugin, gate, adapter, thread="1.0") -> None:
    for _ in range(plugin.BOT_MESSAGE_LIMIT + 1):
        _answers(gate, adapter, _event(_ALLOWED, thread))


@pytest.mark.parametrize(
    ("event", "admitted"),
    [
        (_slack(_ALLOWED, bot_id="B1"), True),
        (_slack("U0OTHER", bot_id="B2"), False),
        (_slack("U0UNMARKED"), False),
        (_slack("", bot_id="B3"), False),
        (_slack("U1"), True),
        (_slack(_AGENT, bot_id="B0"), True),
        (_slack(_ALLOWED, channel="D1", bot_id="B1"), False),
        ({"subtype": "message_changed", "channel": "C1", "message": _slack("U0OTHER", bot_id="B2")}, False),
        ({"subtype": "message_changed", "channel": "C1", "message": _slack(_ALLOWED, bot_id="B1")}, True),
        ({"subtype": "message_changed", "channel": "D1", "message": _slack(_ALLOWED, bot_id="B1")}, False),
    ],
)
def test_only_allowed_bots_and_people_come_in(gate, event, admitted) -> None:
    assert _admits(gate, _adapter(bots=("U0UNMARKED",)), event) is admitted


def test_a_refused_bot_is_logged_only_when_it_addressed_the_agent(gate, caplog) -> None:
    caplog.set_level(logging.INFO)

    _admits(gate, _adapter(), _slack("U0OTHER", text="deploy done", bot_id="B2"))
    assert caplog.text == ""

    _admits(gate, _adapter(), _slack("U0OTHER", bot_id="B2"))
    assert "U0OTHER" in caplog.text and "C1" in caplog.text and "scan" not in caplog.text


def test_without_allowed_bots_people_cost_no_extra_lookup(plugin) -> None:
    gate = plugin.BotGate(frozenset(), lambda message: message.get("text", ""))
    adapter = _adapter()

    assert _admits(gate, adapter, _slack("U1")) is True
    assert _admits(gate, adapter, _slack("U0OTHER", bot_id="B2")) is False
    adapter._resolve_user_is_bot.assert_not_called()


def test_bots_lose_commands_and_approvals_and_people_keep_them(gate) -> None:
    bot, person = _event(_ALLOWED), _event("U1")

    assert _answers(gate, _adapter(), bot) and _answers(gate, _adapter(), person)
    assert bot.allow_gateway_control is False
    assert person.allow_gateway_control is True


def test_the_agent_pauses_once_after_the_limit_across_threads_and_bots(plugin, gate) -> None:
    adapter = _adapter()
    senders = [(_ALLOWED, "1.0"), (_ALLOWED_TOO, "2.0")]

    answered = [_answers(gate, adapter, _event(*senders[turn % 2])) for turn in range(plugin.BOT_MESSAGE_LIMIT + 5)]

    assert answered == [True] * plugin.BOT_MESSAGE_LIMIT + [False] * 5
    adapter.send.assert_awaited_once_with(chat_id="C1", content=plugin.PAUSE_NOTE, metadata={"thread_id": "1.0"})


def test_a_pause_covers_one_channel(plugin, gate) -> None:
    adapter = _adapter()
    _pause(plugin, gate, adapter)

    assert _answers(gate, adapter, _event(_ALLOWED, channel="C2")) is True


def test_a_failed_note_still_pauses(plugin, gate) -> None:
    adapter = _adapter()
    adapter.send.side_effect = RuntimeError("slack is down")
    _pause(plugin, gate, adapter)

    assert _answers(gate, adapter, _event(_ALLOWED)) is False


def test_a_person_in_the_bots_thread_restarts_them(plugin, gate) -> None:
    adapter = _adapter()
    _pause(plugin, gate, adapter)

    assert _answers(gate, adapter, _event("U1", thread="1.0")) is True
    assert _answers(gate, adapter, _event(_ALLOWED)) is True


@pytest.mark.parametrize(
    "event",
    [
        _event("U1", thread="9.0"),
        _event("U0LOOKUPFAILS", thread="1.0"),
        _event("U0UNMARKED", thread="1.0"),
        _event("U1", thread="1.0", raw={"_hermes_force_process": True}),
    ],
    ids=["person elsewhere", "unknown sender", "unmarked bot", "emoji reaction"],
)
def test_nobody_else_restarts_them_but_is_still_answered(plugin, gate, event) -> None:
    adapter = _adapter(bots=("U0UNMARKED",))
    _pause(plugin, gate, adapter)

    assert _answers(gate, adapter, event) is True
    assert _answers(gate, adapter, _event(_ALLOWED)) is False


def test_a_quiet_hour_clears_the_count_but_not_a_pause(plugin, gate) -> None:
    adapter = _adapter()
    for _ in range(plugin.BOT_MESSAGE_LIMIT):
        _answers(gate, adapter, _event(_ALLOWED))
    plugin.now += plugin.QUIET_SECONDS
    assert _answers(gate, adapter, _event(_ALLOWED)) is True

    _pause(plugin, gate, adapter)
    plugin.now += plugin.QUIET_SECONDS
    assert _answers(gate, adapter, _event(_ALLOWED)) is False


def test_direct_messages_and_internal_events_pass_untouched(gate) -> None:
    internal = _event(_ALLOWED)
    internal.internal = True

    assert _answers(gate, _adapter(), _event("U1", chat_type="dm")) is True
    assert _answers(gate, _adapter(), internal) is True
    assert internal.allow_gateway_control is True


def test_only_the_parent_agents_copy_handles_bots(tmp_path, plugin) -> None:
    assert plugin._is_bot_profile(tmp_path / "profiles" / "bot-a" / "plugins" / "slack" / "__init__.py") is True
    assert plugin._is_bot_profile(tmp_path / "data" / "plugins" / "slack" / "__init__.py") is False
    assert plugin._is_bot_profile(Path("/slack-access/__init__.py")) is False
