"""The Hermes agentbarn-workflows plugin: a workflow tool that runs for the conversation's Member."""

import importlib.util
import json
import os
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from hamcrest import assert_that, contains_string, equal_to, has_entries

_PLUGIN = Path(__file__).parents[2] / "domains/agents/scripts/hermes/plugins/agentbarn-workflows/__init__.py"
_ENV = {
    "AGENT_ID": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
    "INGEST_URL": "http://localhost:8001/ingest/v1",
    "INGEST_API_KEY": "test-key-123",
}
_CONVERSATION = "connection:conn-1:user-1:thread-a"
# Echoes what it was given, so the test sees the argv, stdin and conversation the command received.
_ECHO = """import json, os, sys
print(json.dumps({
    "argv": sys.argv[1:],
    "stdin": sys.stdin.read(),
    "session": os.environ.get("AGENTBARN_SESSION_KEY"),
    "slack": [os.environ.get(name) for name in ("AGENTBARN_SLACK_CHANNEL", "AGENTBARN_SLACK_USER", "AGENTBARN_SLACK_THREAD_TS")],
    "message": "Linked. In this Slack workspace you are now Ada in Agent Barn.",
}))
"""


class _Plugin:
    def __init__(self, tmp_path: Path, session: dict[str, str]):
        self.runs = tmp_path / "run-sessions"
        self.runs.mkdir()
        echo = tmp_path / "echo.py"
        echo.write_text(_ECHO)
        command = tmp_path / "agentbarn-workflow"
        command.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{echo}" "$@"\n')
        command.chmod(0o755)
        self.env = {
            **_ENV,
            "AGENTBARN_WORKFLOW_COMMAND": str(command),
            "AGENTBARN_RUN_SESSIONS_DIR": str(self.runs),
            "PATH": os.environ["PATH"],
        }
        # Hermes's session context, as the API server binds it for a /v1/runs turn.
        context = types.ModuleType("gateway.session_context")
        context.get_session_env = lambda name, default="": session.get(name, default)  # ty: ignore[unresolved-attribute]
        gateway = types.ModuleType("gateway")
        gateway.session_context = context  # ty: ignore[unresolved-attribute]
        self.modules = {"gateway": gateway, "gateway.session_context": context}
        with patch.dict(os.environ, self.env, clear=True):
            spec = importlib.util.spec_from_file_location("agentbarn_workflows_plugin", _PLUGIN)
            assert spec is not None and spec.loader is not None
            self.module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.module)
            self.ctx = MagicMock()
            self.module.register(self.ctx)

    def tool(self, **args) -> dict:
        with patch.dict(os.environ, self.env, clear=True), patch.dict(sys.modules, self.modules):
            return json.loads(self.module._handle_tool(args))


def test_the_tool_is_registered_with_the_agent_s_identity(tmp_path: Path) -> None:
    plugin = _Plugin(tmp_path, {})
    assert_that(plugin.ctx.register_tool.call_args.kwargs["name"], equal_to("agentbarn_workflow"))


def test_a_turn_finds_its_conversation_by_the_run_id_hermes_binds(tmp_path: Path) -> None:
    plugin = _Plugin(tmp_path, {"HERMES_SESSION_KEY": "run_abc", "HERMES_SESSION_CHAT_ID": "compacted-child-id"})
    (plugin.runs / "run_abc").write_text(_CONVERSATION)
    result = plugin.tool(action="start", workflow_id="wf-1", title="-v", inputs={"period": "This week"})
    assert_that(result, has_entries(session=_CONVERSATION, argv=["start", "wf-1", "--title=-v"]))
    assert_that(json.loads(result["stdin"]), equal_to({"period": "This week"}))


def test_a_conversation_named_directly_is_used_when_no_run_is_recorded(tmp_path: Path) -> None:
    plugin = _Plugin(tmp_path, {"HERMES_SESSION_KEY": "run_unknown", "HERMES_SESSION_CHAT_ID": _CONVERSATION})
    assert_that(
        plugin.tool(action="list", archived=True), has_entries(session=_CONVERSATION, argv=["list", "--archived"])
    )


def test_a_turn_without_a_conversation_is_refused_before_the_command_runs(tmp_path: Path) -> None:
    plugin = _Plugin(tmp_path, {"HERMES_SESSION_KEY": "agent:main:telegram:dm:42"})
    assert_that(plugin.tool(action="runs")["error"], contains_string("Agent Barn Web Chat"))


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ({"action": "show"}, "needs a workflow_id"),
        ({"action": "create"}, "needs the workflow"),
        ({"action": "start"}, "needs a workflow_id"),
        ({"action": "run"}, "needs a run_id"),
        ({"action": "approve"}, "action must be one of"),
    ],
)
def test_incomplete_calls_are_refused(tmp_path: Path, args: dict, message: str) -> None:
    plugin = _Plugin(tmp_path, {"HERMES_SESSION_CHAT_ID": _CONVERSATION})
    assert_that(plugin.tool(**args)["error"], contains_string(message))


def test_a_slack_turn_names_its_channel_thread_and_person(tmp_path: Path) -> None:
    plugin = _Plugin(
        tmp_path,
        {
            "HERMES_SESSION_PLATFORM": "slack",
            "HERMES_SESSION_CHAT_ID": "C123",
            "HERMES_SESSION_USER_ID": "U42",
            "HERMES_SESSION_THREAD_ID": "1779269814.824809",
            "HERMES_SESSION_KEY": "agent:main:slack:group:C123:1779269814.824809",
        },
    )
    result = plugin.tool(action="runs")
    assert_that(result, has_entries(session=None, slack=["C123", "U42", "1779269814.824809"]))


class _Platform:
    """Stands in for Hermes's Platform enum: a hashable value."""

    def __init__(self, value: str) -> None:
        self.value = value


def _event(text: str, chat_type: str = "dm", platform: str = "slack"):
    source = types.SimpleNamespace(platform=_Platform(platform), chat_type=chat_type, chat_id="D777", thread_id=None)
    return types.SimpleNamespace(source=source, text=text, message_id="1779000000.000100")


def test_a_slack_dm_that_is_only_a_link_code_links_its_sender_and_never_reaches_the_model(tmp_path: Path) -> None:
    import asyncio

    plugin = _Plugin(tmp_path, {})
    hook = plugin.ctx.register_hook.call_args_list[-1].args[1]
    sent: list[tuple[str, str]] = []

    class Adapter:
        async def send(self, chat_id, content, metadata=None):
            sent.append((chat_id, content))

    async def dispatch(text: str, **event_args):
        event = _event(text, **event_args)
        gateway = types.SimpleNamespace(adapters={event.source.platform: Adapter()})
        with patch.dict(os.environ, plugin.env, clear=True):
            result = hook(event=event, gateway=gateway)
            for _ in range(100):
                if sent or result is None:
                    break
                await asyncio.sleep(0.05)
        return result

    async def scenario():
        assert_that(await dispatch("link k7qm-3xpa"), has_entries(action="skip"))
        assert_that(sent, equal_to([("D777", "Linked. In this Slack workspace you are now Ada in Agent Barn.")]))
        sent.clear()
        assert_that(await dispatch("please run the weekly report"), equal_to(None))
        assert_that(await dispatch("K7QM-3XPA", chat_type="group"), equal_to(None))
        assert_that(await dispatch("K7QM-3XPA", platform="telegram"), equal_to(None))
        assert_that(sent, equal_to([]))

    asyncio.run(scenario())
