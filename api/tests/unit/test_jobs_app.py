"""The job registry the jobs worker runs (`api/jobs_app.py`)."""

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from api.core.jobs import Job
from api.jobs_app import JOBS, enabled_jobs

API = Path(__file__).resolve().parents[2]
TEMPLATES = Path(__file__).resolve().parents[3] / "helm" / "agentbarn-api" / "templates"
VALUES = Path(__file__).resolve().parents[3] / "helm" / "agentbarn-api" / "values.yaml"


def _cronjob_templates() -> dict[str, str]:
    return {path.name.removesuffix("-cronjob.yaml"): path.read_text() for path in TEMPLATES.glob("*-cronjob.yaml")}


def _value(path: str) -> Any:
    node: Any = yaml.safe_load(VALUES.read_text())
    for key in path.split("."):
        node = node[key]
    return node


def _schedule(template: str) -> str:
    raw = re.search(r"^\s*schedule:\s*(.+)$", template, re.MULTILINE)
    assert raw is not None
    literal = raw.group(1).strip()
    from_values = re.fullmatch(r"\{\{\s*\.Values\.([\w.]+)\s*\|\s*quote\s*\}\}", literal)
    return str(_value(from_values.group(1))) if from_values else literal.strip('"')


def _entry_module(template: str) -> str:
    imported = re.search(r"from (api\.[\w.]+) import main", template)
    as_module = re.search(r'"python", "-m", "(api\.[\w.]+)"', template)
    found = imported or as_module
    assert found is not None
    return found.group(1)


def test_every_cronjob_is_in_the_registry_once() -> None:
    assert sorted(job.name for job in JOBS) == sorted(_cronjob_templates())


@pytest.mark.parametrize("job", JOBS, ids=lambda job: job.name)
def test_a_job_keeps_its_cronjobs_schedule_and_time_limit(job: Job) -> None:
    template = _cronjob_templates()[job.name]
    deadline = re.search(r"activeDeadlineSeconds:\s*(\d+)", template)
    assert deadline is not None
    assert (job.cron, job.timeout_seconds) == (_schedule(template), int(deadline.group(1)))


@pytest.mark.parametrize("job", JOBS, ids=lambda job: job.name)
def test_a_job_runs_its_cronjobs_entry_point(job: Job) -> None:
    assert job.module == _entry_module(_cronjob_templates()[job.name])


@pytest.mark.parametrize("job", JOBS, ids=lambda job: job.name)
def test_a_job_is_attempted_as_often_as_its_cronjob(job: Job) -> None:
    template = _cronjob_templates()[job.name]
    limit = re.search(r"backoffLimit:\s*(\d+)", template)
    if limit is None:
        # Kubernetes' default, which only applies when the pod may be restarted.
        assert "restartPolicy: OnFailure" in template
    assert job.retries == (int(limit.group(1)) if limit else 6)


def test_the_chart_can_move_exactly_the_registrys_jobs_to_the_engine() -> None:
    # `agentbarn-api.jobSwitches` decides, per job, CronJob or engine; a job missing there
    # could not be moved, and one only there would be a name the worker refuses.
    helpers = (TEMPLATES / "_helpers.tpl").read_text()
    switches = re.search(r'define "agentbarn-api\.jobSwitches" -\}\}\n(.*?)\{\{- end \}\}', helpers, re.DOTALL)
    assert switches is not None
    names = [line.split(":", 1)[0] for line in switches.group(1).splitlines() if line.strip()]
    assert sorted(names) == sorted(job.name for job in JOBS)


@pytest.mark.parametrize("job", JOBS, ids=lambda job: job.name)
def test_a_cronjob_gives_way_when_its_job_moves_to_the_engine(job: Job) -> None:
    template = _cronjob_templates()[job.name]
    gate = '{{- if include "agentbarn-api.runsAsCronJob" (dict "ctx" . "job" "' + job.name + '") }}\n'
    assert template.startswith(gate)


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
