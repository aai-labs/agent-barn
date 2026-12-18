import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from hamcrest import assert_that, equal_to, has_entries, has_length

_PLUGIN = (
    Path(__file__).parents[2] / "domains" / "agents" / "scripts" / "openclaw" / "plugins" / "agentbarn-slack-access"
)
_DRIVER = Path(__file__).parents[1] / "fixtures" / "openclaw_hook_driver.mjs"
_ROOM_GATE = "agentbarn.slackBotRoomAccess"
_ROOM = "agent:main:slack:channel:c0room:thread:1.0"
_DM = "agent:main:slack:direct:u0bot1"
_SDK_STOP_WORDS = 'export const isAbortRequestText = (text) => ["stop", "please stop"].includes(text.toLowerCase());\n'


def _run(steps: list[dict], tmp_path: Path, policy: dict, slack: dict | None = None) -> dict:
    node = shutil.which("node")
    assert node is not None, "node is required to exercise the OpenClaw plugin"
    plugin = tmp_path / "plugin"
    shutil.copytree(_PLUGIN, plugin)
    sdk = plugin / "node_modules" / "openclaw"
    sdk.mkdir(parents=True)
    exports = {"./plugin-sdk/command-primitives-runtime": "./stop-words.js"}
    (sdk / "package.json").write_text(json.dumps({"name": "openclaw", "type": "module", "exports": exports}))
    (sdk / "stop-words.js").write_text(_SDK_STOP_WORDS)
    (tmp_path / "steps.json").write_text(json.dumps(steps))
    setup = {"pluginConfig": {"agents": {"main": policy}}, "slack": slack or {}}
    (tmp_path / "setup.json").write_text(json.dumps(setup))
    done = subprocess.run(
        [node, str(_DRIVER), str(plugin / "index.js"), str(tmp_path / "steps.json"), str(tmp_path / "setup.json")],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
        env={**os.environ, "SLACK_BOT_TOKEN": "xoxb-agent"},
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def _room_check(sender: str, account: str = "default") -> dict:
    return {"global": _ROOM_GATE, "event": {"accountId": account, "channelId": "C0ROOM", "senderId": sender}}


def _dispatch(sender: str, text: str, *, group: bool = True, session: str | None = None) -> dict:
    event = {"channel": "slack", "senderId": sender, "content": text, "isGroup": group}
    if session is not None:
        event["sessionKey"] = session
    return {
        "hook": "before_dispatch",
        "event": event,
        "ctx": {"accountId": "default", "conversationId": "C0ROOM" if group else "D0BOT1"},
    }


def _run_starts(run_id: str, sender: str, session: str = _ROOM) -> dict:
    return {
        "hook": "before_agent_run",
        "event": {},
        "ctx": {"sessionKey": session, "runId": run_id, "senderId": sender},
    }


def _run_ends(run_id: str, session: str = _ROOM) -> dict:
    return {"hook": "agent_end", "event": {"runId": run_id}, "ctx": {"sessionKey": session}}


def _asks(run_id: str, *, answered: bool = False) -> dict:
    hook = "after_tool_call" if answered else "before_tool_call"
    return {"hook": hook, "event": {"toolName": "ask_user"}, "ctx": {"sessionKey": _ROOM, "runId": run_id}}


def _reply(sender: str, text: str, *, bot: bool = True, session: str = _ROOM) -> dict:
    chat_type = "direct" if ":direct:" in session else "channel"
    ctx = {"SenderId": sender, "SenderIsBot": bot, "ChatType": chat_type, "BodyForCommands": text}
    return {"hook": "reply_dispatch", "event": {"sessionKey": session, "ctx": ctx}}


_OFF = {"policy": "off", "allowed": []}
_OPEN = {"policy": "open", "allowed": []}
_ALLOWLIST = {"policy": "allowlist", "allowed": ["U0BOT1"]}
_IS_BOT = {"users.info": {"ok": True, "user": {"is_bot": True}}}
_IS_PERSON = {"users.info": {"ok": True, "user": {"is_bot": False}}}


@pytest.mark.parametrize(
    ("policy", "sender", "account", "admitted"),
    [
        (_ALLOWLIST, "U0BOT1", "default", True),
        (_ALLOWLIST, "U0BOT2", "default", False),
        (_OPEN, "U0BOT2", "default", True),
        (_OFF, "U0BOT1", "default", False),
        (_OPEN, "U0BOT1", "a-bot-without-a-policy", False),
    ],
)
def test_the_room_check_admits_only_bots_the_agents_policy_allows(
    policy: dict, sender: str, account: str, admitted: bool, tmp_path: Path
) -> None:
    output = _run([_room_check(sender, account)], tmp_path, policy)

    assert_that(output["results"], equal_to([admitted]))


@pytest.mark.parametrize("text", ["/status", "stop", "Please stop"])
def test_an_admitted_bot_cannot_run_commands_or_stop_a_turn(text: str, tmp_path: Path) -> None:
    output = _run([_room_check("U0BOT1"), _dispatch("U0BOT1", text), _reply("U0BOT1", text)], tmp_path, _ALLOWLIST)

    assert_that(output["results"][1], has_entries(handled=True))
    assert_that(output["results"][2], has_entries(handled=True))
    assert_that(output["requests"], equal_to([]))


def test_an_admitted_bot_gets_a_turn_for_a_normal_message(tmp_path: Path) -> None:
    text = "scan finished, two findings"
    output = _run([_room_check("U0BOT1"), _dispatch("U0BOT1", text), _reply("U0BOT1", text)], tmp_path, _ALLOWLIST)

    assert_that(output["results"], equal_to([True, None, None]))


def test_a_bot_dm_is_refused_even_when_the_bot_is_listed(tmp_path: Path) -> None:
    steps = [_dispatch("U0BOT1", "hello", group=False), _reply("U0BOT1", "hello", session=_DM)]

    output = _run(steps, tmp_path, _OPEN, _IS_BOT)

    assert_that(output["results"][0], has_entries(handled=True))
    assert_that(output["results"][1], has_entries(handled=True))


@pytest.mark.parametrize(("policy", "refused"), [(_OFF, True), (_ALLOWLIST, False), (_OPEN, False)])
def test_a_bot_posting_without_a_bot_id_is_found_by_lookup_and_held_to_the_policy(
    policy: dict, refused: bool, tmp_path: Path
) -> None:
    steps = [_dispatch("U0BOT1", "hi there"), _reply("U0BOT1", "hi there", bot=False)]

    output = _run(steps, tmp_path, policy, _IS_BOT)

    assert_that(output["results"][0], has_entries(handled=True) if refused else equal_to(None))
    assert_that(
        output["requests"],
        equal_to([{"method": "users.info", "params": {"user": "U0BOT1"}, "authorization": "Bearer xoxb-agent"}]),
    )


def test_an_unlisted_bot_found_by_lookup_is_refused_under_allowlist(tmp_path: Path) -> None:
    output = _run([_dispatch("U0BOT2", "hi there")], tmp_path, _ALLOWLIST, _IS_BOT)

    assert_that(output["results"][0], has_entries(handled=True))


@pytest.mark.parametrize("slack", [_IS_PERSON, {"users.info": {"ok": False, "error": "ratelimited"}}])
def test_a_person_or_a_failed_lookup_is_answered_and_looked_up_once(slack: dict, tmp_path: Path) -> None:
    steps = [_dispatch("U0PAT", "/status"), _dispatch("U0PAT", "stop"), _reply("U0PAT", "stop", bot=False)]

    output = _run(steps, tmp_path, _OFF, slack)

    assert_that(output["results"], equal_to([None, None, None]))
    assert_that(output["requests"], has_length(1 if slack is _IS_PERSON else 2))


@pytest.mark.parametrize(("policy", "refused"), [(_OFF, True), (_ALLOWLIST, False), (_OPEN, False)])
def test_reply_dispatch_holds_a_flagged_bot_to_the_policy(policy: dict, refused: bool, tmp_path: Path) -> None:
    output = _run([_reply("U0BOT1", "scan finished")], tmp_path, policy)

    assert_that(output["results"][0], has_entries(handled=True) if refused else equal_to(None))


_OTHER_ROOM = "agent:main:slack:channel:c0room:thread:2.0"


def test_a_bots_message_is_dropped_while_its_thread_runs_a_turn_and_answered_after(tmp_path: Path) -> None:
    steps = [
        _dispatch("U0PAT", "deploy it", session=_ROOM),
        _run_starts("r1", "U0PAT"),
        _dispatch("U0BOT1", "scan finished", session=_ROOM),
        _dispatch("U0BOT1", "scan finished", session=_OTHER_ROOM),
        _dispatch("U0PAT", "and staging too", session=_ROOM),
        _run_ends("r1"),
        _dispatch("U0BOT1", "scan finished again", session=_ROOM),
    ]

    output = _run([_room_check("U0BOT1"), *steps], tmp_path, _ALLOWLIST, _IS_PERSON)

    assert_that(output["results"], equal_to([True, None, None, {"handled": True}, None, None, None, None]))


def test_a_bots_second_message_is_dropped_while_its_first_turn_starts(tmp_path: Path) -> None:
    steps = [
        _room_check("U0BOT1"),
        _dispatch("U0BOT1", "first finding", session=_ROOM),
        _dispatch("U0BOT1", "second finding", session=_ROOM),
    ]

    output = _run(steps, tmp_path, _ALLOWLIST)

    assert_that(output["results"], equal_to([True, None, {"handled": True}]))


def test_a_bot_answers_the_question_its_own_turn_asked(tmp_path: Path) -> None:
    steps = [
        _room_check("U0BOT1"),
        _dispatch("U0BOT1", "deploy please", session=_ROOM),
        _run_starts("r1", "U0BOT1"),
        _asks("r1"),
        _dispatch("U0BOT1", "staging", session=_ROOM),
        _asks("r1", answered=True),
        _dispatch("U0BOT1", "and prod", session=_ROOM),
    ]

    output = _run(steps, tmp_path, _ALLOWLIST)

    assert_that(output["results"], equal_to([True, None, None, None, None, None, {"handled": True}]))


@pytest.mark.parametrize(
    "steps",
    [
        [_run_starts("r1", "U0PAT"), _asks("r1")],
        [_run_starts("r1", "U0BOT1"), _dispatch("U0PAT", "use prod", session=_ROOM), _asks("r1")],
        [
            _dispatch("U0BOT1", "deploy please", session=_ROOM),
            _dispatch("U0PAT", "use prod", session=_ROOM),
            _run_starts("r1", "U0BOT1"),
            _asks("r1"),
        ],
    ],
    ids=["a person's turn asked", "a person wrote into the bot's turn", "a person wrote as the bot's turn started"],
)
def test_a_bot_cannot_answer_a_question_that_is_not_its_own(steps: list[dict], tmp_path: Path) -> None:
    all_steps = [_room_check("U0BOT1"), *steps, _dispatch("U0BOT1", "staging", session=_ROOM)]

    output = _run(all_steps, tmp_path, _ALLOWLIST, _IS_PERSON)

    assert_that(output["results"][-1], has_entries(handled=True))


def test_a_turn_that_never_starts_stops_counting_as_busy(tmp_path: Path) -> None:
    steps = [
        _room_check("U0BOT1"),
        _dispatch("U0BOT1", "first finding", session=_ROOM),
        {"advanceMs": 11000},
        _dispatch("U0BOT1", "second finding", session=_ROOM),
    ]

    output = _run(steps, tmp_path, _ALLOWLIST)

    assert_that(output["results"], equal_to([True, None, None, None]))
