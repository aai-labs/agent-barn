import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import quote

IN_FLIGHT = "agentbarn-tasks-in-flight.json"
UNFINISHED = "agentbarn-tasks-unfinished.json"
SCHEDULES = "agentbarn-task-schedules.json"
MAIN_AGENT = "main"
FIRST_RETRY_SECONDS = 2
MAX_RETRY_SECONDS = 60
REPORTED_KEPT = timedelta(minutes=10)


def read_state(path: Path) -> dict:
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {key: value for key, value in state.items() if isinstance(value, dict)} if isinstance(state, dict) else {}


def save_state(path: Path, state: dict) -> None:
    staged = path.with_name(path.name + ".tmp")
    staged.write_text(json.dumps(state), encoding="utf-8")
    staged.replace(path)


def homes(root: Path) -> list[Path]:
    return [root, *sorted(path for path in root.glob("profiles/*") if path.is_dir())]


def collect(home: Path) -> None:
    now = datetime.now(UTC)
    unfinished = {
        task_id: entry
        for task_id, entry in read_state(home / UNFINISHED).items()
        if not entry.get("reported") or now - datetime.fromisoformat(entry["restarted_at"]) < REPORTED_KEPT
    }
    links = read_state(home / SCHEDULES)
    linked = len(links)
    for task_id, entry in read_state(home / IN_FLIGHT).items():
        if entry.get("once"):
            links.pop(entry.get("job_id"), None)
        followed = any(link.get("task_id") == task_id for link in links.values())
        runs_left = followed or (bool(entry.get("job_id")) and not entry.get("once"))
        unfinished[task_id] = {**entry, "restarted_at": now.isoformat(), "runs_left": runs_left}
    if len(links) != linked:
        save_state(home / SCHEDULES, links)
    if unfinished or (home / UNFINISHED).exists():
        save_state(home / UNFINISHED, unfinished)
    (home / IN_FLIGHT).unlink(missing_ok=True)


def profile_identity(path: Path) -> dict:
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        name, separator, value = line.partition("=")
        if separator:
            values[name] = value[1:-1].replace('\\"', '"').replace("\\\\", "\\") if value.startswith('"') else value
    return values


def identity(root: Path, home: Path, entry: dict) -> dict:
    agent = entry.get("agent") or MAIN_AGENT
    try:
        if home != root:
            return profile_identity(home / ".env")
        if agent != MAIN_AGENT:
            secrets = Path(os.environ.get("BOT_SECRET_ROOT") or "/run/agentbarn/bots") / Path(agent).name
            return {name: (secrets / name).read_text() for name in ("AGENT_ID", "INGEST_URL", "INGEST_API_KEY")}
    except OSError:
        return {}
    return dict(os.environ)


def report(task_id: str, entry: dict, agent: dict) -> bool:
    url = f"{agent['INGEST_URL'].rstrip('/')}/agents/{agent['AGENT_ID']}/tasks/{quote(task_id, safe='')}/interrupted"
    request = urllib.request.Request(
        url,
        data=json.dumps({"restarted_at": entry["restarted_at"], "runs_left": entry["runs_left"]}).encode(),
        headers={"Authorization": "Bearer " + agent["INGEST_API_KEY"], "Content-Type": "application/json"},
        method="POST",
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=10):
            return True
    except urllib.error.HTTPError as error:
        return error.code in {404, 422}
    except OSError:
        return False


def report_all(root: Path) -> bool:
    finished = True
    for home in homes(root):
        unfinished = read_state(home / UNFINISHED)
        for task_id, entry in unfinished.items():
            if entry.get("reported"):
                continue
            agent = identity(root, home, entry)
            if not all(agent.get(name) for name in ("AGENT_ID", "INGEST_URL", "INGEST_API_KEY")):
                continue
            if report(task_id, entry, agent):
                entry["reported"] = True
                save_state(home / UNFINISHED, unfinished)
            else:
                finished = False
    return finished


def main(argv: list[str]) -> int:
    action, root = argv[0], Path(argv[1])
    if action == "collect":
        for home in homes(root):
            collect(home)
        return 0
    delay = FIRST_RETRY_SECONDS
    while not report_all(root):
        time.sleep(delay)
        delay = min(delay * 2, MAX_RETRY_SECONDS)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
