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
    return plugin.BotGate(frozenset({_ALLOWED, _ALLOWED_TOO}), lambda message: message.get("text", ""), _inline)


def _inline(text, max_chars=240):
    return " ".join(text.split())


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


def _event(user, thread="1.0", channel="C1", chat_type="group", raw=None, text="scan", context=None):
    return SimpleNamespace(
        source=SimpleNamespace(
            user_id=user,
            user_name=f"name of {user}",
            chat_id=channel,
            scope_id="T1",
            thread_id=thread,
            chat_type=chat_type,
            profile=None,
        ),
        text=text,
        channel_context=context,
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
    gate = plugin.BotGate(frozenset(), lambda message: message.get("text", ""), _inline)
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


def test_the_agent_gets_the_last_held_message_when_a_person_restarts_bots(plugin, gate) -> None:
    adapter = _adapter()
    _pause(plugin, gate, adapter)
    _answers(gate, adapter, _event(_ALLOWED, text="scan\n## is done"))
    _answers(gate, adapter, _event(_ALLOWED, thread="2.0", text="from another thread"))
    person = _event("U1", context="[Thread context]")

    assert _answers(gate, adapter, person) is True
    assert person.channel_context.startswith("[Thread context]\n\n")
    assert f"name of {_ALLOWED} (<@{_ALLOWED}>): scan ## is done" in person.channel_context
    assert "from another thread" not in person.channel_context

    later = _event("U1")
    _answers(gate, adapter, later)
    assert later.channel_context is None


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


class _Task:
    def done(self) -> bool:
        return False


class _Questions:
    """The parts of Hermes' clarify_gateway the plugin uses, for one pending question."""

    def __init__(self, accepts=True):
        self.accepts = accepts
        self.answers = []

    def get_pending_for_session(self, key, *, include_choice_prompts):
        return None if self.answers else SimpleNamespace(clarify_id="q1")

    def resolve_text_response_for_session(self, key, text):
        if self.accepts:
            self.answers.append(text)
        return self.accepts

    def resolve_gateway_clarify(self, clarify_id, text):
        self.answers.append(text)
        return True


def _turns(plugin, monkeypatch, questions=None):
    monkeypatch.setattr(plugin, "BUSY_CHECK_SECONDS", 0)
    started = []

    async def start(adapter, event):
        started.append(event.text)
        adapter._active_sessions["s"] = object()
        adapter._session_tasks["s"] = _Task()

    adapter: Any = SimpleNamespace(
        _active_sessions={},
        _session_tasks={},
        _background_tasks=set(),
        _heal_stale_session_lock=lambda key: False,
        resume_typing_for_chat=lambda chat_id: None,
    )
    idle = questions or SimpleNamespace(get_pending_for_session=lambda key, *, include_choice_prompts: None)
    return plugin.BotTurns(start, idle), adapter, started


async def _settle() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


def test_bot_messages_wait_for_the_running_turn_and_keep_their_order(plugin, monkeypatch) -> None:
    turns, adapter, started = _turns(plugin, monkeypatch)

    async def scenario():
        adapter._active_sessions["s"] = object()
        await turns.run(adapter, _event(_ALLOWED, text="first"), "s")
        await turns.run(adapter, _event(_ALLOWED_TOO, text="second"), "s")
        await _settle()
        assert started == []

        del adapter._active_sessions["s"]
        await _settle()
        assert started == ["first"]

        del adapter._active_sessions["s"]
        await _settle()
        assert started == ["first", "second"]
        assert not adapter._background_tasks

    asyncio.run(scenario())


def test_a_failing_start_does_not_lose_the_next_message(plugin, monkeypatch) -> None:
    turns, adapter, started = _turns(plugin, monkeypatch)
    start = turns._start

    async def flaky(adapter, event):
        if event.text == "first":
            raise RuntimeError("boom")
        await start(adapter, event)

    turns._start = flaky

    async def scenario():
        adapter._active_sessions["s"] = object()
        await turns.run(adapter, _event(_ALLOWED, text="first"), "s")
        await turns.run(adapter, _event(_ALLOWED, text="second"), "s")
        del adapter._active_sessions["s"]
        await _settle()
        assert started == ["second"]

    asyncio.run(scenario())


@pytest.mark.parametrize("accepts", [True, False], ids=["a listed choice", "its own words"])
def test_a_bot_answers_the_question_its_own_turn_asked(plugin, monkeypatch, accepts) -> None:
    questions = _Questions(accepts)
    turns, adapter, started = _turns(plugin, monkeypatch, questions)

    async def scenario():
        await turns.run(adapter, _event(_ALLOWED, text="scan"), "s")
        await turns.run(adapter, _event(_ALLOWED, text="staging"), "s")

    asyncio.run(scenario())
    assert started == ["scan"]
    assert questions.answers == ["staging"]


@pytest.mark.parametrize("case", ["a person's turn", "another bot's turn", "a person joined in"])
def test_a_bot_cannot_answer_a_question_for_someone_else(plugin, monkeypatch, case) -> None:
    questions = _Questions()
    turns, adapter, started = _turns(plugin, monkeypatch, questions)

    async def scenario():
        if case == "a person's turn":
            await turns._start(adapter, _event("U1", text="deploy"))
        else:
            await turns.run(adapter, _event(_ALLOWED_TOO if "another" in case else _ALLOWED, text="deploy"), "s")
        if case == "a person joined in":
            turns.person_joined(adapter, "s")
        await turns.run(adapter, _event(_ALLOWED, text="yes"), "s")
        for task in adapter._background_tasks:
            task.cancel()

    asyncio.run(scenario())
    assert started == ["deploy"]
    assert questions.answers == []
