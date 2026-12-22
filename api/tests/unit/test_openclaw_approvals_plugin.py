import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from hamcrest import assert_that, contains_string, equal_to, has_entries

_PLUGIN = Path(__file__).parents[2] / "domains" / "agents" / "scripts" / "openclaw" / "plugins" / "agentbarn-approvals"
_BOT = "bbbbbbbb-bbbb-4ccc-8ddd-eeeeeeeeeeee"
_MODES = {"main": "off", _BOT: "manual"}
_DRIVE = """
const { default: plugin } = await import(process.argv[1]);
const { config, calls } = JSON.parse(process.argv[2]);
let hook;
let options;
plugin.register({ pluginConfig: config, on: (name, handler, given) => {
  if (name === "before_tool_call") { hook = handler; options = given; }
} });
const results = [];
for (const [event, ctx] of calls) results.push((await hook(event, ctx)) ?? null);
console.log(JSON.stringify({ results, matcher: options.matcher }));
"""


def _drive(calls: list, config: dict | None) -> dict:
    node = shutil.which("node")
    assert node is not None, "node is required to exercise the OpenClaw plugin"
    given = json.dumps({"config": config, "calls": calls})
    result = subprocess.run(
        [node, "--input-type=module", "-e", _DRIVE, (_PLUGIN / "index.js").as_uri(), given],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
        env={**os.environ, "HOME": "/home/node"},
    )
    return json.loads(result.stdout)


def _run(command: object, ctx: dict, config: dict | None) -> dict:
    return _drive([[{"toolName": "exec", "params": {"command": command}}, ctx]], config)["results"][0] or {}


def _exec(commands: list[str]) -> list:
    calls = [[{"toolName": "exec", "params": {"command": command}}, {"agentId": "main"}] for command in commands]
    return _drive(calls, {"modes": _MODES})["results"]


def test_the_hook_runs_for_commands_only() -> None:
    assert_that(_drive([], {"modes": _MODES})["matcher"], equal_to(["exec"]))


@pytest.mark.parametrize("ctx", [{"agentId": "main"}, {"sessionKey": "agent:main:telegram:direct:1"}])
def test_off_runs_the_command(ctx: dict) -> None:
    assert_that(_run("cd /tmp && echo hi > a.txt", ctx, {"modes": _MODES}), equal_to({}))


@pytest.mark.parametrize(
    ("ctx", "config"),
    [
        ({"agentId": _BOT}, {"modes": _MODES}),
        ({"sessionKey": f"agent:{_BOT}:slack:channel:c1"}, {"modes": _MODES}),
        ({"agentId": "main"}, {"modes": {"main": "auto"}}),
        ({"agentId": "main"}, {"modes": {"main": "sometimes"}}),
        ({"agentId": "someone-else"}, {"modes": _MODES}),
        ({}, {"modes": _MODES}),
        ({"agentId": "main"}, None),
    ],
    ids=["manual", "manual-from-session", "auto", "unknown-mode", "unknown-agent", "no-agent", "no-config"],
)
def test_anything_but_off_refuses_the_command(ctx: dict, config: dict | None) -> None:
    assert_that(_run("ls", ctx, config), has_entries(block=True, blockReason=contains_string("was not run")))


def test_always_blocked_commands_are_refused_on_off() -> None:
    commands = [
        "rm -rf /",
        "rm -rf /*",
        'rm -rf "/"',
        "rm -rf //",
        "rm -rf /../",
        "rm -rf / *",
        "rm -rf /etc",
        "rm -fr /usr/*",
        "rm -rf ~",
        "rm -rf $HOME",
        'rm -rf "${HOME}"/*',
        "rm -rf /home/node",
        "rm -rf /home/node/",
        "cd /tmp && rm -rf /",
        "true;rm -rf /",
        "ls|rm -rf /",
        "(rm -rf /)",
        "echo $(rm -rf /)",
        "echo `rm -rf /`",
        "sudo rm -rf /",
        "env A=1 rm -rf /",
        "bash -c 'rm -rf /'",
        'sh -lc "cd /tmp; rm -rf /"',
        "r\\m -rf /",
        "r''m -rf /",
        "rm${IFS}-rf${IFS}/",
        "rm -rf \\\n/",
        "mkfs.ext4 /dev/sda1",
        "dd if=/dev/zero of=/dev/sda",
        "echo x > /dev/nvme0n1",
        ":(){ :|:& };:",
        ":() { : | : & } ; :",
        "kill -9 -1",
        "shutdown -h now",
        "sudo reboot",
        "init 0",
        "systemctl poweroff",
        "telinit 6",
    ]
    ran = [command for command, result in zip(commands, _exec(commands), strict=True) if result is None]
    assert_that(ran, equal_to([]))


def test_ordinary_commands_that_look_similar_still_run_on_off() -> None:
    commands = [
        "rm -rf /tmp/build",
        "rm -rf ./out",
        "rm -rf ~/project/node_modules",
        "rm -rf /home/node/.openclaw/workspace/out",
        "echo reboot",
        "git commit -m 'fix\nrm -rf / is refused'",
        "grep 'shutdown' app.log",
        "grep -E '(safe|rm -rf /)' notes.md",
        'git commit -m "block; rm -rf / spellings"',
        "kill -9 1234",
        "dd if=a.img of=b.img",
        "echo hi > /dev/null",
        "cat init.sql",
    ]
    refused = [command for command, result in zip(commands, _exec(commands), strict=True) if result is not None]
    assert_that(refused, equal_to([]))


def test_an_always_blocked_command_says_why() -> None:
    assert_that(_exec(["rm -rf /"])[0]["blockReason"], contains_string("always blocked"))


def test_a_command_that_is_not_text_is_refused() -> None:
    assert_that(_run(["rm", "-rf", "/"], {"agentId": "main"}, {"modes": _MODES}), has_entries(block=True))
