import asyncio
import importlib.util
import json
import sys
import threading
from enum import Enum
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
import yaml
from hamcrest import assert_that, contains_string, ends_with, equal_to, has_entries, has_key, has_length

_PLUGIN = (
    Path(__file__).parents[2]
    / "domains"
    / "agents"
    / "scripts"
    / "hermes"
    / "plugins"
    / "agentbarn-notices"
    / "__init__.py"
)
_BOT = "bbbbbbbb-bbbb-4ccc-8ddd-eeeeeeeeeeee"
_KEY = "agent:main:slack:group:C1:17.1"
_SESSION = "20261221_100000_abc"
_MINUTE = 60
_Platform = Enum("_Platform", {"SLACK": "slack"})


@pytest.fixture
def ledger(monkeypatch):
    module: Any = ModuleType("gateway.delivery_ledger")
    module.record_obligation = MagicMock()
    module.mark_delivered = MagicMock()
    package: Any = ModuleType("gateway")
    package.delivery_ledger = module
    monkeypatch.setitem(sys.modules, "gateway", package)
    monkeypatch.setitem(sys.modules, "gateway.delivery_ledger", module)
    return module


@pytest.fixture
def plugin(monkeypatch, tmp_path, ledger):
    spec = importlib.util.spec_from_file_location("test_agentbarn_notices", _PLUGIN)
    assert spec is not None and spec.loader is not None
    module: Any = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    module.sent = []
    module.outcomes = []
    module.now = 1000.0
    module.test_env = {
        "HERMES_SESSION_KEY": _KEY,
        "HERMES_SESSION_PLATFORM": "slack",
        "HERMES_SESSION_CHAT_ID": "C1",
        "HERMES_SESSION_THREAD_ID": "17.1",
    }

    def adapter(owner):
        async def send(chat_id, content, metadata=None):
            module.sent.append({"owner": owner, "chat_id": chat_id, "content": content, "metadata": metadata})
            outcome = module.outcomes.pop(0) if module.outcomes else None
            if isinstance(outcome, Exception):
                raise outcome
            return SimpleNamespace(success=outcome is None, error=outcome)

        return SimpleNamespace(send=send)

    runner = SimpleNamespace(
        adapters={_Platform.SLACK: adapter("parent")},
        _profile_adapters={_BOT: {_Platform.SLACK: adapter("bot")}},
        _gateway_loop=loop,
    )
    monkeypatch.setattr(module, "_runner", lambda: runner)
    monkeypatch.setattr(module, "_session_env", lambda name: module.test_env.get(name, ""))
    monkeypatch.setattr(module, "_sanitize", lambda _platform, text: text)
    monkeypatch.setattr(module, "_home", lambda: tmp_path)
    monkeypatch.setattr(module.time, "monotonic", lambda: module.now)
    module._on_pre_llm_call(session_id=_SESSION, turn_id="t1", platform="slack")
    yield module
    loop.call_soon_threadsafe(loop.stop)
    thread.join(timeout=5)
    loop.close()


def _post(plugin, message="Starting on the report.", session_id=_SESSION):
    return json.loads(plugin._post_progress({"message": message}, session_id=session_id))


def test_a_start_message_goes_to_the_requesters_thread_and_the_ledger(plugin, ledger) -> None:
    assert_that(_post(plugin), has_entries(success=True))

    assert_that(
        plugin.sent,
        equal_to(
            [
                {
                    "owner": "parent",
                    "chat_id": "C1",
                    "content": "Starting on the report.",
                    "metadata": {"thread_id": "17.1"},
                }
            ]
        ),
    )
    recorded = ledger.record_obligation.call_args.kwargs
    assert_that(
        recorded,
        has_entries(
            session_key=_KEY, platform="slack", chat_id="C1", thread_id="17.1", content="Starting on the report."
        ),
    )
    ledger.mark_delivered.assert_called_once_with(recorded["obligation_id"])


def test_a_private_chat_has_no_thread(plugin) -> None:
    plugin.test_env["HERMES_SESSION_THREAD_ID"] = ""

    _post(plugin)

    assert_that(plugin.sent[0]["metadata"], equal_to(None))


@pytest.mark.parametrize(("profile", "owner"), [(None, "parent"), (_BOT, "bot")])
def test_a_post_comes_from_the_agent_that_makes_it(plugin, monkeypatch, profile, owner) -> None:
    monkeypatch.setattr(plugin, "_own_profile", lambda: profile)

    _post(plugin)

    assert_that([post["owner"] for post in plugin.sent], equal_to([owner]))


def test_a_bot_without_its_own_adapter_never_posts_as_its_parent(plugin, monkeypatch) -> None:
    monkeypatch.setattr(plugin, "_own_profile", lambda: "another-bot")

    assert_that(_post(plugin), has_key("error"))
    assert_that(plugin.sent, equal_to([]))


def test_updates_wait_ten_minutes_and_stop_after_five(plugin) -> None:
    results = [_post(plugin)]
    plugin.now += 9 * _MINUTE
    results.append(_post(plugin, "Too soon."))
    for number in range(1, 7):
        plugin.now += 10 * _MINUTE
        results.append(_post(plugin, f"Update {number}."))

    assert_that(["success" in result for result in results], equal_to([True, False, *[True] * 5, False]))
    assert_that(plugin.sent, has_length(6))


def test_a_new_turn_starts_again_and_the_same_turn_does_not(plugin) -> None:
    _post(plugin)
    plugin._on_pre_llm_call(session_id=_SESSION, turn_id="t1", platform="slack")
    assert_that(_post(plugin), has_key("error"))

    plugin._on_pre_llm_call(session_id=_SESSION, turn_id="t2", platform="slack")
    assert_that(_post(plugin), has_entries(success=True))


def test_a_background_review_leaves_the_turn_alone(plugin) -> None:
    _post(plugin)
    plugin._on_pre_llm_call(session_id=_SESSION, turn_id="r1", platform="slack", parent_session_id=_SESSION)

    assert_that(_post(plugin), has_key("error"))


@pytest.mark.parametrize("outcome", ["not_in_channel", RuntimeError("down")])
def test_a_failed_post_does_not_count(plugin, ledger, outcome) -> None:
    plugin.outcomes = [outcome]

    assert_that(_post(plugin)["error"], contains_string("Carry on"))
    ledger.record_obligation.assert_not_called()
    assert_that(_post(plugin), has_entries(success=True))


def test_a_post_that_may_have_arrived_counts(plugin) -> None:
    plugin.outcomes = [TimeoutError()]

    assert_that(_post(plugin), has_key("error"))
    assert_that(_post(plugin), has_key("error"))
    assert_that(plugin.sent, has_length(1))


def test_a_ledger_failure_still_reports_the_post_as_sent(plugin, ledger) -> None:
    ledger.record_obligation.side_effect = RuntimeError("locked")

    assert_that(_post(plugin), has_entries(success=True))


@pytest.mark.parametrize("platform", ["api_server", ""])
def test_progress_is_refused_outside_chat_apps(plugin, platform) -> None:
    plugin.test_env["HERMES_SESSION_PLATFORM"] = platform

    assert_that(_post(plugin)["error"], contains_string("Not needed here"))
    assert_that(plugin.sent, equal_to([]))


def test_progress_is_refused_on_a_scheduled_run(plugin) -> None:
    result = _post(plugin, session_id="cron_0123456789ab_20261221_100000")

    assert_that(result["error"], contains_string("Not needed here"))
    assert_that(plugin.sent, equal_to([]))


def test_a_subagent_is_refused_and_leaves_the_turn_alone(plugin) -> None:
    _post(plugin)
    plugin._on_pre_llm_call(session_id="child", turn_id="c1", platform="subagent", parent_session_id=_SESSION)

    assert_that(_post(plugin, session_id="child")["error"], contains_string("Not needed here"))
    assert_that(_post(plugin)["error"], contains_string("10 minutes"))
    assert_that(plugin.sent, has_length(1))


@pytest.mark.parametrize(("tool_progress", "posted"), [("all", False), ("off", True)])
def test_verbose_mode_replaces_progress_messages(plugin, tmp_path, tool_progress, posted) -> None:
    config = {"display": {"tool_progress": "all", "platforms": {"slack": {"tool_progress": tool_progress}}}}
    (tmp_path / "config.yaml").write_text(yaml.safe_dump(config))

    assert_that("success" in _post(plugin), equal_to(posted))
    assert_that(plugin.sent, has_length(int(posted)))


def test_an_empty_message_is_not_posted(plugin) -> None:
    assert_that(_post(plugin, "  "), has_key("error"))
    assert_that(_post(plugin), has_entries(success=True))


def _result(plugin, session_id=_SESSION, tool_name="terminal"):
    return plugin._on_transform_tool_result(tool_name=tool_name, result="output", session_id=session_id)


def _reminded(plugin, count=1, **kwargs):
    return [_result(plugin, **kwargs) is not None for _ in range(count)]


def test_after_a_minute_two_results_remind_the_agent_to_post_a_start_message(plugin) -> None:
    plugin.now += _MINUTE - 1
    assert_that(_reminded(plugin), equal_to([False]))

    plugin.now += 1
    assert_that(_result(plugin), equal_to(f"output\n\n{plugin._START_REMINDER}"))
    assert_that(_reminded(plugin, 2), equal_to([True, False]))


def test_ten_minutes_after_a_post_the_agent_is_reminded_to_post_an_update(plugin) -> None:
    plugin.now += _MINUTE
    _result(plugin)
    _post(plugin)
    plugin.now += 10 * _MINUTE - 1
    assert_that(_reminded(plugin), equal_to([False]))

    plugin.now += 1
    assert_that(_result(plugin), ends_with(plugin._UPDATE_REMINDER))
    _post(plugin)
    assert_that(_reminded(plugin), equal_to([False]))


def test_an_agent_that_needed_both_start_reminders_is_still_reminded_to_post_an_update(plugin) -> None:
    plugin.now += _MINUTE
    assert_that(_reminded(plugin, 2), equal_to([True, True]))
    _post(plugin)
    plugin.now += 10 * _MINUTE

    assert_that(_result(plugin), ends_with(plugin._UPDATE_REMINDER))


def test_no_reminder_follows_the_last_update(plugin) -> None:
    for _ in range(6):
        _post(plugin)
        plugin.now += 10 * _MINUTE

    assert_that(_reminded(plugin), equal_to([False]))


def test_a_new_turn_is_not_reminded_for_the_last_one(plugin) -> None:
    plugin.now += _MINUTE
    plugin._on_pre_llm_call(session_id=_SESSION, turn_id="t2", platform="slack")

    assert_that(_reminded(plugin), equal_to([False]))


def test_the_progress_tools_own_result_carries_no_reminder(plugin) -> None:
    plugin.now += _MINUTE

    assert_that(_reminded(plugin, tool_name="agentbarn_progress"), equal_to([False]))


@pytest.mark.parametrize("where", ["web_chat", "schedule", "subagent", "verbose", "unreachable", "listening"])
def test_no_reminder_where_the_tool_cannot_post(plugin, monkeypatch, tmp_path, where) -> None:
    session_id = _SESSION
    if where == "web_chat":
        plugin.test_env["HERMES_SESSION_PLATFORM"] = "api_server"
    elif where == "schedule":
        session_id = "cron_0123456789ab_20261221_100000"
    elif where == "subagent":
        session_id = "child"
        plugin._on_pre_llm_call(session_id=session_id, turn_id="c1", platform="subagent")
    elif where == "verbose":
        config = {"display": {"platforms": {"slack": {"tool_progress": "all"}}}}
        (tmp_path / "config.yaml").write_text(yaml.safe_dump(config))
    elif where == "unreachable":
        monkeypatch.setattr(plugin, "_own_profile", lambda: "another-bot")
    else:
        guard: Any = ModuleType("listen_in")
        guard.__file__ = str(_PLUGIN.parents[1] / "agentbarn-listen-in" / "__init__.py")
        guard._listening_now = lambda: True
        monkeypatch.setitem(sys.modules, "listen_in", guard)
    plugin.now += _MINUTE

    assert_that(_reminded(plugin, session_id=session_id), equal_to([False]))


def test_the_plugin_registers_the_tool(plugin) -> None:
    ctx = MagicMock()

    plugin.register(ctx)

    assert_that(ctx.register_tool.call_args.args[0], equal_to("agentbarn_progress"))
    assert_that(
        {call.args[0] for call in ctx.register_hook.call_args_list},
        equal_to({"on_session_end", "pre_llm_call", "transform_tool_result"}),
    )
