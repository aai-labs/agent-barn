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
_WHATSAPP_GROUP = "agent:main:whatsapp:group:120363@g.us"
_DRIVE = """
const { default: plugin } = await import(process.argv[1]);
const { mode, channel, group, steps, config, failSend, people, held } = JSON.parse(process.argv[2]);
const session = process.argv[3];
const tails = new Map(held.map((key) => [JSON.stringify(key), Promise.resolve()]));
if (held.length) globalThis[Symbol.for("openclaw.foregroundReplyFences")] = { tails };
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
  if (step.teamsPress) {
    const { actions } = sent[0].payload.channelData.msteams.presentationCard;
    step.message = JSON.stringify(actions.find(({ title }) => title === step.teamsPress).data);
  }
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
    if (step.choice) payload[1] = step.choice;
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
const stillHeld = [...tails.keys()].map((key) => JSON.parse(key));
console.log(JSON.stringify({ stillHeld, sent, results, handled, replies, edits, settled }));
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
    session: str = _SESSION,
    held: list[list[str]] | None = None,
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
        "held": held or [],
    }
    result = subprocess.run(
        [node, "--input-type=module", "-e", _DRIVE, _PLUGIN.as_uri(), json.dumps(given), session],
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


@pytest.mark.parametrize("channel", ["slack", "telegram"])
def test_other_talk_in_a_room_reaches_the_agent_and_leaves_the_question_open(channel: str) -> None:
    steps = {"command": "rm notes.md"}, {"message": "deny everything he says"}, {"message": "deny"}
    result = _drive(*steps, channel=channel)

    assert_that(result["handled"], equal_to([None, None, {"handled": True}]))
    assert_that(result["results"][0], _refused("denied"))


@pytest.mark.parametrize(
    ("channel", "how"),
    [
        ("discord", "reply to this message with"),
        ("whatsapp", "reply to this message with"),
        ("msteams", "mention me with"),
    ],
)
def test_other_talk_is_stopped_where_it_would_hold_up_the_answer(channel: str, how: str) -> None:
    steps = {"command": "rm notes.md"}, {"message": "hmm"}, {"message": "deny"}
    result = _drive(*steps, channel=channel, session=_WHATSAPP_GROUP)

    assert_that(result["handled"], equal_to([None, {"handled": True}, {"handled": True}]))
    assert_that(result["sent"][1]["text"], contains_string(f"Please {how} one of: approve"))
    assert_that(result["results"][0], _refused("denied"))


def test_each_person_in_a_room_is_told_once_how_to_answer() -> None:
    talk = [{"message": "hmm", "sender": sender} for sender in ("u1", "u1", "u2")]
    result = _drive({"command": "rm notes.md"}, *talk, {"message": "deny"}, channel="discord")

    assert_that(result["handled"], equal_to([None, *[{"handled": True}] * 4]))
    assert_that(result["sent"], has_length(3))


def test_a_direct_chat_is_told_every_time() -> None:
    talk = [{"message": "hmm"}, {"message": "yes"}]
    result = _drive({"command": "rm notes.md"}, *talk, {"message": "deny"}, channel="discord", group=False)

    assert_that(result["sent"], has_length(3))


def test_a_press_for_a_choice_that_was_not_offered_leaves_the_question_open() -> None:
    forged = {"press": "Deny", "choice": "session"}
    result = _drive({"command": "rm notes.md"}, forged, {"press": "Deny"}, mode="auto")

    assert_that(result["replies"], equal_to(["That approval is no longer active."]))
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
        ("msteams", True, "mention me with"),
        ("msteams", False, "reply with"),
    ],
)
def test_the_question_says_how_to_answer(channel: str, group: bool, how: str) -> None:
    result = _drive({"command": "rm a"}, {"message": "deny"}, channel=channel, group=group)

    [message] = result["sent"]
    text = _teams_card(message)["body"][-1]["text"] if channel == "msteams" else message["text"]
    assert_that(text, contains_string(f"Press a button, or {how} one of:"))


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


def test_an_app_that_cannot_ask_says_so() -> None:
    result = _drive({"command": "rm notes.md"}, channel="signal")

    assert_that(result["results"][0], _refused("can't ask for it here yet"))
    assert_that(result["sent"], empty())


def _teams_card(message: dict) -> dict:
    return message["payload"]["channelData"]["msteams"]["presentationCard"]


def _teams_press(result: dict, label: str) -> str:
    [action] = [action for action in _teams_card(result["sent"][0])["actions"] if action["title"] == label]
    assert_that(action["type"], equal_to("Action.Submit"))
    return json.dumps(action["data"])


@pytest.mark.parametrize(
    ("press", "outcome", "confirmed"),
    [
        ("Allow once", equal_to({}), "Allowed once"),
        ("Allow for this conversation", equal_to({}), "Allowed for this conversation"),
        ("Deny", _refused("denied"), "Denied"),
    ],
)
def test_a_teams_button_arrives_as_a_message_and_answers(press: str, outcome, confirmed: str) -> None:
    result = _drive({"command": "rm notes.md"}, {"teamsPress": press}, channel="msteams")

    assert_that(result["results"][0], outcome)
    assert_that(result["handled"][1], equal_to({"handled": True}))
    assert_that(result["sent"][1], has_entries(to="c1", threadId="171.1", text=confirmed))


def test_an_old_teams_button_does_nothing_and_never_reaches_the_agent() -> None:
    result = _drive({"command": "rm notes.md"}, {"message": "deny"}, {"teamsPress": "Allow once"}, channel="msteams")

    assert_that(result["results"][0], _refused("denied"))
    assert_that(result["handled"][2], equal_to({"handled": True}))
    assert_that(result["sent"][1]["text"], equal_to("That approval is no longer active."))


def test_a_teams_button_does_not_count_in_another_conversation() -> None:
    elsewhere = {"teamsPress": "Allow once", "session": "agent:main:msteams:channel:c2", "to": "c2"}

    result = _drive({"command": "rm notes.md", "open": True}, elsewhere, channel="msteams")

    assert_that(result["settled"], equal_to([False]))
    assert_that(result["sent"][1], has_entries(to="c2", text="That approval is no longer active."))


def test_teams_shows_the_command_as_plain_text() -> None:
    command = "echo '[good](https://evil.test)'\nrm **notes**"
    result = _drive({"command": command}, {"message": "deny"}, channel="msteams")

    lines = [block for block in _teams_card(result["sent"][0])["body"] if block["type"] == "RichTextBlock"]
    shown = [line["inlines"][0]["text"] for line in lines]
    assert_that(shown, equal_to(command.split("\n")))


@pytest.mark.parametrize("words", ["approve", "@37060000000 approve"])
def test_whatsapp_is_answered_by_typing(words: str) -> None:
    result = _drive({"command": "rm notes.md"}, {"message": words}, channel="whatsapp", session=_WHATSAPP_GROUP)

    [message] = result["sent"]
    assert_that(message["payload"], equal_to({"text": message["text"]}))
    assert_that(message["text"], contains_string("To answer, reply to this message with one of: approve"))
    assert_that(message["text"], not_(contains_string("button")))
    assert_that(result["results"][0], equal_to({}))


@pytest.mark.parametrize(
    ("group", "session", "to"),
    [
        (True, _WHATSAPP_GROUP, "120363@g.us"),
        (True, f"{_WHATSAPP_GROUP}:thread:whatsapp-account-work", "120363@g.us"),
        (False, "agent:main:whatsapp:direct:+370600", "u1"),
    ],
)
def test_whatsapp_is_asked_in_the_chat_the_request_came_from(group: bool, session: str, to: str) -> None:
    steps = {"command": "rm a"}, {"message": "deny"}
    result = _drive(*steps, channel="whatsapp", group=group, session=session)

    assert_that(result["sent"][0]["to"], equal_to(to))


@pytest.mark.parametrize("channel", ["discord", "msteams", "whatsapp"])
def test_answers_do_not_wait_behind_the_turn_that_asks(channel: str) -> None:
    mine = ["foreground", channel, "default", _WHATSAPP_GROUP, "group", "x"]
    others = [
        ["foreground", channel, "default", "agent:main:whatsapp:group:other@g.us", "group", "y"],
        ["foreground", "slack", "default", _WHATSAPP_GROUP, "group", "x"],
    ]
    steps = {"command": "rm a"}, {"message": "deny"}
    result = _drive(*steps, channel=channel, session=_WHATSAPP_GROUP, held=[mine, *others])

    assert_that(result["stillHeld"], equal_to(others))


def test_whatsapp_marks_the_question_as_the_agents_in_your_own_chat() -> None:
    config = {"channels": {"whatsapp": {"responsePrefix": "🤖"}}}

    result = _drive({"command": "rm a"}, {"message": "deny"}, channel="whatsapp", group=False, config=config)

    assert_that(result["sent"][0]["text"].startswith("🤖 This command needs approval"), equal_to(True))


def test_a_pressed_question_shows_what_was_decided() -> None:
    result = _drive({"command": "echo '<!channel>'"}, {"press": "Allow once"})

    assert_that(result["edits"], has_length(1))
    assert_that(result["edits"][0], has_entries(blocks=[], text=contains_string("Allowed once")))
    assert_that(result["edits"][0]["text"], not_(contains_string("<!channel>")))
