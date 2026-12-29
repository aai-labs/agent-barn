import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from hamcrest import (
    assert_that,
    contains_exactly,
    contains_string,
    equal_to,
    greater_than,
    has_entries,
    has_length,
    less_than_or_equal_to,
    not_,
)

_PLUGIN = Path(__file__).parents[2] / "domains" / "agents" / "scripts" / "openclaw" / "plugins" / "agentbarn-approvals"
_BOT = "bbbbbbbb-bbbb-4ccc-8ddd-eeeeeeeeeeee"
_WEB = {"channel": "webchat"}
_SESSION = "agent:main:connection:c1:u1:main"
_STEP = "workflow-018f0f6d-2d51-7d82-a8ef-1b646c15bd8e"
_ENV = {
    "INGEST_URL": "http://ingest.test/v1",
    "AGENT_ID": "parent-id",
    "INGEST_API_KEY": "parent-key",
    "OPENCLAW_GATEWAY_TOKEN": "gateway-key",
}
_DRIVE = """
import http from "node:http";
const { default: plugin } = await import(process.argv[1]);
const { mode, agent, verdict, replies, calls } = JSON.parse(process.argv[2]);
const asked = [];
const checked = [];
globalThis.fetch = async (url, options) => {
  checked.push(JSON.parse(options.body).command);
  return { ok: true, status: 200, json: async () => ({ verdict }) };
};
const server = http.createServer((request, response) => {
  let body = "";
  request.on("data", (chunk) => { body += chunk; });
  request.on("end", () => {
    asked.push({ path: request.url, key: request.headers.authorization, ...JSON.parse(body) });
    const reply = replies.shift();
    if (reply === "hang") return;
    response.writeHead(reply.status ?? 200, { "content-type": "application/json" });
    response.end(JSON.stringify({ choice: reply.choice ?? null }));
  });
});
await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
const agentPorts = { [agent]: server.address().port };
const stepPorts = agentPorts;
const hooks = {};
const limits = {};
plugin.register({
  pluginConfig: { modes: { [agent]: mode }, agentPorts, stepPorts },
  logger: { warn() {} },
  registerInteractiveHandler() {}, on: (name, handler, given) => { hooks[name] = handler; limits[name] = given?.timeoutMs; },
});
hooks.before_agent_run({ prompt: "tidy up", messages: [] }, { runId: "r1" });
const now = Date.now;
let shift = 0;
Date.now = () => now() + shift;
const results = [];
for (const { tool, params, ctx, later, model, abortAfter } of calls) {
  shift += later ?? 0;
  if (model) hooks.model_call_started({ runId: "r1" }, { runId: "r1" });
  const stop = new AbortController();
  if (abortAfter) setTimeout(() => stop.abort(), abortAfter);
  const context = { runId: "r1", agentId: agent, abortSignal: stop.signal, ...ctx };
  results.push((await hooks.before_tool_call({ toolName: tool, params }, context)) ?? {});
}
console.log(JSON.stringify({ asked, checked, results, limits }));
process.exit(0);
"""


def _call(command: str = "rm notes.md", **given) -> dict:
    return {
        "tool": "exec",
        "params": {"command": command},
        "ctx": {"requester": _WEB, "sessionKey": _SESSION},
        **given,
    }


def _ask(mode: str, replies: list, calls: list[dict], *, agent: str = "main", verdict: str = "ask") -> dict:
    node = shutil.which("node")
    assert node is not None, "node is required to exercise the OpenClaw plugin"
    given = {"mode": mode, "agent": agent, "verdict": verdict, "replies": replies, "calls": calls}
    result = subprocess.run(
        [node, "--input-type=module", "-e", _DRIVE, (_PLUGIN / "index.js").as_uri(), json.dumps(given)],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
        env={**os.environ, "HOME": "/home/node", **_ENV},
    )
    return json.loads(result.stdout)


def _refused(reason: str):
    return has_entries(block=True, blockReason=contains_string(reason))


@pytest.mark.parametrize(("mode", "choices"), [("auto", ["once", "deny"]), ("manual", ["once", "session", "deny"])])
def test_a_command_waits_for_the_person_and_then_runs(mode: str, choices: list[str]) -> None:
    result = _ask(mode, [{"choice": "once"}], [_call()])

    assert_that(result["results"], equal_to([{}]))
    assert_that(
        result["asked"][0],
        has_entries(path="/approval", session_key=_SESSION, command="rm notes.md", choices=choices),
    )


def test_openclaw_gives_the_check_longer_than_a_person_has_to_answer() -> None:
    result = _ask("manual", [{"choice": "once"}], [_call()])

    assert_that(result["limits"]["before_tool_call"], greater_than(300_000))


def test_an_unanswered_question_is_not_asked_again_in_the_same_turn() -> None:
    result = _ask("manual", [{"choice": None}, {"choice": "once"}], [_call(), _call(model=True)])

    assert_that(result["results"], contains_exactly(*[_refused("nobody answered in time")] * 2))
    assert_that(result["asked"], has_length(1))


def test_auto_asks_only_about_what_the_check_does_not_clear() -> None:
    result = _ask("auto", [], [_call("ls")], verdict="run")

    assert_that((result["results"], result["asked"]), equal_to(([{}], [])))


@pytest.mark.parametrize(
    ("reply", "reason"),
    [
        ({"choice": "deny"}, "denied"),
        ({"choice": None}, "nobody answered in time"),
        ({"choice": "always"}, "nobody answered in time"),
        ({"status": 404}, "can't ask for it here"),
        ({"status": 500}, "could not be asked for"),
    ],
    ids=["denied", "expired", "not-offered", "no-conversation", "broken"],
)
def test_a_command_without_a_yes_does_not_run(reply: dict, reason: str) -> None:
    assert_that(_ask("auto", [reply], [_call()])["results"][0], _refused(reason))


def test_an_answer_for_the_conversation_covers_only_that_conversation() -> None:
    elsewhere = {"requester": _WEB, "sessionKey": "agent:main:connection:c1:u2:main"}

    result = _ask("manual", [{"choice": "session"}, {"choice": "deny"}], [_call(), _call("ls"), _call(ctx=elsewhere)])

    assert_that(result["results"][:2], equal_to([{}, {}]))
    assert_that(result["results"][2], _refused("denied"))
    assert_that(result["asked"], has_length(2))


def test_allowing_a_conversation_never_allows_a_blocked_command() -> None:
    result = _ask("manual", [{"choice": "session"}], [_call(), _call("rm -rf /"), _call("openclaw config set a b")])

    assert_that(result["results"][1], _refused("always blocked"))
    assert_that(result["results"][2], _refused("OpenClaw's own settings"))


def test_auto_does_not_accept_an_answer_for_the_whole_conversation() -> None:
    assert_that(_ask("auto", [{"choice": "session"}], [_call()])["results"][0], has_entries(block=True))


def test_the_person_sees_everything_that_changes_how_the_command_runs() -> None:
    params = {
        "command": "make",
        "workdir": "/srv/app",
        "env": {"TOKEN": "hunter2"},
        "elevated": True,
        "host": "node",
        "node": "laptop",
    }

    shown = _ask("auto", [{"choice": "once"}], [_call(params=params)])["asked"][0]["command"]

    for part in ("make", "/srv/app", "TOKEN", "elevated", "laptop"):
        assert_that(shown, contains_string(part))
    assert_that(shown, not_(contains_string("hunter2")))


def test_the_commands_of_one_model_reply_share_one_window() -> None:
    calls = [_call(), _call(later=200_000), _call(later=200_000), _call(model=True)]

    result = _ask("manual", [{"choice": "once"}, {"choice": "once"}, {"choice": "once"}], calls)

    assert_that([bool(entry.get("block")) for entry in result["results"]], equal_to([False, False, True, False]))
    assert_that(result["results"][2], _refused("nobody answered in time"))
    assert_that(result["asked"][1]["timeout_ms"], less_than_or_equal_to(100_000))


def test_stopping_the_turn_ends_the_question() -> None:
    result = _ask("manual", ["hang"], [_call(abortAfter=200)])

    assert_that(result["results"][0], has_entries(block=True))


@pytest.mark.parametrize("tool", [("process", "write"), ("terminal", "input")])
def test_typing_into_an_open_shell_asks(tool: tuple[str, str]) -> None:
    name, action = tool
    call = _call(tool=name, params={"action": action, "data": "rm notes.md\n", "sessionId": "s1"})

    auto = _ask("auto", [{"choice": "once"}], [call], verdict="run")
    manual = _ask("manual", [{"choice": "session"}], [_call(), call])

    assert_that((auto["results"], auto["checked"]), equal_to(([{}], [])))
    assert_that(auto["asked"][0]["command"], contains_string("rm notes.md"))
    assert_that((manual["results"], len(manual["asked"])), equal_to(([{}, {}], 1)))


@pytest.mark.parametrize("requester", [None, {"channel": "telegram"}])
def test_typing_into_an_open_shell_is_refused_when_nobody_is_there(requester: dict | None) -> None:
    call = _call(tool="process", params={"action": "write", "data": "ls"}, ctx={"requester": requester})

    assert_that(_ask("manual", [], [call])["results"][0], _refused("nobody is here"))


def test_a_sub_agent_of_a_web_chat_does_not_ask() -> None:
    sub_agent = _call(ctx={"requester": _WEB, "sessionKey": "agent:main:subagent:1"})

    result = _ask("manual", [], [sub_agent], verdict="run")

    assert_that((result["results"], result["asked"], result["checked"]), equal_to(([{}], [], ["rm notes.md"])))


def test_a_bot_asks_through_its_own_adapter() -> None:
    session = f"agent:{_BOT}:connection:c2:u1:main"
    result = _ask("manual", [{"choice": "once"}], [_call(ctx={"requester": _WEB, "sessionKey": session})], agent=_BOT)

    assert_that((result["results"], result["asked"][0]["session_key"]), equal_to(([{}], session)))


def _step_call(command: str = "rm notes.md", agent: str = "main", **params) -> dict:
    session = f"agent:{agent}:{_STEP}"
    return _call(params={"command": command, **params}, ctx={"requester": _WEB, "sessionKey": session})


@pytest.mark.parametrize("agent", ["main", _BOT])
@pytest.mark.parametrize("mode", ["auto", "manual"])
def test_a_workflow_step_asks_through_its_trigger_server(mode: str, agent: str) -> None:
    result = _ask(mode, [{"choice": "once"}], [_step_call(agent=agent)], agent=agent)

    assert_that(result["results"], equal_to([{}]))
    assert_that(
        result["asked"],
        contains_exactly(
            has_entries(
                path="/agent-triggers/v1/workflow-steps/approvals",
                key="Bearer gateway-key",
                session_key=f"agent:{agent}:{_STEP}",
                run_id="r1",
                command="rm notes.md",
                age_seconds=less_than_or_equal_to(5),
            )
        ),
    )


def test_a_workflow_step_shows_the_whole_command_and_how_it_runs() -> None:
    command = "echo " + "x" * 5_000 + "\u202e"
    result = _ask("manual", [{"choice": "once"}], [_step_call(command, workdir="/srv", env={"TOKEN": "s3cret"})])

    shown = "echo " + "x" * 5_000 + "\\u{202e}\nFolder: /srv\nSets: TOKEN"
    assert_that(result["asked"][0]["command"], equal_to(shown))


@pytest.mark.parametrize(
    ("reply", "reason"),
    [
        ({"choice": "deny"}, "the user denied it"),
        ({"choice": "session"}, "nobody answered in time"),
        ({"status": 409}, "could not be asked for"),
        ({"status": 404}, "can't ask for it here"),
    ],
)
def test_a_workflow_step_command_runs_only_on_a_single_yes(reply: dict, reason: str) -> None:
    result = _ask("manual", [reply], [_step_call()])

    assert_that(result["results"][0], _refused(reason))


def test_a_step_of_an_agent_without_bots_is_recognised_by_its_bare_session_name() -> None:
    call = _call(ctx={"requester": _WEB, "sessionKey": _STEP})

    result = _ask("manual", [{"choice": "once"}], [call])

    assert_that(result["results"], equal_to([{}]))
    assert_that(result["asked"][0]["path"], equal_to("/agent-triggers/v1/workflow-steps/approvals"))


def test_a_sub_agent_of_a_workflow_step_is_not_asked_about() -> None:
    call = _call(ctx={"requester": _WEB, "sessionKey": f"agent:main:subagent:{_STEP}"})

    result = _ask("manual", [], [call])

    assert_that(result["results"][0], _refused("nobody is here to give it"))
    assert_that(result["asked"], equal_to([]))


def test_an_unsupported_chat_app_cannot_be_asked() -> None:
    call = _call(
        ctx={"requester": {"channel": "signal", "senderId": "7"}, "sessionKey": "agent:main:telegram:direct:7"}
    )

    result = _ask("manual", [], [call])

    assert_that(result["results"][0], _refused("can't ask for it here"))
    assert_that(result["asked"], equal_to([]))


@pytest.mark.parametrize(
    ("hidden", "visible"),
    [("\u202e", "\\u{202e}"), ("\u200b", "\\u{200b}"), ("\x1b", "\\u{1b}"), ("\r", "\\u{d}"), ("\u2028", "\\u{2028}")],
)
def test_the_question_shows_characters_that_would_disguise_the_command(hidden: str, visible: str) -> None:
    shown = _ask("auto", [{"choice": "once"}], [_call(f"echo a{hidden}b\n\tls")])["asked"][0]["command"]

    assert_that(shown, equal_to(f"echo a{visible}b\n\tls"))


def test_details_and_command_cannot_push_each_other_out_of_the_question() -> None:
    long_details = {"command": "rm notes.md", "workdir": "/srv/" + "d" * 5_000, "elevated": True}
    long_command = {"command": "echo " + "x" * 5_000, "workdir": "/srv/app", "elevated": True}

    asked = _ask("auto", [{"choice": "once"}] * 2, [_call(params=long_details), _call(params=long_command)])["asked"]

    first, second = (question["command"] for question in asked)
    assert_that(first.startswith("rm notes.md\n"), equal_to(True))
    for part in ("Folder: /srv/app", "elevated", "more characters not shown"):
        assert_that(second, contains_string(part))
    for shown in (first, second):
        assert_that(shown, contains_string("elevated"))
        assert_that(len(shown), less_than_or_equal_to(1_600))
