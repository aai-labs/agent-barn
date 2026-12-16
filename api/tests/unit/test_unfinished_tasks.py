"""The startup script that reports Tasks whose run died with the Agent's last container."""

import importlib.util
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from hamcrest import assert_that, contains_inanyorder, equal_to, has_entries, is_

_SCRIPT = Path(__file__).parents[2] / "domains/agents/scripts/unfinished-tasks.py"
_TASK = "0199f1d2-0000-7000-8000-0000000000aa"
_OTHER_TASK = "0199f1d2-0000-7000-8000-0000000000bb"
_AGENT = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
_BOT = "0000000b-0000-4000-8000-00000000000b"


class _Api:
    def __init__(self, *answers: int):
        self.answers = list(answers)
        self.calls: list[tuple[str, str, dict]] = []
        api = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                api.calls.append((self.path, self.headers["Authorization"], body))
                self.send_response(api.answers.pop(0) if api.answers else 204)
                self.end_headers()

            def log_message(self, format, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_port}/ingest/v1"


@pytest.fixture
def script(monkeypatch):
    spec = importlib.util.spec_from_file_location("unfinished_tasks", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module.time, "sleep", lambda seconds: None)
    return module


def _run(script, monkeypatch, home: Path, api: _Api, **env: str) -> None:
    for name, value in {"AGENT_ID": _AGENT, "INGEST_URL": api.url, "INGEST_API_KEY": "agent-key", **env}.items():
        monkeypatch.setenv(name, value)
    assert_that(script.main(["collect", str(home)]), equal_to(0))
    assert_that(script.main(["report", str(home)]), equal_to(0))


def _write(home: Path, name: str, state) -> None:
    home.mkdir(parents=True, exist_ok=True)
    (home / name).write_text(state if isinstance(state, str) else json.dumps(state))


def _read(home: Path, name: str) -> dict:
    return json.loads((home / name).read_text())


def test_a_task_left_in_flight_is_reported_and_the_new_runtime_starts_clean(script, monkeypatch, tmp_path: Path):
    api = _Api()
    _write(tmp_path, "agentbarn-tasks-in-flight.json", {_TASK: {"conversation": "s1"}})

    _run(script, monkeypatch, tmp_path, api)

    [(path, key, body)] = api.calls
    assert_that((path, key), equal_to((f"/ingest/v1/agents/{_AGENT}/tasks/{_TASK}/interrupted", "Bearer agent-key")))
    assert_that(body["runs_left"], is_(False))
    assert_that((tmp_path / "agentbarn-tasks-in-flight.json").exists(), is_(False))
    assert_that(
        _read(tmp_path, "agentbarn-tasks-unfinished.json")[_TASK], has_entries(conversation="s1", reported=True)
    )


def test_nothing_is_reported_when_no_run_died(script, monkeypatch, tmp_path: Path):
    api = _Api()

    _run(script, monkeypatch, tmp_path, api)

    assert_that(api.calls, equal_to([]))


def test_a_scheduled_run_keeps_its_schedule_only_when_runs_are_left(script, monkeypatch, tmp_path: Path):
    api = _Api()
    _write(
        tmp_path,
        "agentbarn-tasks-in-flight.json",
        {
            _TASK: {"conversation": "c1", "job_id": "weekly", "once": False},
            _OTHER_TASK: {"conversation": "c2", "job_id": "reminder", "once": True},
        },
    )
    links = {"weekly": {"task_id": _TASK}, "reminder": {"task_id": _OTHER_TASK}}
    _write(tmp_path, "agentbarn-task-schedules.json", links)

    _run(script, monkeypatch, tmp_path, api)

    reported = [(path.split("/")[-2], body["runs_left"]) for path, _, body in api.calls]
    assert_that(reported, contains_inanyorder((_TASK, True), (_OTHER_TASK, False)))
    assert_that(_read(tmp_path, "agentbarn-task-schedules.json"), equal_to({"weekly": {"task_id": _TASK}}))


@pytest.mark.parametrize("entry", [{"conversation": "c1", "job_id": "now", "once": True}, {"conversation": "s1"}])
def test_a_task_another_schedule_still_follows_has_runs_left(script, monkeypatch, tmp_path: Path, entry: dict):
    api = _Api()
    _write(tmp_path, "agentbarn-tasks-in-flight.json", {_TASK: entry})
    _write(tmp_path, "agentbarn-task-schedules.json", {"now": {"task_id": _OTHER_TASK}, "weekly": {"task_id": _TASK}})

    _run(script, monkeypatch, tmp_path, api)

    assert_that([body["runs_left"] for _, _, body in api.calls], equal_to([True]))


def test_an_unreachable_api_is_tried_again_with_the_same_restart_time(script, monkeypatch, tmp_path: Path):
    api = _Api(503, 401, 204)
    _write(tmp_path, "agentbarn-tasks-in-flight.json", {_TASK: {"conversation": "s1"}})

    _run(script, monkeypatch, tmp_path, api)

    assert_that((len(api.calls), len({body["restarted_at"] for _, _, body in api.calls})), equal_to((3, 1)))


def test_a_refused_task_is_not_tried_again(script, monkeypatch, tmp_path: Path):
    api = _Api(404)
    _write(tmp_path, "agentbarn-tasks-in-flight.json", {_TASK: {"conversation": "s1"}})

    _run(script, monkeypatch, tmp_path, api)

    assert_that(len(api.calls), equal_to(1))


def test_a_task_not_reported_before_the_next_restart_is_kept(script, monkeypatch, tmp_path: Path):
    api = _Api()
    earlier = {"conversation": "s1", "restarted_at": "2026-12-01T10:00:00+00:00", "runs_left": False}
    _write(
        tmp_path,
        "agentbarn-tasks-unfinished.json",
        {_TASK: earlier, _OTHER_TASK: {**earlier, "reported": True}},
    )

    _run(script, monkeypatch, tmp_path, api)

    assert_that([body["restarted_at"] for _, _, body in api.calls], equal_to(["2026-12-01T10:00:00+00:00"]))
    assert_that(list(_read(tmp_path, "agentbarn-tasks-unfinished.json")), equal_to([_TASK]))


def test_a_reported_task_is_still_known_when_the_first_start_failed(script, monkeypatch, tmp_path: Path):
    api = _Api()
    _write(tmp_path, "agentbarn-tasks-in-flight.json", {_TASK: {"conversation": "s1"}})

    _run(script, monkeypatch, tmp_path, api)
    _run(script, monkeypatch, tmp_path, api)

    assert_that(len(api.calls), equal_to(1))
    assert_that(_read(tmp_path, "agentbarn-tasks-unfinished.json")[_TASK], has_entries(reported=True))


def test_a_hermes_bots_task_is_reported_with_the_bots_own_key(script, monkeypatch, tmp_path: Path):
    api = _Api()
    profile = tmp_path / "profiles" / _BOT
    _write(profile, "agentbarn-tasks-in-flight.json", {_TASK: {"conversation": "s1"}})
    _write(profile, ".env", f'AGENT_ID={_BOT}\nINGEST_URL={api.url}\nINGEST_API_KEY="bot \\"key"\n')

    _run(script, monkeypatch, tmp_path, api)

    assert_that([(path.split("/")[4], key) for path, key, _ in api.calls], equal_to([(_BOT, 'Bearer bot "key')]))


def test_an_openclaw_bots_task_is_reported_with_the_bots_own_key(script, monkeypatch, tmp_path: Path):
    api = _Api()
    secrets = tmp_path / "secrets" / _BOT
    for name, value in {"AGENT_ID": _BOT, "INGEST_URL": api.url, "INGEST_API_KEY": "bot-key"}.items():
        _write(secrets, name, value)
    _write(tmp_path, "agentbarn-tasks-in-flight.json", {_TASK: {"agent": _BOT, "conversation": "s1"}})

    _run(script, monkeypatch, tmp_path, api, BOT_SECRET_ROOT=str(tmp_path / "secrets"))

    assert_that([(path.split("/")[4], key) for path, key, _ in api.calls], equal_to([(_BOT, "Bearer bot-key")]))


@pytest.mark.parametrize("state", ["not json", "[]", json.dumps({_TASK: "broken"})])
def test_a_damaged_file_never_stops_the_agent_from_starting(script, monkeypatch, tmp_path: Path, state: str):
    api = _Api()
    _write(tmp_path, "agentbarn-tasks-in-flight.json", state)

    _run(script, monkeypatch, tmp_path, api)

    assert_that(api.calls, equal_to([]))


@pytest.mark.parametrize(
    ("runtime", "home", "gateway"),
    [("hermes", "/opt/data", "exec hermes gateway run"), ("openclaw", '"$HOME/.openclaw"', "exec openclaw gateway")],
)
def test_both_runtimes_collect_after_bots_are_set_up_and_before_the_gateway(runtime: str, home: str, gateway: str):
    start = (_SCRIPT.parent / runtime / "start.sh").read_text(encoding="utf-8")
    collect = start.index(f"python3 /app/config/unfinished-tasks.py collect {home} || true")
    report = start.index(f"python3 /app/config/unfinished-tasks.py report {home} &")

    assert start.index("python3 /app/config/bot-setup.py\n") < collect < report
    assert report < start.index("bot-setup.py --launch") < start.index(gateway)
