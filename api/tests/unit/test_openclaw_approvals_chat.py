import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from hamcrest import (
    assert_that,
    contains_string,
    empty,
    equal_to,
    has_entries,
    has_length,
    not_,
)

_PLUGIN = Path(__file__).resolve().parents[2] / "domains/agents/scripts/openclaw/plugins/agentbarn-approvals/index.js"
_SESSION = "agent:main:slack:channel:c1:thread:171.1"
_DRIVE = """
const { default: plugin } = await import(process.argv[1]);
const { mode, channel, group, steps, config, failSend, people } = JSON.parse(process.argv[2]);
const session = process.argv[3];
const hooks = {};
const presses = {};
const sent = [];
const replies = [];
const edits = [];
globalThis.fetch = async () => ({ ok: true, status: 200, json: async () => ({ verdict: "ask" }) });
if (people) {
  globalThis[Symbol.for("agentbarn.slackSenderIsPerson")] = async ({ senderId }) => people.includes(senderId);
}
const adapter = {
  renderPresentation: async ({ payload }) => ({ ...payload, rendered: true }),
  sendPayload: async (given) => {
    if (failSend) throw new Error("provider is down");
    sent.push(given);
  },
};
plugin.register({
  pluginConfig: { modes: { main: mode } },
  logger: { warn() {} },
  runtime: { config: { current: () => config }, channel: { outbound: { loadAdapter: async () => adapter } } },
  on: (name, handler) => { hooks[name] = handler; },
  registerInteractiveHandler: ({ channel: name, handler }) => { presses[name] = handler; },
});
const now = Date.now;
let shift = 0;
Date.now = () => now() + shift;
const wait = () => new Promise((resolve) => setTimeout(resolve, 20));
const buttons = (at) => sent.at(at).payload.presentation.blocks.find((block) => block.type === "buttons").buttons;
const results = [];
const handled = [];
const pending = [];
for (const step of steps) {
  if (step.message) {
    const key = step.session ?? session;
    const base = { sessionKey: key, senderId: step.sender ?? "u1" };
    const ctx = { ...base, channelId: channel, accountId: "default", conversationId: step.to ?? "c1" };
    hooks.message_received({ ...base, content: step.message, threadId: step.thread ?? "171.1" }, ctx);
    const event = { ...base, channel, content: step.message, isGroup: group };
    handled.push((await hooks.before_dispatch(event, ctx)) ?? null);
  } else if (step.command) {
    shift += step.later ?? 0;
    const stop = new AbortController();
    if (step.abort) setTimeout(() => stop.abort(), step.abort);
    const key = step.session ?? session;
    const requester = { channel, accountId: "default", senderId: "u1" };
    const ctx = { runId: "r1", agentId: "main", sessionKey: key, requester, abortSignal: stop.signal };
    const at = results.push(null) - 1;
    const call = hooks.before_tool_call({ toolName: "exec", params: { command: step.command } }, ctx);
    pending.push(Promise.resolve(call).then((result) => { results[at] = result ?? {}; }));
  } else if (step.press) {
    const button = buttons(step.at ?? -1).find(({ label }) => label === step.press);
    const [, ...payload] = button.action.value.split(":");
    const data = { payload: payload.join(":") };
    await presses[channel]({
      channel,
      accountId: step.account ?? "default",
      senderId: step.sender ?? "u2",
      callback: data,
      interaction: data,
      respond: {
        reply: async ({ text }) => { replies.push(text); },
        editMessage: async (given) => { edits.push(given); },
      },
    });
  }
  await wait();
}
const settled = results.map((result) => result !== null);
if (!steps.some((step) => step.open)) await Promise.all(pending);
console.log(JSON.stringify({ sent, results, handled, replies, edits, settled }));
process.exit(0);
"""


def _drive(
    *steps: dict,
    mode: str = "manual",
    channel: str = "slack",
    group: bool = True,
    config: dict | None = None,
    fail_send: bool = False,
    people: list[str] | None = None,
) -> dict:
    node = shutil.which("node")
    assert node is not None, "node is required to exercise the OpenClaw plugin"
    given = {
        "mode": mode,
        "channel": channel,
        "group": group,
        "steps": [{"message": "please tidy up"}, *steps],
        "config": config or {},
        "failSend": fail_send,
        "people": people,
    }
    result = subprocess.run(
        [node, "--input-type=module", "-e", _DRIVE, _PLUGIN.as_uri(), json.dumps(given), _SESSION],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
        env={
            **os.environ,
            "HOME": "/home/node",
            "INGEST_URL": "http://ingest.test/v1",
            "AGENT_ID": "parent-id",
            "INGEST_API_KEY": "parent-key",
        },
    )
    return json.loads(result.stdout)


def _labels(message: dict) -> list[str]:
    [block] = [block for block in message["payload"]["presentation"]["blocks"] if block["type"] == "buttons"]
    return [button["label"] for button in block["buttons"]]


def _refused(reason: str):
    return has_entries(block=True, blockReason=contains_string(reason))


@pytest.mark.parametrize("channel", ["slack", "telegram", "discord"])
@pytest.mark.parametrize(
    ("press", "outcome"),
    [
        ("Allow once", equal_to({})),
        ("Allow for this conversation", equal_to({})),
        ("Deny", _refused("denied")),
    ],
    ids=["once", "conversation", "deny"],
)
def test_a_button_answers_in_the_conversation_that_asked(channel: str, press: str, outcome) -> None:
    result = _drive({"command": "rm notes.md"}, {"press": press}, channel=channel)

    [message] = result["sent"]
    assert_that(message, has_entries(to="c1", accountId="default", threadId="171.1"))
    assert_that(message["text"], contains_string("rm notes.md"))
    assert_that(_labels(message), equal_to(["Allow once", "Allow for this conversation", "Deny"]))
    assert_that(result["results"][0], outcome)


def test_a_button_fits_in_telegram() -> None:
    result = _drive({"command": "rm notes.md"}, {"message": "deny"}, channel="telegram")

    [block] = result["sent"][0]["payload"]["presentation"]["blocks"]
    longest = max(len(button["action"]["value"]) for button in block["buttons"])
    assert longest <= 48


def test_auto_does_not_offer_the_whole_conversation() -> None:
    result = _drive({"command": "rm notes.md"}, {"press": "Deny"}, mode="auto")

    assert_that(_labels(result["sent"][0]), equal_to(["Allow once", "Deny"]))
    assert_that(result["sent"][0]["text"], not_(contains_string("allow for this conversation")))


@pytest.mark.parametrize(
    ("words", "outcome"),
    [
        ("approve", equal_to({})),
        ("<@U0AGENT> Approve.", equal_to({})),
        ("@mia_bot  allow for this conversation", equal_to({})),
        ("<@!12345> deny", _refused("denied")),
    ],
)
def test_a_typed_answer_works_with_and_without_a_mention(words: str, outcome) -> None:
    result = _drive({"command": "rm notes.md"}, {"message": words, "sender": "u2"})

    assert_that(result["results"][0], outcome)
    assert_that(result["handled"][1], equal_to({"handled": True}))


def test_other_talk_in_a_room_reaches_the_agent_and_leaves_the_question_open() -> None:
    result = _drive({"command": "rm notes.md"}, {"message": "deny everything he says"}, {"message": "deny"})

    assert_that(result["handled"], equal_to([None, None, {"handled": True}]))
    assert_that(result["results"][0], _refused("denied"))


def test_a_direct_chat_is_told_which_answers_count() -> None:
    result = _drive({"command": "rm notes.md"}, {"message": "yes"}, {"message": "deny"}, group=False)

    assert_that(result["handled"][1], equal_to({"handled": True}))
    assert_that(result["sent"][1], has_entries(to="c1", text=contains_string("reply with one of: approve")))
    assert_that(result["results"][0], _refused("denied"))


def test_an_answer_in_another_conversation_does_not_count() -> None:
    elsewhere = {"message": "approve", "session": "agent:main:slack:channel:c2", "to": "c2"}

    result = _drive({"command": "rm notes.md", "open": True}, elsewhere)

    assert_that((result["handled"][1], result["settled"]), equal_to((None, [False])))


def test_a_button_pressed_through_another_bot_does_not_count() -> None:
    result = _drive({"command": "rm notes.md", "open": True}, {"press": "Allow once", "account": "other-bot"})

    assert_that(result["settled"], equal_to([False]))
    assert_that(result["replies"], equal_to(["That approval is no longer active."]))


@pytest.mark.parametrize("people", [["u1"], None], ids=["a bot", "nobody can tell"])
def test_a_bot_let_into_slack_cannot_approve(people: list[str] | None) -> None:
    config = {"channels": {"slack": {"accounts": {"default": {"allowBots": "mentions"}}}}}

    result = _drive(
        {"command": "rm a", "open": True}, {"message": "approve", "sender": "b1"}, config=config, people=people
    )

    assert_that((result["handled"][1], result["settled"]), equal_to((None, [False])))


def test_a_person_can_approve_where_bots_are_let_in() -> None:
    config = {"channels": {"slack": {"allowBots": "mentions"}}}

    result = _drive({"command": "rm a"}, {"message": "approve", "sender": "u2"}, config=config, people=["u2"])

    assert_that(result["results"][0], equal_to({}))


def test_a_message_elsewhere_in_the_chat_does_not_move_the_next_question() -> None:
    result = _drive(
        {"command": "rm a"}, {"message": "approve", "thread": "999.9"}, {"command": "rm b"}, {"message": "deny"}
    )

    assert_that([message["threadId"] for message in result["sent"]], equal_to(["171.1", "171.1"]))


@pytest.mark.parametrize(
    ("channel", "group", "how"),
    [
        ("slack", True, "mention me with"),
        ("telegram", True, "mention me with"),
        ("discord", True, "reply to this message with"),
        ("discord", False, "reply with"),
    ],
)
def test_the_question_says_how_to_answer(channel: str, group: bool, how: str) -> None:
    result = _drive({"command": "rm a"}, {"message": "deny"}, channel=channel, group=group)

    assert_that(result["sent"][0]["text"], contains_string(f"Press a button, or {how} one of:"))


def test_an_old_button_does_nothing() -> None:
    result = _drive({"command": "rm notes.md"}, {"message": "deny"}, {"press": "Allow once"})

    assert_that(result["results"][0], _refused("denied"))
    assert_that(result["replies"], equal_to(["That approval is no longer active."]))


def test_allowing_the_conversation_is_not_asked_again_there() -> None:
    result = _drive({"command": "rm a"}, {"press": "Allow for this conversation"}, {"command": "rm b"})

    assert_that((result["results"], len(result["sent"])), equal_to(([{}, {}], 1)))


def test_a_stopped_turn_closes_the_question() -> None:
    result = _drive({"command": "rm notes.md", "abort": 5}, {"press": "Allow once"})

    assert_that(result["results"][0], has_entries(block=True))
    assert_that(result["replies"], equal_to(["That approval is no longer active."]))


def test_a_question_that_cannot_be_sent_refuses_the_command() -> None:
    result = _drive({"command": "rm notes.md"}, fail_send=True)

    assert_that(result["results"][0], _refused("could not be asked for"))


@pytest.mark.parametrize("markup", ["<!channel>", "<@U2>", "<https://evil.test|good.test>", "```"])
def test_a_command_cannot_ping_or_disguise_itself(markup: str) -> None:
    result = _drive({"command": f"echo '{markup}'"}, {"press": "Allow once"})

    for text in (result["sent"][0]["text"].split("```")[1], result["edits"][0]["text"]):
        assert_that(text, contains_string("echo"))
        assert_that(text, not_(contains_string(markup)))


def test_a_long_command_says_how_much_is_hidden() -> None:
    result = _drive({"command": "echo " + "x" * 5_000}, {"message": "deny"})

    text = result["sent"][0]["text"]
    assert len(text) < 1_950
    assert_that(text, contains_string("more characters not shown"))


@pytest.mark.parametrize("allowed", [["U1"], ["*"]])
def test_slack_rooms_say_when_only_listed_people_can_press(allowed: list[str]) -> None:
    config = {"channels": {"slack": {"allowFrom": ["*"], "accounts": {"default": {"allowFrom": allowed}}}}}

    result = _drive({"command": "rm notes.md"}, {"message": "deny"}, config=config)

    expected = contains_string("Only people who may message me directly can use the buttons")
    assert_that(result["sent"][0]["text"], expected if allowed == ["U1"] else not_(expected))


def test_a_chat_that_was_never_seen_is_not_asked() -> None:
    result = _drive({"command": "rm a", "session": "agent:main:slack:channel:c9"})

    assert_that(result["results"][0], _refused("could not be asked for"))
    assert_that(result["sent"], empty())


@pytest.mark.parametrize("channel", ["msteams", "whatsapp"])
def test_apps_that_cannot_ask_yet_say_so(channel: str) -> None:
    result = _drive({"command": "rm notes.md"}, channel=channel)

    assert_that(result["results"][0], _refused("can't ask for it here yet"))
    assert_that(result["sent"], empty())


def test_a_pressed_question_shows_what_was_decided() -> None:
    result = _drive({"command": "echo '<!channel>'"}, {"press": "Allow once"})

    assert_that(result["edits"], has_length(1))
    assert_that(result["edits"][0], has_entries(blocks=[], text=contains_string("Allowed once")))
    assert_that(result["edits"][0]["text"], not_(contains_string("<!channel>")))
