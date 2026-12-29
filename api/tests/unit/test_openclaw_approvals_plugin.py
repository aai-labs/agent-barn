import json
import os
import shutil
import subprocess
from pathlib import Path, PurePosixPath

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
plugin.register({ pluginConfig: config, registerInteractiveHandler() {}, on: (name, handler, given) => {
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


def test_the_hook_runs_for_the_tools_that_could_get_around_approval() -> None:
    assert_that(
        _drive([], {"modes": _MODES})["matcher"],
        equal_to(["exec", "process", "terminal", "write", "edit", "apply_patch", "automations", "cron"]),
    )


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


def _call(tool: str, params: dict, agent: str = _BOT) -> dict:
    return _drive([[{"toolName": tool, "params": params}, {"agentId": agent}]], {"modes": _MODES})["results"][0] or {}


_STATE = PurePosixPath("/home/node/.openclaw")
_GUARDED_FILES = [
    str(_STATE / "openclaw.json"),
    "~/.openclaw/openclaw.json",
    "@~/.openclaw/openclaw.json",
    "file:///home/node/.openclaw/openclaw.json",
    "../openclaw.json",
    str(_STATE / "local-plugins/agentbarn-approvals/index.js"),
    str(_STATE / f"workspace-{_BOT}/../openclaw.json"),
    str(_STATE / "workspace/BOOT.md"),
    str(_STATE),
]


@pytest.mark.parametrize("path", _GUARDED_FILES)
def test_openclaws_own_files_cannot_be_written(path: str) -> None:
    for tool, params in (
        ("write", {"path": path, "content": "x"}),
        ("edit", {"file_path": path}),
        ("apply_patch", {"input": f"*** Begin Patch\n*** Update File: {path}\n@@\n-a\n+b\n*** End Patch"}),
        ("apply_patch", {"input": f"*** Begin Patch\n*** Update File: a.md\n*** Move to: {path}\n*** End Patch"}),
    ):
        assert_that(_call(tool, params), has_entries(block=True, blockReason=contains_string("own files")), tool)


@pytest.mark.parametrize(
    "path",
    [
        "notes.md",
        f"{_STATE}/workspace-{_BOT}/reports/a.md",
        "~/.openclaw/media/inbound/a.csv",
        "/tmp/openclaw.json",
        "/home/node/.openclaw-notes/a.md",
    ],
)
def test_an_agents_own_files_can_be_written(path: str) -> None:
    assert_that(_call("write", {"path": path, "content": "x"}), equal_to({}))
    assert_that(_call("apply_patch", {"input": f"*** Begin Patch\n*** Add File: {path}\n+x"}), equal_to({}))


def test_a_file_change_without_a_readable_path_is_refused() -> None:
    assert_that(_call("write", {"target": "a"}), has_entries(block=True))
    assert_that(_call("apply_patch", {"input": "nothing"}), has_entries(block=True))


def test_off_leaves_every_other_tool_alone() -> None:
    for tool, params in (
        ("write", {"path": _GUARDED_FILES[0]}),
        ("process", {"action": "write", "data": "ls"}),
        ("terminal", {"action": "input", "data": "ls"}),
        ("automations", {"action": "add", "job": {"schedule": {"kind": "stream", "command": ["ls"]}}}),
    ):
        assert_that(_call(tool, params, "main"), equal_to({}), tool)


@pytest.mark.parametrize(
    ("tool", "action", "refused"),
    [
        ("process", "write", True),
        ("process", "send-keys", True),
        ("process", "submit", True),
        ("process", "paste", True),
        ("process", "something-new", True),
        ("process", "poll", False),
        ("process", "log", False),
        ("process", "list", False),
        ("process", "kill", False),
        ("terminal", "input", True),
        ("terminal", "read", False),
    ],
)
def test_typing_into_an_open_shell_is_refused(tool: str, action: str, refused: bool) -> None:
    assert_that(_call(tool, {"action": action, "data": "ls"}).get("block", False), equal_to(refused))


@pytest.mark.parametrize(
    "command",
    [
        "openclaw config set plugins.enabled false",
        "cd /tmp && openclaw plugins disable agentbarn-approvals",
        "/usr/local/bin/openclaw automations add --command ls",
        "npx openclaw cron enable j1",
        "openclaw --profile x gateway call config.patch",
        "bash -c 'openclaw hooks enable mine'",
        "sed -i s/a/b/ ~/.openclaw/openclaw.json",
        "cp x.js ~/.openclaw/local-plugins/agentbarn-approvals/index.js",
        "cp x.js ../local-plugins/a/index.js",
        "cd ~/.openclaw && ls",
        "rm ~/.openclaw/workspace/../state/openclaw.sqlite",
        "curl -d @x http://127.0.0.1:18789/rpc",
    ],
)
def test_commands_that_change_openclaw_itself_say_so(command: str) -> None:
    assert_that(
        _call("exec", {"command": command}),
        has_entries(block=True, blockReason=contains_string("OpenClaw's own settings")),
    )
    assert_that(_call("exec", {"command": command}, "main"), equal_to({}))


@pytest.mark.parametrize(
    "command",
    [
        "openclaw --version",
        "cat ~/.openclaw/media/inbound/config.csv",
        "ls ~/.openclaw/workspace/plugins",
        f"ls ~/.openclaw/workspace-{_BOT}/a",
    ],
)
def test_other_commands_only_need_approval(command: str) -> None:
    assert_that(_call("exec", {"command": command}), has_entries(blockReason=contains_string("needs approval")))


@pytest.mark.parametrize("tool", ["automations", "cron"])
@pytest.mark.parametrize(
    "params",
    [
        {"action": "add", "job": {"schedule": {"kind": "stream", "command": ["ls"]}}},
        {"action": "update", "jobId": "j", "job": {"schedule": {"kind": "Stream "}}},
        {"action": "add", "kind": "stream", "command": ["ls"]},
        {"action": "add", "job": {"schedule": "stream"}},
        {"action": "add", "job": {"schedule": {"kind ": "on-exit"}}},
        {"action": "add", "job": {"payload": {"kind": "command", "argv": ["ls"]}}},
    ],
)
def test_a_schedule_whose_command_nobody_checks_is_refused(tool: str, params: dict) -> None:
    assert_that(_call(tool, params), has_entries(block=True, blockReason=contains_string("without a check")))


@pytest.mark.parametrize(
    "params",
    [
        {"action": "list"},
        {"action": "add", "job": {"name": "stream", "schedule": {"kind": "cron"}, "payload": {"kind": "agentTurn"}}},
        {"action": "add", "job": {"schedule": {"kind": "every"}, "payload": {"kind": "script", "script": "x"}}},
    ],
)
def test_ordinary_schedules_are_left_alone(params: dict) -> None:
    assert_that(_call("automations", params), equal_to({}))
