import json
import os
import shutil
import subprocess
from pathlib import Path

from hamcrest import assert_that, contains_string, equal_to, has_entries

_PLUGIN = Path(__file__).parents[2] / "domains" / "agents" / "scripts" / "openclaw" / "plugins" / "agentbarn-approvals"
_BOT = "bbbbbbbb-bbbb-4ccc-8ddd-eeeeeeeeeeee"
_DRIVE = """
const { default: plugin } = await import(process.argv[1]);
const { modes, jobs, steps } = JSON.parse(process.argv[2]);
const hooks = {};
plugin.register({ pluginConfig: { modes }, logger: { warn() {} }, registerInteractiveHandler() {}, on: (name, handler) => { hooks[name] = handler; } });
const writes = [];
const cron = {
  list: async () => structuredClone(jobs),
  update: async (id, patch) => {
    writes.push([id, patch.enabled]);
    const job = jobs.find((item) => item.id === id);
    if (job.broken) throw new Error("gone");
    Object.assign(job, patch);
    await hooks.cron_changed({ action: "updated", jobId: id, job: structuredClone(job) }, {});
  },
};
await hooks.cron_reconciled({ reason: "startup", enabled: true }, { getCron: () => cron });
const answers = [];
for (const step of steps) {
  if (step.change) {
    const job = Object.assign(jobs.find((item) => item.id === step.change), step.patch);
    await hooks.cron_changed({ action: "updated", jobId: job.id, job: structuredClone(job) }, {});
  } else answers.push((await hooks.before_tool_call(step, { agentId: step.agent })) ?? null);
}
await new Promise((resolve) => setTimeout(resolve, 30));
console.log(JSON.stringify({ writes, answers, enabled: jobs.filter((job) => job.enabled).map((job) => job.id) }));
"""


def _job(job_id: str, schedule: str = "stream", payload: str = "agentTurn", **fields) -> dict:
    return {"id": job_id, "enabled": True, "schedule": {"kind": schedule}, "payload": {"kind": payload}, **fields}


def _start(home: Path, modes: dict, jobs: list[dict], steps: list[dict] | None = None) -> dict:
    node = shutil.which("node")
    assert node is not None, "node is required to exercise the OpenClaw plugin"
    given = json.dumps({"modes": modes, "jobs": jobs, "steps": steps or []})
    result = subprocess.run(
        [node, "--input-type=module", "-e", _DRIVE, (_PLUGIN / "index.js").as_uri(), given],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
        env={**os.environ, "HOME": str(home)},
    )
    return json.loads(result.stdout)


def test_unchecked_jobs_of_agents_with_approvals_are_paused_and_others_keep_running(tmp_path: Path) -> None:
    jobs = [
        _job("watched"),
        _job("on-exit", "on-exit"),
        _job("command", "every", "command"),
        _job("ordinary", "every"),
        _job("script", "cron", "script"),
        _job("bots", agentId=_BOT),
    ]

    result = _start(tmp_path, {"main": "manual", _BOT: "off"}, jobs)

    assert_that(result["enabled"], equal_to(["ordinary", "script", "bots"]))


def test_paused_jobs_resume_when_the_agent_returns_to_off(tmp_path: Path) -> None:
    jobs = [_job("watched"), _job("paused-by-a-person", enabled=False)]
    _start(tmp_path, {"main": "auto"}, jobs)

    result = _start(tmp_path, {"main": "off"}, [{**job, "enabled": False} for job in jobs])
    again = _start(tmp_path, {"main": "off"}, [{**job, "enabled": False} for job in jobs])

    assert_that(result["enabled"], equal_to(["watched"]))
    assert_that(again["enabled"], equal_to([]))


def test_a_restart_with_approvals_on_still_remembers_what_to_resume(tmp_path: Path) -> None:
    _start(tmp_path, {"main": "auto"}, [_job("watched")])
    _start(tmp_path, {"main": "manual"}, [_job("watched", enabled=False)])

    result = _start(tmp_path, {"main": "off"}, [_job("watched", enabled=False)])

    assert_that(result["enabled"], equal_to(["watched"]))


def test_a_job_turned_on_again_is_paused_again(tmp_path: Path) -> None:
    result = _start(
        tmp_path, {"main": "manual"}, [_job("watched")], [{"change": "watched", "patch": {"enabled": True}}]
    )

    assert_that(result["enabled"], equal_to([]))
    assert_that(result["writes"], equal_to([["watched", False], ["watched", False]]))


def test_one_job_that_cannot_be_paused_does_not_keep_the_others_running(tmp_path: Path) -> None:
    result = _start(tmp_path, {"main": "manual"}, [_job("stuck", broken=True), _job("watched")])

    assert_that(result["enabled"], equal_to(["stuck"]))


def test_a_paused_job_cannot_be_started_by_the_agent(tmp_path: Path) -> None:
    steps = [
        {"toolName": "automations", "agent": "main", "params": {"action": action, key: job}}
        for action, key, job in (("run", "jobId", "watched"), ("update", "id", " watched "), ("run", "id", "ordinary"))
    ]

    answers = _start(tmp_path, {"main": "manual"}, [_job("watched"), _job("ordinary", "every")], steps)["answers"]

    refusal = has_entries(block=True, blockReason=contains_string("without a check"))
    assert_that(answers[0], refusal)
    assert_that(answers[1], refusal)
    assert_that(answers[2], equal_to(None))
