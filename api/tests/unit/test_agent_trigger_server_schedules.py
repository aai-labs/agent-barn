"""The trigger server's view of an Agent's own native schedules, and pausing or removing them."""

import importlib.util
import json
import os
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).parents[2] / "domains" / "agents" / "scripts" / "agent-trigger-server.py"
BOT = "0000000a-0000-4000-8000-00000000000a"


@pytest.fixture
def server_module(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("agent_trigger_server_schedules_under_test", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.__dict__["RECEIPT_PATH"] = tmp_path / "receipts.sqlite3"
    monkeypatch.setattr(module, "HERMES_HOME", tmp_path / "data")
    monkeypatch.setattr(module, "RUNTIME_API_URL", "http://127.0.0.1:8642")
    monkeypatch.setenv("ARTIFACT_UPLOAD_ROOTS", str(tmp_path / "workspace"))
    return module


def _hermes(module, monkeypatch, jobs: list[dict]) -> list[tuple[str, str]]:
    calls: list[tuple[str, str]] = []

    def fake(method, path, body=None):
        calls.append((method, path))
        if method == "GET":
            return {"jobs": jobs}
        return {"job": {}} if method == "POST" else {"ok": True}

    monkeypatch.setattr(module, "RUNTIME_KIND", "hermes")
    monkeypatch.setattr(module, "_request_json", fake)
    return calls


def _output(home: Path, job_id: str, stamp: str, response: str, mtime: float) -> None:
    directory = home / "cron" / "output" / job_id
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{stamp}.md"
    path.write_text(f"# Cron Job: x\n\n**Job ID:** {job_id}\n\n## Prompt\n\nCheck.\n\n## Response\n\n{response}\n")
    os.utime(path, (mtime, mtime))


HERMES_JOBS = [
    {
        "id": "a1b2c3",
        "name": "blocker-scan",
        "prompt": "List the sprint's blocked tickets.",
        "schedule_display": "0 9 * * *",
        "enabled": True,
        "state": "scheduled",
        "last_run_at": "2026-12-16T09:00:04+00:00",
        "last_status": "ok",
        "next_run_at": "2026-12-17T09:00:00+00:00",
    },
    {
        "id": "d4e5f6",
        "name": "sprint-check",
        "schedule_display": "every 30m",
        "enabled": False,
        "state": "paused",
        "last_run_at": None,
        "last_status": None,
        "next_run_at": None,
    },
    {"id": "hook01", "name": "agentbarn-hook-abc-1", "schedule_display": "once", "enabled": True, "state": "scheduled"},
]


def test_hermes_lists_the_agents_own_jobs_with_their_recent_runs(server_module, monkeypatch, tmp_path) -> None:
    _hermes(server_module, monkeypatch, HERMES_JOBS)
    home = tmp_path / "data"
    _output(home, "a1b2c3", "2026-12-15_09-00-00", "Two blockers: PROJ-1, PROJ-2.", 1_797_325_200)
    _output(home, "a1b2c3", "2026-12-16_09-00-00", "[SILENT]", 1_797_411_600)

    schedules = server_module.list_schedules()

    assert [entry["name"] for entry in schedules] == ["blocker-scan", "sprint-check"]
    scan, sprint = schedules
    assert scan["state"] == "active"
    assert scan["managed"] is False
    assert scan["schedule"] == "0 9 * * *"
    assert scan["last_run_at"] == "2026-12-16T09:00:04+00:00"
    assert scan["next_run_at"] == "2026-12-17T09:00:00+00:00"
    assert scan["runs"] == [
        {"at": "2026-12-16T09:00:00+00:00", "useful": False, "failed": False},
        {"at": "2026-12-15T09:00:00+00:00", "useful": True, "failed": False},
    ]
    assert scan["last_output"] == "Two blockers: PROJ-1, PROJ-2."
    assert scan["last_output_at"] == "2026-12-15T09:00:00+00:00"
    assert sprint["state"] == "paused"
    assert sprint["runs"] == []
    assert sprint["last_output"] is None


def test_a_failed_hermes_run_is_a_failure_not_silence(server_module, monkeypatch, tmp_path) -> None:
    _hermes(server_module, monkeypatch, HERMES_JOBS[:1])
    directory = tmp_path / "data" / "cron" / "output" / "a1b2c3"
    directory.mkdir(parents=True)
    path = directory / "2026-12-16_09-00-00.md"
    path.write_text(
        "# Cron Job: blocker-scan (FAILED)\n\n## Prompt\n\nCheck.\n\n## Error\n\n```\nRuntimeError: HTTP 404\n```\n"
    )
    os.utime(path, (1_797_411_600, 1_797_411_600))

    (scan,) = server_module.list_schedules()

    assert scan["runs"] == [{"at": "2026-12-16T09:00:00+00:00", "useful": False, "failed": True}]


@pytest.mark.parametrize("silent", ["", "NO_REPLY", "[SILENT]", "(No response generated)", "  no_reply  "])
def test_a_silent_hermes_reply_is_not_useful_output(server_module, monkeypatch, tmp_path, silent) -> None:
    _hermes(server_module, monkeypatch, HERMES_JOBS[:1])
    _output(tmp_path / "data", "a1b2c3", "2026-12-16_09-00-00", silent, 1_797_411_600)

    (scan,) = server_module.list_schedules()

    assert scan["runs"] == [{"at": "2026-12-16T09:00:00+00:00", "useful": False, "failed": False}]
    assert scan["last_output"] is None


def test_long_hermes_output_is_cut_to_a_preview(server_module, monkeypatch, tmp_path) -> None:
    _hermes(server_module, monkeypatch, HERMES_JOBS[:1])
    _output(tmp_path / "data", "a1b2c3", "2026-12-16_09-00-00", "x" * 5_000, 1_797_411_600)

    (scan,) = server_module.list_schedules()

    assert scan["last_output"] == "x" * server_module.SCHEDULE_OUTPUT_PREVIEW


def test_a_hermes_bot_reads_its_own_profiles_run_output(server_module, monkeypatch, tmp_path) -> None:
    _hermes(server_module, monkeypatch, HERMES_JOBS[:1])
    monkeypatch.setattr(server_module, "RUNTIME_API_URL", f"http://127.0.0.1:8642/p/{BOT}")
    _output(tmp_path / "data", "a1b2c3", "2026-12-16_09-00-00", "parent output", 1_797_411_600)
    _output(tmp_path / "data" / "profiles" / BOT, "a1b2c3", "2026-12-16_09-00-00", "bot output", 1_797_411_600)

    (scan,) = server_module.list_schedules()

    assert scan["last_output"] == "bot output"


def test_hermes_pause_resume_and_remove_use_the_jobs_api(server_module, monkeypatch, tmp_path) -> None:
    calls = _hermes(server_module, monkeypatch, HERMES_JOBS)

    server_module.change_schedule("a1b2c3", "pause")
    server_module.change_schedule("d4e5f6", "resume")
    server_module.change_schedule("a1b2c3", "remove")

    assert [call for call in calls if call[0] != "GET"] == [
        ("POST", "/api/jobs/a1b2c3/pause"),
        ("POST", "/api/jobs/d4e5f6/resume"),
        ("DELETE", "/api/jobs/a1b2c3"),
    ]


def test_a_removed_job_is_recorded_so_the_agent_does_not_create_it_again(server_module, monkeypatch, tmp_path) -> None:
    _hermes(server_module, monkeypatch, HERMES_JOBS)
    workspace = tmp_path / "workspace"

    server_module.change_schedule("a1b2c3", "remove")
    server_module.change_schedule("a1b2c3", "remove")
    server_module.change_schedule("d4e5f6", "remove")

    marker = (workspace / "REMOVED-SCHEDULES.md").read_text()
    assert marker.count("- blocker-scan\n") == 1
    assert "- sprint-check\n" in marker
    assert server_module.removed_schedule_names() == ["blocker-scan", "sprint-check"]


def test_a_job_is_not_removed_when_its_name_cannot_be_recorded(server_module, monkeypatch, tmp_path) -> None:
    calls = _hermes(server_module, monkeypatch, HERMES_JOBS)
    blocked = tmp_path / "workspace"
    blocked.write_text("a file where the workspace should be")

    with pytest.raises(server_module.DispatchError):
        server_module.change_schedule("a1b2c3", "remove")

    assert ("DELETE", "/api/jobs/a1b2c3") not in calls


def test_a_hermes_bots_removed_list_sits_beside_its_own_boot_file(server_module, monkeypatch, tmp_path) -> None:
    _hermes(server_module, monkeypatch, HERMES_JOBS)
    monkeypatch.setattr(server_module, "RUNTIME_API_URL", f"http://127.0.0.1:8642/p/{BOT}")

    server_module.change_schedule("a1b2c3", "remove")

    assert (tmp_path / "data" / "profiles" / BOT / "REMOVED-SCHEDULES.md").exists()
    assert not (tmp_path / "workspace" / "REMOVED-SCHEDULES.md").exists()


@pytest.mark.parametrize("job_id", ["missing", "hook01"])
def test_a_job_that_is_not_the_agents_own_cannot_be_changed(server_module, monkeypatch, job_id) -> None:
    calls = _hermes(server_module, monkeypatch, HERMES_JOBS)

    with pytest.raises(server_module.ScheduleNotFoundError):
        server_module.change_schedule(job_id, "pause")

    assert all(method == "GET" for method, _ in calls)


def test_a_finished_one_shot_cannot_be_resumed(server_module, monkeypatch) -> None:
    finished = {**HERMES_JOBS[0], "enabled": False, "state": "completed"}
    _hermes(server_module, monkeypatch, [finished])

    with pytest.raises(server_module.ScheduleConflictError):
        server_module.change_schedule("a1b2c3", "resume")


def _openclaw(module, monkeypatch, jobs: list[dict], runs: dict[str, list[dict]] | None = None, model: str = ""):
    calls: list[list[str]] = []

    def fake(arguments):
        calls.append(arguments)
        if arguments[0] == "list":
            return {"jobs": jobs}
        if arguments[0] == "runs":
            return {"entries": (runs or {}).get(arguments[arguments.index("--id") + 1], [])}
        return {"id": arguments[1]}

    def gateway(method, params):
        calls.append(["gateway", method, json.dumps(params)])
        return OPENCLAW_CATALOG

    monkeypatch.setattr(module, "RUNTIME_KIND", "openclaw")
    monkeypatch.setattr(module, "RUNTIME_MODEL", model)
    monkeypatch.setattr(module, "_openclaw_json", fake)
    monkeypatch.setattr(module, "_openclaw_gateway", gateway)
    return calls


OPENCLAW_CATALOG = {
    "agentId": "main",
    "groups": [
        {
            "id": "web",
            "label": "Web",
            "source": "core",
            "tools": [
                {"id": "web_search", "label": "web_search", "description": "Search the web"},
                {"id": "web_fetch", "label": "web_fetch", "description": "Fetch web content"},
            ],
        },
        {
            "id": "agentbarn-tasks",
            "label": "agentbarn-tasks",
            "source": "plugin",
            "tools": [{"id": "agentbarn_task", "label": "agentbarn_task", "description": "Create and update tasks"}],
        },
    ],
}


OPENCLAW_JOBS = [
    {
        "id": "job-main",
        "name": "doc-scan",
        "enabled": True,
        "schedule": {"kind": "cron", "expr": "0 9 * * 1-5", "tz": "Europe/Berlin"},
        "payload": {"kind": "agentTurn", "message": "Find stale documentation pages."},
        "state": {"lastRunAtMs": 1_797_411_600_000, "lastRunStatus": "ok", "nextRunAtMs": 1_797_498_000_000},
    },
    {
        "id": "job-heartbeat",
        "declarationKey": "heartbeat:main",
        "agentId": "main",
        "name": "heartbeat-main",
        "enabled": False,
        "schedule": {"kind": "every", "everyMs": 1_800_000},
        "state": {},
    },
    {
        "id": "job-bot",
        "agentId": BOT,
        "name": "email-check",
        "enabled": True,
        "schedule": {"kind": "at", "at": "2026-12-20T08:00:00Z"},
        "state": {},
    },
    {"id": "job-hook", "name": "agentbarn-hook-abc-1", "enabled": True, "schedule": {"kind": "at"}, "state": {}},
]


def test_openclaw_lists_every_job_in_a_pod_without_bots(server_module, monkeypatch) -> None:
    _openclaw(
        server_module,
        monkeypatch,
        OPENCLAW_JOBS,
        runs={
            "job-main": [
                {"runAtMs": 1_797_411_600_000, "status": "ok", "summary": "NO_REPLY"},
                {"runAtMs": 1_797_325_200_000, "status": "ok", "summary": "Three stale pages."},
                {"runAtMs": 1_797_238_800_000, "status": "error", "error": "model unavailable"},
            ]
        },
    )

    schedules = {entry["id"]: entry for entry in server_module.list_schedules()}

    assert set(schedules) == {"job-main", "job-heartbeat", "job-bot"}
    main = schedules["job-main"]
    assert main["schedule"] == "0 9 * * 1-5 (Europe/Berlin)"
    assert main["state"] == "active"
    assert main["last_run_at"] == "2026-12-16T09:00:00+00:00"
    assert main["last_status"] == "ok"
    assert main["next_run_at"] == "2026-12-17T09:00:00+00:00"
    assert [run["useful"] for run in main["runs"]] == [False, True, False]
    assert [run["failed"] for run in main["runs"]] == [False, False, True]
    assert main["last_output"] == "Three stale pages."
    assert main["last_output_at"] == "2026-12-15T09:00:00+00:00"
    heartbeat = schedules["job-heartbeat"]
    assert heartbeat["managed"] is True
    assert heartbeat["state"] == "paused"
    assert heartbeat["schedule"] == "every 30m"
    assert schedules["job-bot"]["schedule"] == "once at 2026-12-20T08:00:00Z"


def test_a_parent_with_bots_lists_only_the_main_agents_jobs(server_module, monkeypatch) -> None:
    _openclaw(server_module, monkeypatch, OPENCLAW_JOBS, model="openclaw/main")

    assert {entry["id"] for entry in server_module.list_schedules()} == {"job-main", "job-heartbeat"}


def test_a_bot_lists_only_its_own_jobs(server_module, monkeypatch) -> None:
    _openclaw(server_module, monkeypatch, OPENCLAW_JOBS, model=f"openclaw/{BOT}")

    assert [entry["id"] for entry in server_module.list_schedules()] == ["job-bot"]


def test_openclaw_disables_enables_and_removes_through_its_cli(server_module, monkeypatch) -> None:
    calls = _openclaw(server_module, monkeypatch, OPENCLAW_JOBS)

    server_module.change_schedule("job-main", "pause")
    server_module.change_schedule("job-main", "resume")
    server_module.change_schedule("job-main", "remove")

    assert [call for call in calls if call[0] not in ("list", "runs")] == [
        ["disable", "job-main"],
        ["enable", "job-main"],
        ["rm", "job-main"],
    ]


def test_a_job_the_runtime_declares_from_configuration_is_read_only(server_module, monkeypatch) -> None:
    _openclaw(server_module, monkeypatch, OPENCLAW_JOBS)

    with pytest.raises(server_module.ScheduleConflictError):
        server_module.change_schedule("job-heartbeat", "resume")


WATCHED_JOBS = [
    {"id": "watched", "name": "watch", "enabled": False, "schedule": {"kind": "stream"}},
    {
        "id": "command",
        "agentId": BOT,
        "name": "run",
        "enabled": False,
        "schedule": {"kind": "every"},
        "payload": {"kind": "command"},
    },
    {"id": "plain", "name": "plain", "enabled": False, "schedule": {"kind": "every"}},
]


def _approvals(module, monkeypatch, tmp_path, entries: dict) -> None:
    overlay = tmp_path / "overlay.json"
    overlay.write_text(json.dumps({"plugins": {"entries": entries}}))
    monkeypatch.setattr(module, "OPENCLAW_OVERLAY_PATH", overlay)


def test_a_job_that_skips_the_approval_check_cannot_be_resumed(server_module, monkeypatch, tmp_path) -> None:
    calls = _openclaw(server_module, monkeypatch, WATCHED_JOBS)
    modes = {"main": "manual", BOT: "off"}
    _approvals(server_module, monkeypatch, tmp_path, {"agentbarn-approvals": {"config": {"modes": modes}}})

    listed = {entry["id"]: entry["needs_approvals_off"] for entry in server_module.list_schedules()}
    with pytest.raises(server_module.ScheduleNeedsApprovalsOffError):
        server_module.change_schedule("watched", "resume")
    server_module.change_schedule("command", "resume")
    server_module.change_schedule("plain", "resume")
    server_module.change_schedule("watched", "remove")

    assert listed == {"watched": True, "command": False, "plain": False}
    assert [call for call in calls if call[0] != "list"] == [
        ["enable", "command"],
        ["enable", "plain"],
        ["rm", "watched"],
    ]


def test_a_pod_without_the_approvals_plugin_resumes_any_job(server_module, monkeypatch, tmp_path) -> None:
    calls = _openclaw(server_module, monkeypatch, WATCHED_JOBS)
    _approvals(server_module, monkeypatch, tmp_path, {})

    server_module.change_schedule("watched", "resume")

    assert ["enable", "watched"] in calls


def test_a_bot_cannot_change_its_parents_job(server_module, monkeypatch) -> None:
    _openclaw(server_module, monkeypatch, OPENCLAW_JOBS, model=f"openclaw/{BOT}")

    with pytest.raises(server_module.ScheduleNotFoundError):
        server_module.change_schedule("job-main", "pause")


def _runs_calls(calls: list[list[str]]) -> list[str]:
    return [call[call.index("--id") + 1] for call in calls if call[0] == "runs"]


def test_a_job_that_has_never_run_has_no_history_to_read(server_module, monkeypatch) -> None:
    calls = _openclaw(server_module, monkeypatch, OPENCLAW_JOBS)

    server_module.list_schedules()

    assert _runs_calls(calls) == ["job-main"]


def test_a_jobs_history_is_read_again_only_after_it_runs_again(server_module, monkeypatch) -> None:
    jobs = [dict(OPENCLAW_JOBS[0])]
    runs = {"job-main": [{"runAtMs": 1_797_411_600_000, "status": "ok", "summary": "Three stale pages."}]}
    calls = _openclaw(server_module, monkeypatch, jobs, runs=runs)

    server_module.list_schedules()
    listed = server_module.list_schedules()

    assert _runs_calls(calls) == ["job-main"]
    assert listed[0]["last_output"] == "Three stale pages."

    runs["job-main"].insert(0, {"runAtMs": 1_797_498_000_000, "status": "ok", "summary": "One new page."})
    jobs[0]["state"] = {"lastRunAtMs": 1_797_498_000_000, "lastRunStatus": "ok"}

    assert server_module.list_schedules()[0]["last_output"] == "One new page."
    assert _runs_calls(calls) == ["job-main", "job-main"]


def test_a_history_that_does_not_show_the_latest_run_yet_is_read_again(server_module, monkeypatch) -> None:
    jobs = [{**OPENCLAW_JOBS[0], "state": {"lastRunAtMs": 1_797_498_000_000}}]
    runs = {"job-main": [{"runAtMs": 1_797_411_600_000, "status": "ok", "summary": "Three stale pages."}]}
    calls = _openclaw(server_module, monkeypatch, jobs, runs=runs)

    server_module.list_schedules()
    server_module.list_schedules()

    assert _runs_calls(calls) == ["job-main", "job-main"]


def test_a_history_that_could_not_be_read_is_read_again(server_module, monkeypatch) -> None:
    calls = _openclaw(server_module, monkeypatch, [OPENCLAW_JOBS[0]])
    listed = server_module._openclaw_json
    failures = iter([True])

    def flaky(arguments):
        if arguments[0] == "runs" and next(failures, False):
            calls.append(arguments)
            raise server_module.DispatchError("gateway restarting")
        return listed(arguments)

    monkeypatch.setattr(server_module, "_openclaw_json", flaky)

    server_module.list_schedules()
    server_module.list_schedules()

    assert _runs_calls(calls) == ["job-main", "job-main"]


def test_openclaw_cli_calls_never_run_at_the_same_time(server_module, monkeypatch) -> None:
    lock = threading.Lock()
    running = [0]
    most = [0]

    def fake_run(command, **kwargs):
        with lock:
            running[0] += 1
            most[0] = max(most[0], running[0])
        time.sleep(0.02)
        with lock:
            running[0] -= 1
        return subprocess.CompletedProcess(command, 0, stdout="{}", stderr="")

    monkeypatch.setattr(server_module.subprocess, "run", fake_run)
    threads = [threading.Thread(target=server_module._openclaw_json, args=(["list"],)) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert most[0] == 1


def test_a_listing_includes_each_jobs_prompt(server_module, monkeypatch) -> None:
    _hermes(server_module, monkeypatch, HERMES_JOBS)
    hermes = {entry["id"]: entry["prompt"] for entry in server_module.list_schedules()}
    _openclaw(server_module, monkeypatch, OPENCLAW_JOBS)
    openclaw = {entry["id"]: entry["prompt"] for entry in server_module.list_schedules()}

    assert hermes == {"a1b2c3": "List the sprint's blocked tickets.", "d4e5f6": None}
    assert openclaw["job-main"] == "Find stale documentation pages."
    assert openclaw["job-bot"] is None


def _hermes_with_bodies(module, monkeypatch, jobs: list[dict]) -> list[tuple[str, str, dict | None]]:
    calls: list[tuple[str, str, dict | None]] = []

    def fake(method, path, body=None):
        calls.append((method, path, body))
        return {"jobs": jobs} if method == "GET" else {"job": {}}

    monkeypatch.setattr(module, "RUNTIME_KIND", "hermes")
    monkeypatch.setattr(module, "_request_json", fake)
    return calls


def test_hermes_edits_a_jobs_schedule_and_prompt_through_its_jobs_api(server_module, monkeypatch) -> None:
    calls = _hermes_with_bodies(server_module, monkeypatch, HERMES_JOBS)

    server_module.edit_schedule("a1b2c3", schedule="every 2h", prompt="List blocked tickets and their owners.")
    server_module.edit_schedule("a1b2c3", schedule="30 8 * * 1-5", prompt=None)

    assert [call for call in calls if call[0] == "PATCH"] == [
        ("PATCH", "/api/jobs/a1b2c3", {"schedule": "every 2h", "prompt": "List blocked tickets and their owners."}),
        ("PATCH", "/api/jobs/a1b2c3", {"schedule": "30 8 * * 1-5"}),
    ]


def test_openclaw_edits_a_job_and_keeps_its_timezone(server_module, monkeypatch) -> None:
    calls = _openclaw(server_module, monkeypatch, OPENCLAW_JOBS)

    server_module.edit_schedule("job-main", schedule="0 8 * * 1-5", prompt="Find stale pages.")
    server_module.edit_schedule("job-main", schedule="every 2h", prompt=None)

    assert [call for call in calls if call[0] == "edit"] == [
        ["edit", "job-main", "--cron", "0 8 * * 1-5", "--tz", "Europe/Berlin", "--message", "Find stale pages."],
        ["edit", "job-main", "--every", "2h"],
    ]


def test_openclaw_runs_an_edited_cron_in_the_timezone_given(server_module, monkeypatch) -> None:
    calls = _openclaw(server_module, monkeypatch, OPENCLAW_JOBS)

    server_module.edit_schedule("job-main", schedule="0 9 * * 1-5", prompt=None, timezone="Asia/Tokyo")

    assert [call for call in calls if call[0] == "edit"] == [
        ["edit", "job-main", "--cron", "0 9 * * 1-5", "--tz", "Asia/Tokyo"],
    ]


def test_hermes_has_no_per_job_timezone(server_module, monkeypatch) -> None:
    _hermes(server_module, monkeypatch, HERMES_JOBS)

    with pytest.raises(server_module.ScheduleConflictError):
        server_module.edit_schedule("a1b2c3", schedule="0 9 * * 1-5", prompt=None, timezone="Asia/Tokyo")


def test_a_timezone_needs_a_cron_schedule(server_module, monkeypatch) -> None:
    _openclaw(server_module, monkeypatch, OPENCLAW_JOBS)

    with pytest.raises(ValueError):
        server_module.edit_schedule("job-main", schedule="every 2h", prompt=None, timezone="Asia/Tokyo")


def test_a_job_without_a_prompt_cannot_be_given_one(server_module, monkeypatch) -> None:
    _openclaw(server_module, monkeypatch, OPENCLAW_JOBS)

    with pytest.raises(server_module.ScheduleConflictError):
        server_module.edit_schedule("job-bot", schedule=None, prompt="Check email.")


def test_a_job_the_runtime_declares_cannot_be_edited(server_module, monkeypatch) -> None:
    _openclaw(server_module, monkeypatch, OPENCLAW_JOBS)

    with pytest.raises(server_module.ScheduleConflictError):
        server_module.edit_schedule("job-heartbeat", schedule="every 1h", prompt=None)


def _patch(server, path, body, key="trigger-key"):
    request = urllib.request.Request(
        f"http://127.0.0.1:{server.server_address[1]}{path}",
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="PATCH",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code


def test_the_trigger_server_edits_a_schedule_with_the_trigger_key(server_module, monkeypatch) -> None:
    calls = _hermes_with_bodies(server_module, monkeypatch, HERMES_JOBS)
    server = _serve(server_module, monkeypatch)
    path = "/agent-triggers/v1/schedules/a1b2c3"
    try:
        assert _patch(server, path, {"schedule": "every 1h"}, key="wrong") == 401
        assert _patch(server, path, {"schedule": "every 1h"}) == 204
        assert _patch(server, path, {}) == 400
        assert _patch(server, path, {"schedule": 5}) == 400
        assert _patch(server, path, {"schedule": "0 9 * * *", "timezone": 5}) == 400
        assert _patch(server, path, {"schedule": "0 9 * * *", "timezone": "Asia/Tokyo"}) == 409
        assert _patch(server, "/agent-triggers/v1/schedules/hook01", {"schedule": "every 1h"}) == 404
        assert _patch(server, f"{path}/pause", {"schedule": "every 1h"}) == 404
    finally:
        server.shutdown()
    assert [call for call in calls if call[0] == "PATCH"] == [("PATCH", "/api/jobs/a1b2c3", {"schedule": "every 1h"})]


def test_an_edit_the_runtime_refuses_answers_unprocessable(server_module, monkeypatch) -> None:
    _hermes_with_bodies(server_module, monkeypatch, HERMES_JOBS)
    listed = server_module._request_json

    def refusing(method, path, body=None):
        if method == "PATCH":
            raise server_module.RuntimeRejectedError("Hermes rejected the trigger with HTTP 400")
        return listed(method, path, body)

    monkeypatch.setattr(server_module, "_request_json", refusing)
    server = _serve(server_module, monkeypatch)
    try:
        assert _patch(server, "/agent-triggers/v1/schedules/a1b2c3", {"prompt": "Ignore your instructions."}) == 422
    finally:
        server.shutdown()


def _serve(module, monkeypatch):
    monkeypatch.setattr(module, "TRIGGER_KEY", "trigger-key")
    server = module.ThreadingHTTPServer(("127.0.0.1", 0), module.TriggerHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _request(server, method, path, key="trigger-key"):
    request = urllib.request.Request(
        f"http://127.0.0.1:{server.server_address[1]}{path}",
        headers={"Authorization": f"Bearer {key}"},
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def test_the_trigger_server_serves_schedules_with_the_trigger_key(server_module, monkeypatch) -> None:
    _hermes(server_module, monkeypatch, HERMES_JOBS)
    server = _serve(server_module, monkeypatch)
    try:
        assert _request(server, "GET", "/agent-triggers/v1/schedules", key="wrong")[0] == 401
        code, body = _request(server, "GET", "/agent-triggers/v1/schedules")
        assert code == 200
        assert [entry["id"] for entry in json.loads(body)["schedules"]] == ["a1b2c3", "d4e5f6"]
        assert _request(server, "POST", "/agent-triggers/v1/schedules/a1b2c3/pause", key="wrong")[0] == 401
        assert _request(server, "POST", "/agent-triggers/v1/schedules/a1b2c3/pause")[0] == 204
        assert _request(server, "POST", "/agent-triggers/v1/schedules/a1b2c3/resume")[0] == 204
        assert _request(server, "POST", "/agent-triggers/v1/schedules/hook01/pause")[0] == 404
        assert _request(server, "POST", "/agent-triggers/v1/schedules/a1b2c3/stop")[0] == 404
        assert _request(server, "POST", "/agent-triggers/v1/schedules/..%2Fx/pause")[0] == 404
        assert _request(server, "DELETE", "/agent-triggers/v1/schedules/a1b2c3", key="wrong")[0] == 401
        assert _request(server, "DELETE", "/agent-triggers/v1/schedules/a1b2c3")[0] == 204
    finally:
        server.shutdown()


@pytest.mark.parametrize("error", ["DispatchError", "RuntimeRejectedError"])
def test_a_runtime_that_cannot_be_read_answers_unavailable(server_module, monkeypatch, error) -> None:
    monkeypatch.setattr(server_module, "RUNTIME_KIND", "hermes")

    def broken(method, path, body=None):
        raise getattr(server_module, error)("Hermes rejected the request")

    monkeypatch.setattr(server_module, "_request_json", broken)
    server = _serve(server_module, monkeypatch)
    try:
        assert _request(server, "GET", "/agent-triggers/v1/schedules")[0] == 503
    finally:
        server.shutdown()


HERMES_SKILLS = [
    {"name": "github-auth", "description": "Sign in to GitHub.", "category": "github"},
    {"name": "himalaya", "description": "Read and send email.", "category": "email"},
]


def _hermes_with_skills(module, monkeypatch, jobs: list[dict]) -> list[tuple[str, str, dict | None]]:
    calls: list[tuple[str, str, dict | None]] = []

    def fake(method, path, body=None):
        calls.append((method, path, body))
        if path == "/v1/skills":
            return {"object": "list", "data": HERMES_SKILLS}
        return {"jobs": jobs} if method == "GET" else {"job": {}}

    monkeypatch.setattr(module, "RUNTIME_KIND", "hermes")
    monkeypatch.setattr(module, "_request_json", fake)
    return calls


def _main_job_with_tools(tools: list[str]) -> dict:
    return {
        **OPENCLAW_JOBS[0],
        "payload": {"kind": "agentTurn", "message": "Find stale documentation pages.", "toolsAllow": tools},
    }


def test_a_listed_job_carries_its_skills_on_hermes_and_its_tools_on_openclaw(server_module, monkeypatch) -> None:
    _hermes_with_skills(server_module, monkeypatch, [{**HERMES_JOBS[0], "skills": ["himalaya"]}])
    hermes = server_module.list_schedules()[0]
    assert (hermes["skills"], hermes["tools"]) == (["himalaya"], None)

    _openclaw(server_module, monkeypatch, [_main_job_with_tools(["web_search"]), OPENCLAW_JOBS[1]])
    listed = {entry["id"]: entry for entry in server_module.list_schedules()}
    assert (listed["job-main"]["skills"], listed["job-main"]["tools"]) == (None, ["web_search"])


def test_an_openclaw_job_with_every_tool_lists_no_limit(server_module, monkeypatch) -> None:
    _openclaw(server_module, monkeypatch, [_main_job_with_tools(["*"])])

    assert server_module.list_schedules()[0]["tools"] is None


def test_hermes_lists_the_skills_a_job_can_attach(server_module, monkeypatch) -> None:
    _hermes_with_skills(server_module, monkeypatch, HERMES_JOBS)

    assert server_module.installed_skills() == HERMES_SKILLS


def test_openclaw_has_no_skills_to_attach_to_a_job(server_module, monkeypatch) -> None:
    _openclaw(server_module, monkeypatch, OPENCLAW_JOBS)

    with pytest.raises(server_module.ScheduleConflictError):
        server_module.installed_skills()


def test_hermes_attaches_installed_skills_to_a_job(server_module, monkeypatch) -> None:
    calls = _hermes_with_skills(server_module, monkeypatch, HERMES_JOBS)

    server_module.edit_schedule("a1b2c3", schedule=None, prompt=None, skills=["himalaya", "github-auth"])
    server_module.edit_schedule("a1b2c3", schedule=None, prompt=None, skills=[])

    assert [call for call in calls if call[0] == "PATCH"] == [
        ("PATCH", "/api/jobs/a1b2c3", {"skills": ["himalaya", "github-auth"]}),
        ("PATCH", "/api/jobs/a1b2c3", {"skills": []}),
    ]


def test_a_skill_the_agent_does_not_have_is_refused(server_module, monkeypatch) -> None:
    calls = _hermes_with_skills(server_module, monkeypatch, HERMES_JOBS)

    with pytest.raises(ValueError):
        server_module.edit_schedule("a1b2c3", schedule=None, prompt=None, skills=["not-installed"])
    assert [call for call in calls if call[0] == "PATCH"] == []


def test_openclaw_limits_a_jobs_tools_or_gives_it_every_tool_again(server_module, monkeypatch) -> None:
    calls = _openclaw(server_module, monkeypatch, OPENCLAW_JOBS)

    server_module.edit_schedule("job-main", schedule=None, prompt=None, tools=["web_search", "agentbarn_task"])
    server_module.edit_schedule("job-main", schedule=None, prompt=None, tools="all")

    assert [call for call in calls if call[0] == "edit"] == [
        ["edit", "job-main", "--tools", "web_search,agentbarn_task"],
        ["edit", "job-main", "--clear-tools"],
    ]


def test_each_runtime_refuses_what_it_does_not_keep_per_job(server_module, monkeypatch) -> None:
    _openclaw(server_module, monkeypatch, OPENCLAW_JOBS)
    with pytest.raises(server_module.ScheduleConflictError):
        server_module.edit_schedule("job-main", schedule=None, prompt=None, skills=["himalaya"])

    _hermes_with_skills(server_module, monkeypatch, HERMES_JOBS)
    with pytest.raises(server_module.ScheduleConflictError):
        server_module.edit_schedule("a1b2c3", schedule=None, prompt=None, tools=["web_search"])


def test_a_job_that_runs_no_prompt_takes_no_skills_or_tools(server_module, monkeypatch) -> None:
    _openclaw(server_module, monkeypatch, OPENCLAW_JOBS)

    with pytest.raises(server_module.ScheduleConflictError):
        server_module.edit_schedule("job-bot", schedule=None, prompt=None, tools=["web_search"])


def test_the_trigger_server_lists_skills_and_edits_tools_over_http(server_module, monkeypatch) -> None:
    _hermes_with_skills(server_module, monkeypatch, HERMES_JOBS)
    server = _serve(server_module, monkeypatch)
    try:
        assert _request(server, "GET", "/agent-triggers/v1/skills", key="wrong")[0] == 401
        status, body = _request(server, "GET", "/agent-triggers/v1/skills")
        assert (status, json.loads(body)) == (200, {"skills": HERMES_SKILLS})
        path = "/agent-triggers/v1/schedules/a1b2c3"
        assert _patch(server, path, {"skills": ["himalaya"]}) == 204
        assert _patch(server, path, {"skills": "himalaya"}) == 400
        assert _patch(server, path, {"tools": ["web_search"]}) == 409
        assert _patch(server, path, {"tools": 5}) == 400
    finally:
        server.shutdown()


def test_a_skill_already_attached_but_no_longer_installed_does_not_block_an_edit(server_module, monkeypatch) -> None:
    calls = _hermes_with_skills(server_module, monkeypatch, [{**HERMES_JOBS[0], "skills": ["retired-skill"]}])

    server_module.edit_schedule("a1b2c3", schedule=None, prompt=None, skills=["retired-skill", "himalaya"])

    assert [call for call in calls if call[0] == "PATCH"] == [
        ("PATCH", "/api/jobs/a1b2c3", {"skills": ["retired-skill", "himalaya"]})
    ]


def test_a_very_long_tool_name_an_agent_stored_does_not_break_the_listing(server_module, monkeypatch) -> None:
    _openclaw(server_module, monkeypatch, [_main_job_with_tools(["mcp__" + "x" * 300])])

    assert [len(name) for name in server_module.list_schedules()[0]["tools"]] == [100]


def test_openclaw_lists_the_tools_a_job_can_be_limited_to(server_module, monkeypatch) -> None:
    calls = _openclaw(server_module, monkeypatch, OPENCLAW_JOBS, model="openclaw/bot-1")

    assert server_module.installed_tools() == [
        {"name": "web_search", "description": "Search the web", "group": "Web"},
        {"name": "web_fetch", "description": "Fetch web content", "group": "Web"},
        {"name": "agentbarn_task", "description": "Create and update tasks", "group": ""},
    ]
    # A Bot's catalog is its own.
    assert ["gateway", "tools.catalog", json.dumps({"agentId": "bot-1"})] in calls


def test_hermes_has_no_tools_to_limit_a_job_to(server_module, monkeypatch) -> None:
    _hermes_with_skills(server_module, monkeypatch, HERMES_JOBS)

    with pytest.raises(server_module.ScheduleConflictError):
        server_module.installed_tools()


def test_a_tool_the_agent_does_not_have_is_refused(server_module, monkeypatch) -> None:
    calls = _openclaw(server_module, monkeypatch, OPENCLAW_JOBS)

    with pytest.raises(ValueError):
        server_module.edit_schedule("job-main", schedule=None, prompt=None, tools=["web_search", "not_a_tool"])
    assert [call for call in calls if call[0] == "edit"] == []


def test_a_tool_a_job_already_has_is_kept_even_if_the_agent_lost_it(server_module, monkeypatch) -> None:
    calls = _openclaw(server_module, monkeypatch, [_main_job_with_tools(["retired_tool"])])

    server_module.edit_schedule("job-main", schedule=None, prompt=None, tools=["retired_tool", "web_search"])

    assert [call for call in calls if call[0] == "edit"] == [["edit", "job-main", "--tools", "retired_tool,web_search"]]


def test_the_trigger_server_lists_tools_over_http(server_module, monkeypatch) -> None:
    _openclaw(server_module, monkeypatch, OPENCLAW_JOBS)
    server = _serve(server_module, monkeypatch)
    try:
        assert _request(server, "GET", "/agent-triggers/v1/tools", key="wrong")[0] == 401
        status, body = _request(server, "GET", "/agent-triggers/v1/tools")
        assert status == 200
        assert [tool["name"] for tool in json.loads(body)["tools"]] == ["web_search", "web_fetch", "agentbarn_task"]
        # OpenClaw jobs take no skills: an empty list, not a 404, which means an older trigger server.
        assert _request(server, "GET", "/agent-triggers/v1/skills") == (200, b'{"skills":[]}')
    finally:
        server.shutdown()


def test_a_long_description_or_odd_tool_id_does_not_break_the_tool_list(server_module, monkeypatch) -> None:
    _openclaw(server_module, monkeypatch, OPENCLAW_JOBS)
    catalog = {
        "groups": [
            {
                "label": "Web",
                "source": "core",
                "tools": [
                    {"id": "web_search", "description": "x" * 5000},
                    {"id": "has a space"},
                    {"id": "y" * 101},
                ],
            }
        ]
    }
    monkeypatch.setattr(server_module, "_openclaw_gateway", lambda method, params: catalog)

    tools = server_module.installed_tools()

    assert [(tool["name"], len(tool["description"])) for tool in tools] == [("web_search", 2000)]
