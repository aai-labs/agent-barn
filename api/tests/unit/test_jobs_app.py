"""The job registry the jobs worker runs (`api/jobs_app.py`)."""

import re
from pathlib import Path

import pytest

from api.domains.restore_points.constants import RESTORE_POINT_RECONCILIATION_MAX_RUNTIME_SECONDS
from api.jobs_app import JOBS, enabled_jobs

API = Path(__file__).resolve().parents[2]
TEMPLATES = Path(__file__).resolve().parents[3] / "helm" / "agentbarn-api" / "templates"
# Three jobs run every minute, so this allows two more on any one minute. Each pass that
# overlaps another is one more Python process in the worker's memory and CPU limits
# (`jobsWorker.resources` in the API chart, sized for this number): raise them together.
MAX_JOBS_STARTING_PER_MINUTE = 5


def _start_minutes(cron: str) -> set[int]:
    minute, hour, *rest = cron.split()
    # A daily job fixes its hour too; it is counted on its minute in every hour, which can
    # only overstate the load on that minute.
    assert (hour == "*" or hour.isdigit()) and rest == ["*"] * 3, f"unsupported schedule {cron!r}"
    match = re.fullmatch(r"(\*|\d+)(?:-(\d+))?(?:/(\d+))?", minute)
    assert match, f"unsupported minute field in {cron!r}"
    start, end, step = match.groups()
    first = 0 if start == "*" else int(start)
    # A bare start with a step ("5/10") runs to the end of the hour, as in cron.
    last = 59 if start == "*" or (step and not end) else int(end or start)
    return set(range(first, last + 1, int(step or 1)))


def _interval_seconds(cron: str) -> int:
    match = re.fullmatch(r"(?:\*|\d+-59)/(\d+) \* \* \* \*", cron)
    assert match, f"expected an every-N-minutes schedule, got {cron!r}"
    return int(match.group(1)) * 60


def test_the_chart_switches_exactly_the_registrys_jobs() -> None:
    # `agentbarn-api.jobSwitches` names the jobs the worker is told to run; a job missing
    # there would never run in a cluster, and one only there is a name the worker refuses.
    helpers = (TEMPLATES / "_helpers.tpl").read_text()
    switches = re.search(r'define "agentbarn-api\.jobSwitches" -\}\}\n(.*?)\{\{- end \}\}', helpers, re.DOTALL)
    assert switches is not None
    names = [line.split(":", 1)[0] for line in switches.group(1).splitlines() if line.strip()]
    assert sorted(names) == sorted(job.name for job in JOBS)


def test_no_job_has_a_cronjob_of_its_own() -> None:
    # A job that also ran as a CronJob would run twice.
    assert not [path.name for path in TEMPLATES.iterdir() if "kind: CronJob" in path.read_text()]


def test_no_minute_starts_more_jobs_than_the_worker_is_sized_for() -> None:
    starts = {job.name: _start_minutes(job.cron) for job in JOBS}
    for minute in range(60):
        starting = sorted(name for name, minutes in starts.items() if minute in minutes)
        assert len(starting) <= MAX_JOBS_STARTING_PER_MINUTE, f"minute {minute} starts {starting}"


@pytest.mark.parametrize("name", ["restore-point-schedule", "restore-point-reconciliation"])
def test_a_restore_point_pass_is_stopped_inside_its_own_window(name: str) -> None:
    # The engine drops a tick that finds a run in flight, so a pass that never finishes
    # (a hung call) would skip every later one unless it is stopped before the next tick.
    job = next(job for job in JOBS if job.name == name)
    assert 0 < job.timeout_seconds < _interval_seconds(job.cron)


def test_the_restore_point_reconciliation_has_room_for_its_own_time_budget() -> None:
    job = next(job for job in JOBS if job.name == "restore-point-reconciliation")
    assert job.timeout_seconds > RESTORE_POINT_RECONCILIATION_MAX_RUNTIME_SECONDS


def test_no_setting_means_the_worker_owns_every_job() -> None:
    assert enabled_jobs(None) == JOBS
    assert enabled_jobs(" ") == JOBS


def test_the_setting_limits_the_worker_to_the_jobs_it_names() -> None:
    assert [job.name for job in enabled_jobs("oauth-purge, cost-sync")] == ["cost-sync", "oauth-purge"]


def test_a_misspelt_job_stops_the_worker_from_starting() -> None:
    with pytest.raises(ValueError, match="cost-sink"):
        enabled_jobs("cost-sink")


def test_only_the_adapter_knows_the_engine() -> None:
    importers = sorted(
        str(path.relative_to(API))
        for path in API.rglob("*.py")
        if ".venv" not in path.parts and "tests" not in path.parts and "hatchet_sdk" in path.read_text()
    )
    assert importers == ["infrastructure/hatchet.py"]
