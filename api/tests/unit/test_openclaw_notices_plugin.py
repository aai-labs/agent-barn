import json
import shutil
import subprocess
from pathlib import Path

import pytest
from hamcrest import assert_that, contains_string, equal_to

_PLUGIN = Path(__file__).parents[2] / "domains" / "agents" / "scripts" / "openclaw" / "plugins" / "agentbarn-notices"
_DRIVE = """
const { default: plugin } = await import(process.argv[1]);
let hook;
plugin.register({ on: (name, handler) => { if (name === "before_agent_reply") hook = handler; }, registerTool() {}, registerAgentToolResultMiddleware() {} });
console.log(JSON.stringify(hook(...JSON.parse(process.argv[2])) ?? null));
"""
_DRIVE_PROGRESS = """
const { default: plugin } = await import(process.argv[1]);
const hooks = {};
let factory;
let middleware;
plugin.register({
  on: (name, handler) => { hooks[name] = handler; },
  registerTool: (made) => { factory = made; },
  registerAgentToolResultMiddleware: (handler) => { middleware = handler; },
});
const realNow = Date.now;
let offset = 0;
Date.now = () => realNow() + offset;
const sent = [];
const results = [];
for (const step of JSON.parse(process.argv[2])) {
  offset += step.advanceMs ?? 0;
  const { messages, ...run } = step.run ?? {};
  if (step.run) hooks.before_agent_run({ messages }, run);
  if (step.result) {
    const result = { content: [{ type: "text", text: "output" }], details: { status: "completed" } };
    const event = { toolName: "exec", result, ...step.result };
    const changed = middleware(event, { sessionKey: step.sessionKey });
    results.push((changed?.result.content ?? []).map((part) => part.text));
  }
  if (step.open) factory({ messageChannel: "slack", delivery: { send() {} }, ...step.open });
  if (!step.post) continue;
  const send = async ({ text }) => {
    if (step.fails) throw new Error("down");
    sent.push(text);
  };
  const { noDelivery, message = "Starting on the report.", ...ctx } = step.post;
  const tool = factory({ messageChannel: "slack", ...ctx, ...(noDelivery ? {} : { delivery: { send } }) });
  results.push(JSON.parse((await tool.execute("call", { message })).content[0].text));
}
console.log(JSON.stringify({ sent, results }));
"""
_MINUTE_MS = 60_000
_SLACK = "agent:main:slack:channel:c1:thread:17.1"
_BOT_SLACK = "agent:bbbbbbbb-bbbb-4ccc-8ddd-eeeeeeeeeeee:slack:channel:c1:thread:17.1"
_RUN = {"run": {"sessionKey": _SLACK, "runId": "r1"}}
_POST = {"post": {"sessionKey": _SLACK}}
_OPEN = {"open": {"sessionKey": _SLACK}}
_RESULT = {"result": {}, "sessionKey": _SLACK}
_RESUME = (
    "[System] Your previous turn was interrupted by a gateway restart while OpenClaw was waiting on tool/model work."
)
_WEB_CHAT = "agent:main:connection:c1:user:main"


@pytest.mark.parametrize(
    ("session_key", "run_id", "body", "handled"),
    [
        (_WEB_CHAT, "e588eff1", _RESUME, True),
        (_WEB_CHAT, "chatcmpl_1", _RESUME, False),
        (_WEB_CHAT, "e588eff1", "What happened to my report?", False),
        ("agent:main:slack:channel:c1", "e588eff1", _RESUME, False),
        (_WEB_CHAT, None, _RESUME, False),
    ],
)
def test_only_openclaws_own_resume_of_a_connection_turn_is_ended(session_key, run_id, body, handled):
    node = shutil.which("node")
    assert node is not None, "node is required to exercise the OpenClaw plugin"
    call = json.dumps([{"cleanedBody": body}, {"sessionKey": session_key, "runId": run_id}])
    result = subprocess.run(
        [node, "--input-type=module", "-e", _DRIVE, (_PLUGIN / "index.js").as_uri(), call],
        check=True,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert_that(json.loads(result.stdout), equal_to({"handled": True} if handled else None))


def _progress(*steps: dict) -> dict:
    node = shutil.which("node")
    assert node is not None, "node is required to exercise the OpenClaw plugin"
    result = subprocess.run(
        [
            node,
            "--input-type=module",
            "-e",
            _DRIVE_PROGRESS,
            (_PLUGIN / "index.js").as_uri(),
            json.dumps(steps),
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=20,
    )
    return json.loads(result.stdout)


def _posted(output: dict) -> list[bool]:
    return ["success" in result for result in output["results"]]


def test_updates_wait_ten_minutes_and_stop_after_five():
    later = {**_POST, "advanceMs": 10 * _MINUTE_MS}
    output = _progress(_RUN, _POST, {**_POST, "advanceMs": 9 * _MINUTE_MS}, *[later] * 6)

    assert_that(_posted(output), equal_to([True, False, *[True] * 5, False]))
    assert_that(len(output["sent"]), equal_to(6))


def test_a_new_run_starts_again_and_a_retry_does_not():
    new_run = {"run": {"sessionKey": _SLACK, "runId": "r2"}}

    assert_that(_posted(_progress(_RUN, _POST, _RUN, _POST, new_run, _POST)), equal_to([True, False, True]))


def test_a_bot_has_its_own_limits():
    bot = {"sessionKey": _BOT_SLACK}

    output = _progress(_RUN, {"run": {**bot, "runId": "r2"}}, _POST, {"post": bot}, {"post": bot})

    assert_that(_posted(output), equal_to([True, True, False]))


def test_a_failed_post_does_not_count():
    output = _progress(_RUN, {**_POST, "fails": True}, _POST)

    assert_that(output["results"][0]["error"], contains_string("Carry on"))
    assert_that(_posted(output), equal_to([False, True]))


def test_an_empty_message_is_not_posted():
    output = _progress(_RUN, {"post": {"sessionKey": _SLACK, "message": " "}}, _POST)

    assert_that(_posted(output), equal_to([False, True]))


@pytest.mark.parametrize(
    ("ctx", "answer"),
    [
        ({"sessionKey": _WEB_CHAT, "messageChannel": "webchat"}, "Not needed here"),
        ({"sessionKey": "agent:main:cron:j1:run:1"}, "Not needed here"),
        ({"sessionKey": "agent:main:subagent:s1"}, "Not needed here"),
        ({"sessionKey": "agent:main:boot"}, "Not needed here"),
        ({"sessionKey": "agent:main:whatsapp:direct:1", "noDelivery": True}, "can't be posted in this chat"),
    ],
)
def test_progress_is_refused_where_nobody_needs_it(ctx, answer):
    output = _progress({"post": ctx})

    assert_that(output["results"][0]["error"], contains_string(answer))
    assert_that(output["sent"], equal_to([]))


def test_the_manifest_declares_the_tool():
    manifest = json.loads((_PLUGIN / "openclaw.plugin.json").read_text())

    assert_that(
        manifest["contracts"], equal_to({"tools": ["agentbarn_progress"], "agentToolResultMiddleware": ["openclaw"]})
    )


def _reminders(output: dict) -> list[bool]:
    return [len(result) == 2 for result in output["results"] if isinstance(result, list)]


def test_after_a_minute_one_result_reminds_the_agent_to_post_a_start_message():
    before = {**_RESULT, "advanceMs": _MINUTE_MS - 1000}
    output = _progress(_OPEN, _RUN, before, {**_RESULT, "advanceMs": 1000}, _RESULT)

    assert_that(_reminders(output), equal_to([False, True, False]))
    assert_that(output["results"][1][0], equal_to("output"))
    assert_that(output["results"][1][1], contains_string("start message"))


def test_ten_minutes_after_a_post_the_agent_is_reminded_to_post_an_update():
    later = {**_RESULT, "advanceMs": 10 * _MINUTE_MS}
    output = _progress(_RUN, _POST, _RESULT, later, _POST, _RESULT)

    assert_that(_reminders(output), equal_to([False, True, False]))
    assert_that(output["results"][2][1], contains_string("post one update"))


def test_no_reminder_follows_the_last_update():
    later = {**_POST, "advanceMs": 10 * _MINUTE_MS}

    assert_that(
        _reminders(_progress(_RUN, _POST, *[later] * 5, {**_RESULT, "advanceMs": 10 * _MINUTE_MS})), equal_to([False])
    )


@pytest.mark.parametrize(
    ("opened", "run", "result"),
    [
        ({"messageChannel": "webchat"}, {}, {}),
        ({"delivery": None}, {}, {}),
        ({}, {"messages": [{"role": "custom", "content": "[OpenClaw room event]"}]}, {}),
        ({}, {}, {"toolName": "agentbarn_progress"}),
        ({"sessionKey": "agent:main:cron:j1:run:1"}, {}, {}),
    ],
)
def test_no_reminder_where_the_tool_cannot_post(opened, run, result):
    session = opened.get("sessionKey", _SLACK)
    output = _progress(
        {"open": {"sessionKey": session, **opened}},
        {"run": {"sessionKey": session, "runId": "r1", **run}},
        {"result": result, "sessionKey": session, "advanceMs": _MINUTE_MS},
    )

    assert_that(_reminders(output), equal_to([False]))
