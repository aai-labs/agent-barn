"""The OpenClaw agentbarn-workflows plugin and how the OpenClaw builder ships it with its command."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from hamcrest import assert_that, contains_string, equal_to, has_entries

from api.domains.agent_sizes.models import (
    STANDARD_CPU_LIMIT_MILLICORES,
    STANDARD_CPU_REQUEST_MILLICORES,
    STANDARD_MEMORY_LIMIT_BYTES,
    STANDARD_MEMORY_REQUEST_BYTES,
)
from api.domains.agents.builders import (
    START_SH,
    build_config_map,
    build_deployment,
    build_openclaw_gateway_config,
    container_resources,
)
from api.domains.agents.builders.workflows import (
    WORKFLOW_COMMAND,
    WORKFLOW_COMMAND_PATH,
    WORKFLOW_TOOL,
    WORKFLOW_TOOL_INSTRUCTIONS,
)

_PLUGIN_DIR = Path(__file__).parents[2] / "domains/agents/scripts/openclaw/plugins/agentbarn-workflows"
_DRIVER = Path(__file__).parents[1] / "fixtures/openclaw_workflow_tool_driver.mjs"
_PLUGIN_PATH = "/home/node/.openclaw/local-plugins/agentbarn-workflows"
_PARENT_ID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
_BOT_ID = "0000000b-0000-4000-8000-00000000000b"
_CONVERSATION = "agent:main:connection:11111111-2222-3333-4444-555555555555:room-1:root"
_NO_CONVERSATION = "Workflows can only be managed for a person who asked in Agent Barn Web Chat or in Slack."
_LINKED = "Linked: you are Ada Lovelace in Agent Barn."
_ENV_NAMES = (
    "AGENT_ID",
    "INGEST_URL",
    "INGEST_API_KEY",
    "AGENTBARN_SESSION_KEY",
    "AGENTBARN_SLACK_CHANNEL",
    "AGENTBARN_SLACK_USER",
    "AGENTBARN_SLACK_THREAD_TS",
)
# Stands in for agentbarn-workflow: logs each call, prints a JSON answer, fails when told to.
_FAKE_COMMAND = f"""
import json, os, sys
stdin = sys.stdin.read()
with open(os.environ["FAKE_WORKFLOW_LOG"], "a") as log:
    env = {{name: os.environ[name] for name in {_ENV_NAMES!r} if name in os.environ}}
    log.write(json.dumps({{"argv": sys.argv[1:], "stdin": stdin, "cwd": os.getcwd(), "env": env}}) + "\\n")
if os.environ.get("FAKE_WORKFLOW_FAIL"):
    print("Workflow not found", file=sys.stderr)
    raise SystemExit(1)
if sys.argv[1:2] == ["link-slack"]:
    print(json.dumps({{"linked": True, "message": {_LINKED!r}}}))
else:
    print(json.dumps({{"run_page_url": "https://barn/runs/1"}}))
"""
_IDENTITY = {"AGENT_ID": _PARENT_ID, "INGEST_URL": "http://localhost:8001/ingest/v1", "INGEST_API_KEY": "test-key-123"}


def _drive(tmp_path: Path, steps: list[dict], **env: str) -> dict:
    node = shutil.which("node")
    if node is None:
        raise RuntimeError("node is required to exercise the OpenClaw plugin")
    (tmp_path / ".openclaw" / "workspace").mkdir(parents=True, exist_ok=True)
    fake = tmp_path / "fake_workflow_command.py"
    fake.write_text(_FAKE_COMMAND)
    wrapper = tmp_path / "agentbarn-workflow"
    wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{fake}" "$@"\n')
    wrapper.chmod(0o755)
    steps_path = tmp_path / "steps.json"
    steps_path.write_text(json.dumps(steps))
    completed = subprocess.run(
        [node, str(_DRIVER), str(_PLUGIN_DIR / "index.js"), str(steps_path)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(tmp_path),
            "AGENT_ID": _PARENT_ID,
            "INGEST_URL": "http://localhost:8001/ingest/v1",
            "INGEST_API_KEY": "test-key-123",
            "AGENTBARN_WORKFLOW_COMMAND": str(wrapper),
            "FAKE_WORKFLOW_LOG": str(tmp_path / "calls.jsonl"),
            **env,
        },
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout.strip().splitlines()[-1])


def _calls(tmp_path: Path) -> list[dict]:
    log = tmp_path / "calls.jsonl"
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def _step(session_key: str | None = _CONVERSATION, **params) -> dict:
    return {"params": params, "ctx": {} if session_key is None else {"sessionKey": session_key}}


def _output(result: dict) -> dict:
    return json.loads(result["content"][0]["text"])


# --- the plugin ---


def test_the_plugin_registers_only_the_workflow_tool_without_native_slack(tmp_path: Path):
    driven = _drive(tmp_path, [])

    assert_that(driven["hooks"], equal_to([]))
    [tool] = driven["tools"]
    assert_that(tool["name"], equal_to("agentbarn_workflow"))
    assert_that(
        tool["parameters"]["properties"]["action"]["enum"], equal_to(["list", "show", "create", "start", "runs", "run"])
    )
    assert_that(tool["description"], contains_string("person you are chatting with"))
    assert_that(tool["description"], contains_string("You cannot approve"))
    assert_that(tool["description"], contains_string("run_page_url"))


def test_with_native_slack_the_plugin_also_catches_link_codes(tmp_path: Path):
    driven = _drive(tmp_path, [], AGENTBARN_NATIVE_CHANNELS="teams,slack")

    assert_that(driven["hooks"], equal_to(["reply_dispatch"]))
    assert_that([tool["name"] for tool in driven["tools"]], equal_to(["agentbarn_workflow"]))


def test_the_plugin_registers_nothing_without_the_agents_identity(tmp_path: Path):
    driven = _drive(tmp_path, [], INGEST_API_KEY="", AGENTBARN_NATIVE_CHANNELS="slack")

    assert_that(driven["tools"], equal_to([]))
    assert_that(driven["hooks"], equal_to([]))


def test_the_manifest_names_the_plugin_and_its_tool():
    manifest = json.loads((_PLUGIN_DIR / "openclaw.plugin.json").read_text())
    package = json.loads((_PLUGIN_DIR / "package.json").read_text())

    assert_that(manifest, has_entries(id="agentbarn-workflows", contracts={"tools": ["agentbarn_workflow"]}))
    assert_that(package["name"], equal_to("agentbarn-workflows"))


@pytest.mark.parametrize(
    ("params", "argv", "stdin"),
    [
        ({"action": "list"}, ["list"], ""),
        ({"action": "list", "archived": True, "page": 2}, ["list", "--archived", "--page=2"], ""),
        ({"action": "show", "workflow_id": "w1"}, ["show", "w1"], ""),
        ({"action": "create", "workflow": {"name": "Onboard", "steps": [{"goal": "g"}]}}, ["create"], None),
        ({"action": "start", "workflow_id": "w1"}, ["start", "w1"], "{}"),
        (
            {
                "action": "start",
                "workflow_id": "w1",
                "version_id": "v1",
                "title": "-v",
                "request_id": "r1",
                "inputs": {"name": "Ada"},
            },
            ["start", "w1", "--version-id=v1", "--title=-v", "--request-id=r1"],
            '{"name":"Ada"}',
        ),
        ({"action": "runs"}, ["runs"], ""),
        (
            {"action": "runs", "workflow_id": "w1", "waiting": True, "status": "active", "page": 3},
            ["runs", "--workflow-id=w1", "--waiting", "--status=active", "--page=3"],
            "",
        ),
        ({"action": "runs", "status": "bogus", "page": 0}, ["runs"], ""),
        ({"action": "run", "run_id": "r9"}, ["run", "r9"], ""),
    ],
)
def test_each_action_runs_the_command_with_its_arguments(tmp_path: Path, params: dict, argv: list, stdin: str | None):
    [result] = _drive(tmp_path, [_step(**params)])["results"]

    [call] = _calls(tmp_path)
    assert_that(call["argv"], equal_to(argv))
    assert_that(
        call["stdin"], equal_to(json.dumps(params["workflow"], separators=(",", ":")) if stdin is None else stdin)
    )
    assert_that(_output(result), equal_to({"run_page_url": "https://barn/runs/1"}))


def test_the_command_acts_in_the_conversation_the_tool_was_built_for(tmp_path: Path):
    _drive(tmp_path, [_step(action="list")])

    [call] = _calls(tmp_path)
    assert_that(call["env"], equal_to({**_IDENTITY, "AGENTBARN_SESSION_KEY": _CONVERSATION}))


def test_a_conversation_the_gateway_inherited_is_never_passed_on(tmp_path: Path):
    inherited = {
        "AGENTBARN_SESSION_KEY": "agent:main:connection:other",
        "AGENTBARN_SLACK_CHANNEL": "C9",
        "AGENTBARN_SLACK_USER": "U9",
        "AGENTBARN_SLACK_THREAD_TS": "1.1",
    }

    _drive(tmp_path, [_step(action="list")], **inherited)

    [call] = _calls(tmp_path)
    assert_that(call["env"], equal_to({**_IDENTITY, "AGENTBARN_SESSION_KEY": _CONVERSATION}))


def _slack_ctx(channel: str | None = "C0123ABCD", user: str | None = "U0456EFGH", thread: str | None = "1700.000100"):
    """The tool context OpenClaw builds for a run answering a Slack message."""
    delivery = {"channel": "slack", "to": f"channel:{channel}", **({"threadId": thread} if thread else {})}
    ctx = {
        "sessionKey": "agent:main:slack:channel:c0123abcd:thread:1700.000100",
        "messageChannel": "slack",
        "deliveryContext": delivery,
    }
    if channel:
        ctx["nativeChannelId"] = channel
    if user:
        ctx["requesterSenderId"] = user
    return ctx


def test_a_slack_run_names_its_channel_thread_and_person_instead_of_a_session_key(tmp_path: Path):
    _drive(tmp_path, [{"params": {"action": "list"}, "ctx": _slack_ctx()}])

    [call] = _calls(tmp_path)
    assert_that(
        call["env"],
        equal_to(
            {
                **_IDENTITY,
                "AGENTBARN_SLACK_CHANNEL": "C0123ABCD",
                "AGENTBARN_SLACK_USER": "U0456EFGH",
                "AGENTBARN_SLACK_THREAD_TS": "1700.000100",
            }
        ),
    )


def test_a_slack_direct_message_outside_a_thread_names_no_thread(tmp_path: Path):
    ctx = {**_slack_ctx(channel="D0789IJKL", thread=None), "sessionKey": "agent:main:slack:direct:u0456efgh"}

    _drive(tmp_path, [{"params": {"action": "list"}, "ctx": ctx}])

    [call] = _calls(tmp_path)
    assert_that(
        call["env"],
        equal_to({**_IDENTITY, "AGENTBARN_SLACK_CHANNEL": "D0789IJKL", "AGENTBARN_SLACK_USER": "U0456EFGH"}),
    )


@pytest.mark.parametrize("ctx", [_slack_ctx(user=None), _slack_ctx(channel=None)], ids=["no person", "no channel"])
def test_a_slack_run_without_the_person_it_answers_is_refused(tmp_path: Path, ctx: dict):
    [result] = _drive(tmp_path, [{"params": {"action": "list"}, "ctx": ctx}])["results"]

    assert_that(_output(result)["error"], contains_string(_NO_CONVERSATION))
    assert_that(_calls(tmp_path), equal_to([]))


@pytest.mark.parametrize(
    "session_key",
    [None, "", "agent:main:boot", "agent:main:workflow-attempt-1", "agent:main:slack:channel:c1:thread:1700.1"],
)
def test_a_run_outside_a_conversation_is_refused_without_running_the_command(tmp_path: Path, session_key):
    [result] = _drive(tmp_path, [_step(session_key, action="list")])["results"]

    assert_that(_output(result)["error"], contains_string(_NO_CONVERSATION))
    assert_that(_calls(tmp_path), equal_to([]))


@pytest.mark.parametrize(
    ("params", "error"),
    [
        ({}, "action must be one of: list, show, create, start, runs, run."),
        ({"action": "approve"}, "action must be one of: list, show, create, start, runs, run."),
        ({"action": "show"}, "show needs a workflow_id."),
        ({"action": "start"}, "start needs a workflow_id."),
        ({"action": "start", "workflow_id": "w1", "inputs": ["a"]}, "inputs must be an object of input key to value."),
        ({"action": "run"}, "run needs a run_id."),
        ({"action": "create"}, "create needs the workflow: a name and its steps."),
        ({"action": "create", "workflow": "Onboard"}, "create needs the workflow: a name and its steps."),
    ],
)
def test_an_incomplete_call_is_refused_without_running_the_command(tmp_path: Path, params: dict, error: str):
    [result] = _drive(tmp_path, [_step(**params)])["results"]

    assert_that(_output(result), equal_to({"error": error}))
    assert_that(_calls(tmp_path), equal_to([]))


def test_a_refusal_from_the_command_is_reported(tmp_path: Path):
    [result] = _drive(tmp_path, [_step(action="show", workflow_id="w1")], FAKE_WORKFLOW_FAIL="1")["results"]

    assert_that(_output(result), equal_to({"error": "Workflow not found"}))


def test_a_command_that_cannot_start_is_reported_as_unavailable(tmp_path: Path):
    missing = str(tmp_path / "missing")
    [result] = _drive(tmp_path, [_step(action="list")], AGENTBARN_WORKFLOW_COMMAND=missing)["results"]

    assert_that(_output(result)["error"], contains_string("unavailable"))


def _bot_pod(tmp_path: Path) -> str:
    directory = tmp_path / "bots" / _BOT_ID
    directory.mkdir(parents=True)
    identity = {"AGENT_ID": _BOT_ID, "INGEST_URL": "http://ingest/bot", "INGEST_API_KEY": "bot-ingest-key"}
    for name, value in identity.items():
        (directory / name).write_text(value)
    (tmp_path / ".openclaw" / f"workspace-{_BOT_ID}").mkdir(parents=True)
    return str(tmp_path / "bots")


def test_a_bots_tool_runs_the_command_as_that_bot_in_its_own_workspace(tmp_path: Path):
    pod = _bot_pod(tmp_path)
    session = f"agent:{_BOT_ID}:connection:11111111-2222-3333-4444-555555555555:room-1:root"

    _drive(tmp_path, [{"params": {"action": "list"}, "ctx": {"sessionKey": session}}], BOT_SECRET_ROOT=pod)

    [call] = _calls(tmp_path)
    assert_that(
        call["env"],
        equal_to(
            {
                "AGENT_ID": _BOT_ID,
                "INGEST_URL": "http://ingest/bot",
                "INGEST_API_KEY": "bot-ingest-key",
                "AGENTBARN_SESSION_KEY": session,
            }
        ),
    )
    workspace = tmp_path / ".openclaw" / f"workspace-{_BOT_ID}"
    assert_that(os.path.realpath(call["cwd"]), equal_to(os.path.realpath(workspace)))


def test_a_bots_slack_run_acts_as_that_bot(tmp_path: Path):
    pod = _bot_pod(tmp_path)
    ctx = {**_slack_ctx(), "agentId": _BOT_ID, "sessionKey": f"agent:{_BOT_ID}:slack:channel:c0123abcd"}

    _drive(tmp_path, [{"params": {"action": "list"}, "ctx": ctx}], BOT_SECRET_ROOT=pod)

    [call] = _calls(tmp_path)
    assert_that(call["env"], has_entries(AGENT_ID=_BOT_ID, AGENTBARN_SLACK_USER="U0456EFGH"))


def test_a_bot_without_its_own_identity_does_not_act_as_the_parent(tmp_path: Path):
    session = f"agent:{_BOT_ID}:connection:11111111-2222-3333-4444-555555555555:room-1:root"

    [result] = _drive(
        tmp_path, [{"params": {"action": "list"}, "ctx": {"sessionKey": session}}], BOT_SECRET_ROOT=str(tmp_path)
    )["results"]

    assert_that(_output(result)["error"], contains_string("unavailable"))
    assert_that(_calls(tmp_path), equal_to([]))


# --- Slack link codes ---


def _dispatch(text: str, session_key: str = "agent:main:slack:direct:u0456efgh", **fields) -> dict:
    """A reply_dispatch step for an inbound Slack message, a direct message unless told otherwise."""
    message = {
        "Provider": "slack",
        "Surface": "slack",
        "OriginatingChannel": "slack",
        "ChatType": "direct",
        "NativeChannelId": "D0789IJKL",
        "MessageSid": "1700.000200",
        "SenderId": "U0456EFGH",
        "RawBody": text,
        "CommandBody": text,
        "BodyForCommands": text,
        "SessionKey": session_key,
        **fields,
    }
    return {
        "hook": "reply_dispatch",
        "event": {"ctx": message, "sessionKey": session_key, "sendPolicy": "allow", "inboundAudio": False},
    }


def _link_codes(tmp_path: Path, step: dict, **env: str) -> dict:
    [result] = _drive(tmp_path, [step], AGENTBARN_NATIVE_CHANNELS="slack", **env)["results"]
    return result


@pytest.mark.parametrize("text", ["K7QM-3XPA", "  k7qm3xpa ", "link K7QM-3XPA", "LINK k7qm-3xpa\n"])
def test_a_direct_message_that_is_only_a_link_code_links_its_sender_and_never_reaches_the_model(
    tmp_path: Path, text: str
):
    result = _link_codes(tmp_path, _dispatch(text))

    [call] = _calls(tmp_path)
    assert_that(call["argv"], equal_to(["link-slack", "--channel=D0789IJKL", "--ts=1700.000200"]))
    assert_that(call["env"], equal_to(_IDENTITY))
    assert_that(result["sent"], equal_to([{"text": _LINKED}]))
    assert_that(
        result["returned"],
        equal_to({"handled": True, "queuedFinal": True, "counts": {"tool": 0, "block": 0, "final": 1}}),
    )
    assert_that(result["processed"], equal_to([["completed", {"reason": "agentbarn slack link code"}]]))
    assert_that(result["idle"], equal_to(["message_completed"]))


@pytest.mark.parametrize("field", ["MessageThreadId", "TransportThreadId"])
def test_a_link_code_in_a_direct_message_thread_names_its_thread(tmp_path: Path, field: str):
    _link_codes(tmp_path, _dispatch("K7QM-3XPA", **{field: "1700.000100"}))

    [call] = _calls(tmp_path)
    assert_that(
        call["argv"],
        equal_to(["link-slack", "--channel=D0789IJKL", "--ts=1700.000200", "--thread-ts=1700.000100"]),
    )


def test_a_link_code_for_a_bot_is_linked_as_that_bot(tmp_path: Path):
    pod = _bot_pod(tmp_path)

    _link_codes(tmp_path, _dispatch("K7QM-3XPA", session_key=f"agent:{_BOT_ID}:slack:direct:u1"), BOT_SECRET_ROOT=pod)

    [call] = _calls(tmp_path)
    assert_that(call["env"]["AGENT_ID"], equal_to(_BOT_ID))


def test_a_link_code_agent_barn_refused_is_still_answered_and_kept_from_the_model(tmp_path: Path):
    result = _link_codes(tmp_path, _dispatch("K7QM-3XPA"), FAKE_WORKFLOW_FAIL="1")

    assert_that(
        result["sent"],
        equal_to([{"text": "Agent Barn could not link your Slack account just now. Try again shortly."}]),
    )
    assert_that(result["returned"], has_entries(handled=True))


@pytest.mark.parametrize(
    "step",
    [
        _dispatch("hello, can you start the onboarding workflow?"),
        _dispatch("my code is K7QM-3XPA"),
        _dispatch("K7QM-3XPA-1"),
        _dispatch("K7QM-3XP0"),
        _dispatch("K7QM-3XPA", ChatType="channel", NativeChannelId="C0123ABCD"),
        _dispatch("K7QM-3XPA", ChatType="group", NativeChannelId="G0123ABCD"),
        _dispatch("K7QM-3XPA", Provider="msteams", Surface="msteams", OriginatingChannel="msteams"),
        _dispatch("K7QM-3XPA", NativeChannelId=None),
        {**_dispatch("K7QM-3XPA"), "event": {**_dispatch("K7QM-3XPA")["event"], "isTailDispatch": True}},
        {**_dispatch("K7QM-3XPA"), "event": {**_dispatch("K7QM-3XPA")["event"], "suppressUserDelivery": True}},
    ],
    ids=[
        "a question",
        "a code inside a sentence",
        "a longer code",
        "a character codes never use",
        "a channel",
        "a group",
        "another platform",
        "no channel id",
        "a tail dispatch",
        "delivery suppressed",
    ],
)
def test_other_messages_are_left_to_the_model(tmp_path: Path, step: dict):
    result = _link_codes(tmp_path, step)

    assert_that(result, equal_to({"returned": None, "sent": [], "processed": [], "idle": []}))
    assert_that(_calls(tmp_path), equal_to([]))


# --- the builder ---

_AGENT_ID = uuid4()
_ORG_ID = uuid4()


def _config_map():
    return build_config_map(
        _AGENT_ID,
        _ORG_ID,
        "agent-farm",
        "soul",
        "identity",
        "user",
        "tools",
        "agents",
        "boot",
        "bootstrap",
        "heartbeat",
        openclaw_config_overlay=build_openclaw_gateway_config("litellm/gpt-5", "http://litellm:4000"),
    )


def test_every_openclaw_agent_ships_the_workflow_command_plugin_and_instructions():
    data = _config_map().data

    assert_that(data["agentbarn_workflow.py"], equal_to(WORKFLOW_TOOL))
    assert_that(data["agentbarn-workflow"], equal_to(WORKFLOW_COMMAND))
    assert WORKFLOW_TOOL_INSTRUCTIONS in data["AGENTS.md"]
    assert data["AGENTS.md"].startswith("agents")
    for name, source in [
        ("agentbarn-workflows-index.js", "index.js"),
        ("agentbarn-workflows-package.json", "package.json"),
        ("agentbarn-workflows-plugin.json", "openclaw.plugin.json"),
    ]:
        assert_that(data[name], equal_to((_PLUGIN_DIR / source).read_text()))


@pytest.mark.parametrize("native_channels", [None, {"slack": {"enabled": True}}])
def test_openclaw_loads_and_enables_the_workflows_plugin(native_channels):
    plugins = build_openclaw_gateway_config("litellm/gpt-5", "http://litellm:4000", native_channels)["plugins"]

    assert "agentbarn-workflows" in plugins["allow"]
    assert _PLUGIN_PATH in plugins["load"]["paths"]
    assert_that(plugins["entries"]["agentbarn-workflows"], equal_to({"enabled": True}))


def test_the_workflow_command_is_installed_on_the_agents_path():
    resources = container_resources(
        cpu_request_millicores=STANDARD_CPU_REQUEST_MILLICORES,
        cpu_limit_millicores=STANDARD_CPU_LIMIT_MILLICORES,
        memory_request_bytes=STANDARD_MEMORY_REQUEST_BYTES,
        memory_limit_bytes=STANDARD_MEMORY_LIMIT_BYTES,
    )
    pod = build_deployment(_AGENT_ID, _ORG_ID, "agent-farm", "runtime:test", resources=resources).spec.template.spec

    [mount] = [m for m in pod.containers[0].volume_mounts if m.mount_path == WORKFLOW_COMMAND_PATH]
    [volume] = [v for v in pod.volumes if v.name == mount.name]
    [item] = volume.config_map.items
    assert (mount.sub_path, mount.read_only) == (item.path, True)
    assert (item.key, item.mode) == ("agentbarn-workflow", 0o555)


def test_start_script_installs_the_workflows_plugin():
    assert f'WORKFLOWS_DIR="{_PLUGIN_PATH}"\n' in START_SH
