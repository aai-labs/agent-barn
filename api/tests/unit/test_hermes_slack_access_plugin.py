import asyncio
import importlib.util
import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from api.domains.communications.bot_conversation import BotConversationCheckRequest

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


class _Check:
    """Stands in for the API's check, and keeps what it was asked."""

    def __init__(self):
        self.asked = []
        self.verdict = "progress"
        self.meanwhile = lambda: None

    def __call__(self, messages):
        self.asked.append(messages)
        self.meanwhile()
        if isinstance(self.verdict, Exception):
            raise self.verdict
        return self.verdict


@pytest.fixture
def check():
    return _Check()


@pytest.fixture
def gate(plugin, check):
    return _gate(plugin, "allowlist", check)


def _gate(plugin, policy, check=None):
    allowed = frozenset({_ALLOWED, _ALLOWED_TOO})
    return plugin.BotGate(policy, allowed, lambda message: message.get("text", ""), _inline, check)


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


def _event(user, thread="1.0", channel="C1", chat_type="group", raw=None, text="scan"):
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
        raw_message=raw or {},
        internal=False,
        allow_gateway_control=True,
    )


def _admits(gate, adapter, event) -> bool:
    return asyncio.run(gate.admits(adapter, event, {}))


def _answers(gate, adapter, event, **kwargs) -> bool:
    return asyncio.run(gate.answers(adapter, event, **kwargs))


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


def test_with_bot_access_off_no_bot_comes_in_and_people_cost_no_extra_lookup(plugin) -> None:
    gate = _gate(plugin, "off")
    adapter = _adapter()

    assert _admits(gate, adapter, _slack("U1")) is True
    assert _admits(gate, adapter, _slack(_ALLOWED, bot_id="B1")) is False
    assert _admits(gate, adapter, _slack("U0OTHER", bot_id="B2")) is False
    adapter._resolve_user_is_bot.assert_not_called()


@pytest.mark.parametrize(
    ("event", "admitted"),
    [
        (_slack("U0OTHER", bot_id="B2"), True),
        (_slack("U0UNMARKED"), True),
        (_slack("U1"), True),
        (_slack("", bot_id="B3"), False),
        (_slack("U0OTHER", channel="D1", bot_id="B2"), False),
        ({"subtype": "message_changed", "channel": "C1", "message": _slack("U0OTHER", bot_id="B2")}, True),
    ],
)
def test_open_bot_access_lets_any_bot_into_a_channel(plugin, event, admitted) -> None:
    assert _admits(_gate(plugin, "open"), _adapter(bots=("U0UNMARKED",)), event) is admitted


def test_a_bot_open_bot_access_let_in_is_checked_like_an_allowed_one(plugin, check) -> None:
    gate, adapter = _gate(plugin, "open", check), _adapter(bots=("U0UNMARKED",))
    bot, person = _event("U0UNMARKED"), _event("U1")

    assert _admits(gate, adapter, _slack("U0UNMARKED")) and _admits(gate, adapter, _slack("U1"))
    assert _answers(gate, adapter, bot) and _answers(gate, adapter, _event("U0UNMARKED"))
    assert _answers(gate, adapter, person)
    assert gate.is_from_bot(bot) and not gate.is_from_bot(person)
    assert bot.allow_gateway_control is False and person.allow_gateway_control is True
    assert len(check.asked) == 1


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


def test_a_person_under_a_bot_message_ignored_in_a_pause_restarts_them(plugin, gate) -> None:
    adapter = _adapter()
    _pause(plugin, gate, adapter)
    assert _answers(gate, adapter, _event(_ALLOWED, thread="2.0")) is False

    _answers(gate, adapter, _event("U1", thread="2.0"))
    assert _answers(gate, adapter, _event(_ALLOWED, thread="3.0")) is True


def test_the_first_bot_message_and_people_are_not_checked(gate, check) -> None:
    adapter = _adapter()

    assert _answers(gate, adapter, _event("U1")) and _answers(gate, adapter, _event(_ALLOWED))
    assert check.asked == []
    assert _answers(gate, adapter, _event(_ALLOWED)) is True
    assert len(check.asked) == 1


def test_the_check_reads_everyone_since_the_person(plugin, gate, check) -> None:
    adapter = _adapter()
    _answers(gate, adapter, _event("U1", text="work with the scanner"))
    _answers(gate, adapter, _event(_ALLOWED, text="is 8080 open?"))
    gate.heard_agent("T1", "C1", "1.0", "yes, for health checks")
    gate.heard_agent("T1", "C1", "9.0", "an answer in a thread without bots")
    gate.heard_agent("T1", "C2", "1.0", "an answer in another channel")
    _answers(gate, adapter, _event(_ALLOWED_TOO, thread="2.0", text="x" * 5000))

    assert check.asked == [
        [
            {"role": "person", "sender": "name of U1", "text": "work with the scanner", "thread": "1.0"},
            {"role": "bot", "sender": f"name of {_ALLOWED}", "text": "is 8080 open?", "thread": "1.0"},
            {"role": "agent", "text": "yes, for health checks", "thread": "1.0"},
            {"role": "bot", "sender": f"name of {_ALLOWED_TOO}", "text": "x" * 2000, "thread": "2.0"},
        ]
    ]


def test_the_api_accepts_what_the_plugin_sends(gate, check) -> None:
    adapter = _adapter()
    _answers(gate, adapter, _event("U1", text="start"))
    for number in range(40):
        _answers(gate, adapter, _event(_ALLOWED, text="y" * 3000 if number % 2 else ""))
        gate.heard_agent("T1", "C1", "1.0", "z" * 3000)

    for messages in check.asked:
        BotConversationCheckRequest.model_validate({"messages": messages})
    assert len(check.asked[-1]) == 30
    assert check.asked[-1][0]["text"] == "start"


def test_a_finished_conversation_gets_no_answer_and_no_note(gate, check) -> None:
    adapter = _adapter()
    _answers(gate, adapter, _event(_ALLOWED))
    check.verdict = "finished"
    assert _answers(gate, adapter, _event(_ALLOWED, text="thanks")) is False
    adapter.send.assert_not_awaited()

    check.verdict = "progress"
    assert _answers(gate, adapter, _event(_ALLOWED, text="now check web-2")) is True


def test_a_stuck_conversation_is_paused_until_a_person_steps_in(plugin, gate, check) -> None:
    adapter = _adapter()
    _answers(gate, adapter, _event(_ALLOWED))
    check.verdict = "stuck"
    assert [_answers(gate, adapter, _event(_ALLOWED)) for _ in range(3)] == [False] * 3
    adapter.send.assert_awaited_once_with(chat_id="C1", content=plugin.PAUSE_NOTE, metadata={"thread_id": "1.0"})
    assert len(check.asked) == 1

    _answers(gate, adapter, _event("U1"))
    assert _answers(gate, adapter, _event(_ALLOWED)) is True


@pytest.mark.parametrize("failure", [None, "nonsense", RuntimeError("down")], ids=["no answer", "unknown", "error"])
def test_a_failing_check_answers_until_it_failed_too_often(plugin, gate, check, failure) -> None:
    adapter = _adapter()
    _answers(gate, adapter, _event(_ALLOWED))
    check.verdict = failure
    almost = plugin.CHECK_FAILURE_LIMIT - 1
    assert all(_answers(gate, adapter, _event(_ALLOWED)) for _ in range(almost))
    check.verdict = "progress"
    assert _answers(gate, adapter, _event(_ALLOWED)) is True

    check.verdict = failure
    assert all(_answers(gate, adapter, _event(_ALLOWED)) for _ in range(almost))
    assert _answers(gate, adapter, _event(_ALLOWED)) is False
    adapter.send.assert_awaited_once()


def test_an_answer_the_agent_asked_for_is_not_checked(gate, check) -> None:
    adapter = _adapter()
    _answers(gate, adapter, _event(_ALLOWED))
    check.verdict = "finished"

    assert _answers(gate, adapter, _event(_ALLOWED, text="yes"), expected=True) is True
    assert check.asked == []


def test_a_person_writing_during_a_check_overrules_it(gate, check) -> None:
    adapter = _adapter()
    _answers(gate, adapter, _event(_ALLOWED))
    check.verdict = "stuck"

    async def scenario():
        loop = asyncio.get_running_loop()
        check.meanwhile = lambda: asyncio.run_coroutine_threadsafe(gate.answers(adapter, _event("U1")), loop).result(5)
        return await gate.answers(adapter, _event(_ALLOWED))

    assert asyncio.run(scenario()) is True
    adapter.send.assert_not_awaited()


def test_a_channel_checks_one_bot_message_at_a_time(gate, check) -> None:
    adapter = _adapter()
    running = []

    def overlap():
        running.append(1)
        assert len(running) == 1
        running.pop()

    check.meanwhile = overlap

    async def scenario():
        return await asyncio.gather(*(gate.answers(adapter, _event(_ALLOWED, text=str(n))) for n in range(4)))

    assert asyncio.run(scenario()) == [True] * 4
    assert [messages[-1]["text"] for messages in check.asked] == ["1", "2", "3"]


def test_a_persons_other_thread_does_not_restart_bots(gate, check) -> None:
    adapter = _adapter()
    _answers(gate, adapter, _event("U1", thread="9.0"))
    _answers(gate, adapter, _event(_ALLOWED))
    _answers(gate, adapter, _event("U1", thread="9.0"))
    _answers(gate, adapter, _event(_ALLOWED))

    assert len(check.asked) == 1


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


def test_each_copy_knows_the_profile_it_is_installed_in(tmp_path, plugin) -> None:
    assert plugin._profile_of(tmp_path / "profiles" / "bot-a" / "plugins" / "slack" / "__init__.py") == "bot-a"
    assert plugin._profile_of(tmp_path / "data" / "plugins" / "slack" / "__init__.py") is None
    assert plugin._profile_of(Path("/slack-access/__init__.py")) is None


@pytest.mark.parametrize(("owner", "profile"), [(None, None), ("default", None), ("bot-a", "bot-a"), ("", None)])
def test_an_adapter_belongs_to_the_profile_hermes_gave_it(plugin, owner, profile) -> None:
    assert plugin._owner(SimpleNamespace(_owner_profile=owner)) == profile


def test_a_bot_reads_its_own_env_and_never_the_parents(tmp_path, plugin, monkeypatch) -> None:
    monkeypatch.setenv("AGENTBARN_SLACK_BOT_POLICY", "open")
    installed = tmp_path / "plugins" / "agentbarn-slack-access" / "__init__.py"
    (tmp_path / ".env").write_text(
        'AGENTBARN_SLACK_BOT_POLICY=allowlist\nAGENTBARN_SLACK_ALLOWED_BOTS="U0BOT1,U0BOT2"\nAGENT_ID=bot-a\n'
    )

    own = plugin._own_env("bot-a", installed)

    assert own == {
        "AGENTBARN_SLACK_BOT_POLICY": "allowlist",
        "AGENTBARN_SLACK_ALLOWED_BOTS": "U0BOT1,U0BOT2",
        "AGENT_ID": "bot-a",
    }
    assert plugin._own_env("bot-b", tmp_path / "missing" / "plugins" / "x" / "__init__.py") == {}
    assert plugin._own_env(None, Path("/slack-access/__init__.py"))["AGENTBARN_SLACK_BOT_POLICY"] == "open"


def test_a_profile_without_an_ingest_identity_fails_its_checks(plugin) -> None:
    with pytest.raises(RuntimeError):
        plugin._check_with_api({"AGENT_ID": "bot-a", "INGEST_URL": "", "INGEST_API_KEY": "k"}, [])


def test_log_lines_name_the_profile(plugin, caplog) -> None:
    caplog.set_level(logging.INFO)

    plugin.logger.info("agentbarn-slack-access hello")

    assert "agentbarn-slack-access hello [profile main]" in caplog.text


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
