import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from hamcrest import assert_that, contains_string, equal_to, has_entries, less_than

_PLUGIN = Path(__file__).parents[2] / "domains" / "agents" / "scripts" / "openclaw" / "plugins" / "agentbarn-approvals"
_BOT = "bbbbbbbb-bbbb-4ccc-8ddd-eeeeeeeeeeee"
_PERSON = {"channel": "signal", "senderId": "7"}
_WEB = {"channel": "webchat"}
_SUB_AGENT = {"channel": "telegram"}
_MAX_CHECK_SECONDS = 5
_ENV = {"INGEST_URL": "http://ingest.test/v1/", "AGENT_ID": "parent-id", "INGEST_API_KEY": "parent-key"}
_DRIVE = """
const { default: plugin } = await import(process.argv[1]);
const { modes, answer, run, params, ctx } = JSON.parse(process.argv[2]);
const sent = [];
globalThis.fetch = async (url, options) => {
  sent.push({ url, key: options.headers.Authorization, body: JSON.parse(options.body) });
  if (answer === null) throw new Error("down");
  return { ok: answer.status === 200, status: answer.status, json: async () => answer.body };
};
const hooks = {};
plugin.register({ pluginConfig: { modes }, logger: { warn() {} }, registerInteractiveHandler() {}, on: (name, handler) => { hooks[name] = handler; } });
if (run) hooks.before_agent_run(run, { runId: "r1" });
const result = await hooks.before_tool_call({ toolName: "exec", params }, { runId: "r1", ...ctx });
console.log(JSON.stringify({ sent, result: result ?? {} }));
"""

_TIMED = """
import fs from "node:fs";
const { default: plugin } = await import(process.argv[2]);
const hooks = {};
plugin.register({ pluginConfig: { modes: { main: process.argv[3] } }, registerInteractiveHandler() {}, on: (name, handler) => { hooks[name] = handler; } });
const params = { command: fs.readFileSync(process.argv[4], "utf8") };
await hooks.before_tool_call({ toolName: "exec", params }, { agentId: "main" });
"""


def _verdict(verdict: object) -> dict:
    return {"status": 200, "body": {"verdict": verdict}}


def _check(
    mode: str,
    answer: dict | None,
    requester: dict | None = None,
    *,
    params: dict | None = None,
    room_event: bool = False,
    agent: str = "main",
    env: dict | None = None,
) -> dict:
    node = shutil.which("node")
    assert node is not None, "node is required to exercise the OpenClaw plugin"
    marker = "[OpenClaw room event]" if room_event else ""
    given = {
        "modes": {agent: mode},
        "answer": answer,
        "run": {"prompt": "what files do we have?", "messages": [{"role": "user", "content": marker}]},
        "params": {"command": "ls", **(params or {})},
        "ctx": {"agentId": agent, "requester": requester},
    }
    result = subprocess.run(
        [node, "--input-type=module", "-e", _DRIVE, (_PLUGIN / "index.js").as_uri(), json.dumps(given)],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
        env={**os.environ, "HOME": "/home/node", **_ENV, **(env or {})},
    )
    return json.loads(result.stdout)


def _refused(reason: str):
    return has_entries(block=True, blockReason=contains_string(reason))


@pytest.mark.parametrize("requester", [_PERSON, _WEB, _SUB_AGENT, None])
def test_auto_runs_what_the_check_allows(requester: dict | None) -> None:
    result = _check("auto", _verdict("run"), requester)

    assert_that(result["result"], equal_to({}))
    assert_that(
        result["sent"],
        equal_to(
            [
                {
                    "url": "http://ingest.test/v1/agents/parent-id/command-check",
                    "key": "Bearer parent-key",
                    "body": {"command": "ls", "request": "what files do we have?", "workdir": ""},
                }
            ]
        ),
    )


@pytest.mark.parametrize("mode", ["auto", "manual"])
def test_a_blocked_command_says_why(mode: str) -> None:
    assert_that(_check(mode, _verdict("block"))["result"], _refused("destructive or harmful"))


@pytest.mark.parametrize(
    "answer",
    [_verdict("ask"), _verdict("yes"), _verdict(None), {"status": 500, "body": {}}, None],
    ids=["ask", "unknown", "empty", "error", "down"],
)
def test_anything_but_a_clear_yes_needs_a_person(answer: dict | None) -> None:
    assert_that(_check("auto", answer, _PERSON)["result"], _refused("can't ask for it here yet"))
    assert_that(_check("auto", answer, _PERSON)["result"], _refused("a reply or /approve can't approve it"))
    assert_that(_check("auto", answer)["result"], _refused("nobody is here"))


@pytest.mark.parametrize("requester", [_PERSON, _WEB])
def test_manual_leaves_the_decision_to_the_person(requester: dict) -> None:
    result = _check("manual", _verdict("run"), requester)

    assert_that(result["result"], _refused("can't ask for it here yet"))
    assert_that(result["sent"], equal_to([]))


@pytest.mark.parametrize(
    ("requester", "room_event"), [(None, False), (_SUB_AGENT, False), (_PERSON, True)], ids=["none", "sub", "listen-in"]
)
def test_manual_uses_the_check_when_nobody_can_answer(requester: dict | None, room_event: bool) -> None:
    assert_that(_check("manual", _verdict("run"), requester, room_event=room_event)["result"], equal_to({}))
    assert_that(
        _check("manual", _verdict("ask"), requester, room_event=room_event)["result"], _refused("nobody is here")
    )


@pytest.mark.parametrize(
    "params",
    [
        {"env": {"BASH_ENV": "/tmp/x"}},
        {"elevated": True},
        {"host": "node"},
        {"node": "laptop"},
        {"command": "x" * 8_001},
        {"workdir": "x" * 1_001},
    ],
)
def test_what_the_check_cannot_see_needs_a_person(params: dict) -> None:
    result = _check("auto", _verdict("run"), _PERSON, params=params)

    assert_that(result["result"], _refused("needs approval"))
    assert_that(result["sent"], equal_to([]))


@pytest.mark.parametrize(
    "params",
    [
        {"command": "rm -rf /"},
        {"command": "openclaw config set a b"},
        {"workdir": "~/.openclaw/local-plugins"},
        {"workdir": ".."},
    ],
)
def test_the_check_cannot_allow_what_is_never_allowed(params: dict) -> None:
    result = _check("auto", _verdict("run"), _PERSON, params=params)

    assert_that(result["result"], has_entries(block=True))
    assert_that(result["sent"], equal_to([]))


def test_a_bot_asks_with_its_own_key(tmp_path: Path) -> None:
    secrets = tmp_path / _BOT
    secrets.mkdir()
    (secrets / "AGENT_ID").write_text(_BOT)
    (secrets / "INGEST_API_KEY").write_text("bot-key")

    sent = _check("auto", _verdict("run"), agent=_BOT, env={"BOT_SECRET_ROOT": str(tmp_path)})["sent"]

    assert_that(
        [sent[0]["url"], sent[0]["key"]],
        equal_to([f"http://ingest.test/v1/agents/{_BOT}/command-check", "Bearer bot-key"]),
    )


def test_a_bot_without_its_own_key_never_uses_the_parents(tmp_path: Path) -> None:
    result = _check("auto", _verdict("run"), agent=_BOT, env={"BOT_SECRET_ROOT": str(tmp_path)})

    assert_that(result["result"], has_entries(block=True))
    assert_that(result["sent"], equal_to([]))


@pytest.mark.parametrize(
    "command",
    [
        "A=1 rm -rf /",
        "/bin/rm -rf /",
        "command rm -rf /",
        "! rm -rf /",
        "sudo -u root rm -rf /",
        "sudo A=1 rm -rf /etc",
        "/usr/sbin/reboot",
        "if true; then rm -rf /; fi",
        "for i in 1; do rm -rf ~; done",
        "# don't\nrm -rf /",
        "echo ${#x}; rm -rf /",
        "echo \\ # 'x'; rm -rf /",
        "echo a#b; rm -rf /",
        "echo " + "x " * 5_000 + "\nrm -rf /",
        "bash -lc 'rm -rf /'",
        "sh -x -c 'rm -rf /'",
        "/bin/sh -c 'rm -rf /'",
        "-sh " * 1_000 + "; sh -c 'rm -rf /'",
        "su node --shell=/bin/bash -c 'rm -rf /'",
        "su -s/bin/bash -c 'rm -rf ~' node",
        "env -S\"bash -c 'rm -rf /'\"",
        "bash " + "-x " * 3_000 + "-c 'rm -rf /'",
        "bash -o pipefail -c 'rm -rf /'",
        'bash -euo pipefail -c "rm -rf /"',
        "sh \"bash -c 'rm -rf /'\"",
    ],
)
def test_common_forms_of_a_blocked_command_never_run(command: str) -> None:
    result = _check("off", _verdict("run"), _PERSON, params={"command": command})

    assert_that(result["result"], _refused("always blocked"))


@pytest.mark.parametrize(
    "command",
    [
        "echo rm -rf /",
        "ls # rm -rf /",
        "grep reboot system.log",
        "git commit -m 'then rm -rf / was refused'",
        "A=/bin/rm echo hi",
        "/bin/rm -rf ./build",
        "echo " + "a" * 7_984 + "; rm -rf /tmp/build",
        "echo " + "a" * 6_994 + " rm -rf /",
        "bash -c 'ls'",
        "grep -c 'rm -rf /' system.log",
    ],
)
def test_ordinary_commands_are_not_mistaken_for_blocked_ones(command: str) -> None:
    assert_that(_check("off", _verdict("run"), _PERSON, params={"command": command})["result"], equal_to({}))


@pytest.mark.parametrize(
    "command",
    [
        "openclaw " + "--a1 " * 1_000 + "status",
        "echo" + "\n" * 100_000 + "x",
        "echo" + "\nA=1" * 25_000,
        "sudo -u env " * 8_000,
        "dd " * 33_000,
        "sudo -a " * 12_000,
        "x " + "/../" * 25_000,
        "-sh " * 25_000,
        "sh -c " * 16_000,
        "sh -c ' sh -c \" " * 6_000,
        "sh " + "-o a " * 20_000,
        "sh -c" + " " * 100_000 + "x",
        "A=/env " * 1_000,
        "env " + "-/env " * 1_000,
    ],
    ids=[
        "flags",
        "blank-lines",
        "assignments",
        "sudo-users",
        "dd",
        "sudo-flags",
        "path",
        "sh-flags",
        "sh-calls",
        "sh-quotes",
        "sh-options",
        "sh-spaces",
        "assigned-wrappers",
        "wrapper-flags",
    ],
)
@pytest.mark.parametrize("mode", ["off", "auto"])
def test_a_crafted_command_cannot_hold_up_the_gateway(mode: str, command: str, tmp_path: Path) -> None:
    script = tmp_path / "time.mjs"
    (tmp_path / "command.txt").write_text(command, encoding="utf-8", newline="")
    script.write_text(_TIMED, encoding="utf-8")
    node = shutil.which("node")
    assert node is not None, "node is required to exercise the OpenClaw plugin"
    started = time.monotonic()

    subprocess.run(
        [node, str(script), (_PLUGIN / "index.js").as_uri(), mode, str(tmp_path / "command.txt")],
        check=True,
        timeout=20,
        env={**os.environ, "HOME": "/home/node"},
    )

    assert_that(time.monotonic() - started, less_than(_MAX_CHECK_SECONDS))
