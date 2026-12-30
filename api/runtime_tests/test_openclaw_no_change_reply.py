"""The real OpenClaw gateway still gets a reply after a file tool that changed nothing.

OpenClaw ends the turn on such a result without calling the model again, so the person
would get no reply. Agent Barn's notices plugin keeps the turn going, a limited number of times."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from hamcrest import assert_that, contains_exactly, contains_string, equal_to

from api.domains.agents.builders import build_openclaw_gateway_config
from api.runtime_tests.memory_helpers import selected_image

FIXTURES = Path(__file__).parent / "fixtures"
PLUGIN = Path(__file__).parents[1] / "domains/agents/scripts/openclaw/plugins/agentbarn-notices"
TOKEN = "gateway-contract-token"
WRITE = {"tool": "write", "args": {"path": "list.txt", "content": "one, two"}}
EDIT = {"tool": "edit", "args": {"path": "list.txt", "edits": [{"oldText": "one", "newText": "one"}]}}
PATCH = "*** Begin Patch\n*** Update File: list.txt\n@@\n-one, two\n+one, two\n*** End Patch"
TURNS = [
    {"name": "write", "calls": 1, **WRITE},
    {"name": "edit", "calls": 1, **EDIT},
    {"name": "apply_patch", "calls": 1, "tool": "apply_patch", "args": {"input": PATCH}},
    {"name": "limit", "calls": 3, **WRITE},
    {"name": "loop", "calls": 20, **WRITE},
]
SCHEDULED_RUNS = 4


@pytest.fixture(scope="module")
def answers(tmp_path_factory: pytest.TempPathFactory) -> dict[str, dict]:
    image = selected_image("openclaw")
    root = tmp_path_factory.mktemp("no-change-reply")
    root.chmod(0o755)
    inputs, outputs = root / "in", root / "out"
    inputs.mkdir()
    outputs.mkdir()
    outputs.chmod(0o777)
    config = build_openclaw_gateway_config("litellm/openai/gpt-4o", "http://127.0.0.1:8090")
    config["plugins"] = {
        "slots": {"memory": "none"},
        "allow": ["agentbarn-notices"],
        "load": {"paths": [path for path in config["plugins"]["load"]["paths"] if path.endswith("agentbarn-notices")]},
        "entries": {"agentbarn-notices": config["plugins"]["entries"]["agentbarn-notices"]},
    }
    (inputs / "openclaw.json").write_text(json.dumps(config))
    (inputs / "ask.json").write_text(
        json.dumps({"turns": TURNS, "scheduled": {"runs": SCHEDULED_RUNS, "calls": 1, **WRITE}, "token": TOKEN})
    )
    shutil.copytree(PLUGIN, inputs / "agentbarn-notices")
    for name in ("check.mjs", "check.sh"):
        shutil.copy(FIXTURES / f"openclaw_no_change_reply_{name}", inputs / name)
    completed = subprocess.run(
        [
            *("docker", "run", "--rm", "--network", "none", "--entrypoint", "sh"),
            *("-v", f"{inputs}:/in:ro", "-v", f"{outputs}:/out"),
            *("-e", f"OPENCLAW_GATEWAY_TOKEN={TOKEN}", "-e", "LITELLM_API_KEY=sk-contract"),
            *(image, "/in/check.sh"),
        ],
        capture_output=True,
        text=True,
        timeout=150,
        check=False,
    )
    log = outputs / "gateway.log"
    assert completed.returncode == 0, completed.stderr + (log.read_text()[-3000:] if log.exists() else "")
    return json.loads((outputs / "turns.json").read_text())


@pytest.mark.parametrize("tool", ["write", "edit", "apply_patch"])
def test_the_agent_replies_after_a_file_tool_that_changed_nothing(answers: dict[str, dict], tool: str) -> None:
    turn = answers[tool]

    assert_that(turn["reply"], equal_to("It is saved."))
    assert_that(turn["modelCalls"], equal_to(2))
    assert_that(turn["results"], contains_exactly(contains_string("No changes made to list.txt")))


def test_a_turn_can_change_nothing_three_times_and_still_reply(answers: dict[str, dict]) -> None:
    assert_that(answers["limit"]["reply"], equal_to("It is saved."))
    assert_that(answers["limit"]["modelCalls"], equal_to(4))


def test_a_model_that_never_stops_is_ended_after_the_limit(answers: dict[str, dict]) -> None:
    assert_that(answers["loop"]["reply"], equal_to("No response from OpenClaw."))
    assert_that(answers["loop"]["modelCalls"], equal_to(4))


def test_each_run_of_a_scheduled_job_with_a_lasting_session_has_its_own_limit(answers: dict[str, dict]) -> None:
    calls = [answers[f"scheduled-{run}"]["modelCalls"] for run in range(1, SCHEDULED_RUNS + 1)]

    assert_that(calls, equal_to([2] * SCHEDULED_RUNS))
