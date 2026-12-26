"""The Hatchet adapter (`api/infrastructure/hatchet.py`): what it asks the engine for."""

import base64
import json
from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from hatchet_sdk import ClientConfig, Hatchet
from hatchet_sdk.exceptions import NonRetryableError

from api.core.jobs import STOP_GRACE_SECONDS, Job, JobStopped
from api.infrastructure import hatchet as adapter
from api.infrastructure.hatchet import HatchetJobEngine
from api.jobs_app import JOBS


class _RecordingHatchet:
    """Stands in for the SDK client: keeps what each task was registered with."""

    def __init__(self) -> None:
        self.options: dict[str, Any] = {}
        self.run: Any = None
        self.worker_options: dict[str, Any] = {}

    def task(self, **options: Any) -> Any:
        self.options = options

        def register(run: Any) -> Any:
            self.run = run
            return run

        return register

    def worker(self, name: str, **options: Any) -> Any:
        self.worker_options = {"name": name, **options}
        return SimpleNamespace(start=lambda: None)


def _engine() -> tuple[HatchetJobEngine, _RecordingHatchet]:
    recorder = _RecordingHatchet()
    return HatchetJobEngine(recorder), recorder  # ty: ignore[invalid-argument-type]


def _offline_client() -> Hatchet:
    def part(claims: dict[str, str]) -> str:
        return base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")

    claims = {"sub": "tenant", "server_url": "http://localhost:1", "grpc_broadcast_address": "localhost:1"}
    return Hatchet(config=ClientConfig(token=f"{part({'alg': 'ES256'})}.{part(claims)}.signature"))


@pytest.mark.parametrize("job", JOBS, ids=lambda job: job.name)
def test_a_job_is_registered_on_its_schedule_and_never_twice_at_once(job: Job) -> None:
    engine, recorder = _engine()

    engine.task(job)

    assert (recorder.options["name"], recorder.options["on_crons"]) == (job.name, [job.cron])
    concurrency = recorder.options["concurrency"]
    assert (concurrency.max_runs, concurrency.strategy, concurrency.expression) == (1, "CANCEL_NEWEST", "'singleton'")


@pytest.mark.parametrize("job", JOBS, ids=lambda job: job.name)
def test_the_engine_gives_up_on_a_run_only_after_the_worker_has_killed_it(job: Job) -> None:
    engine, recorder = _engine()

    engine.task(job)

    margin = recorder.options["execution_timeout"] - timedelta(seconds=job.timeout_seconds)
    assert timedelta(seconds=STOP_GRACE_SECONDS) < margin <= timedelta(seconds=60)


@pytest.mark.parametrize("job", JOBS, ids=lambda job: job.name)
def test_a_job_is_retried_as_often_as_the_registry_says(job: Job) -> None:
    engine, recorder = _engine()

    engine.task(job)

    assert recorder.options["retries"] == job.retries


def test_a_run_passes_the_engines_cancel_to_the_job(monkeypatch: pytest.MonkeyPatch) -> None:
    engine, recorder = _engine()
    job = JOBS[0]
    engine.task(job)
    seen: list[Any] = []
    monkeypatch.setattr(adapter, "run_job", lambda ran, stop_requested: seen.append((ran, stop_requested)))
    ctx = SimpleNamespace(is_cancelled=False)

    recorder.run(None, ctx)

    ran, stop_requested = seen[0]
    assert ran is job
    assert stop_requested() is False
    ctx.is_cancelled = True
    assert stop_requested() is True


def test_a_run_that_was_stopped_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    engine, recorder = _engine()
    engine.task(JOBS[0])

    def stopped(job: Job, stop_requested: Any) -> None:
        raise JobStopped("agent-autostop passed its 3600s time limit")

    monkeypatch.setattr(adapter, "run_job", stopped)

    with pytest.raises(NonRetryableError, match="time limit"):
        recorder.run(None, SimpleNamespace(is_cancelled=False))


def test_a_run_that_failed_reaches_the_engine_as_it_was_raised(monkeypatch: pytest.MonkeyPatch) -> None:
    engine, recorder = _engine()
    engine.task(JOBS[0])

    def failed(job: Job, stop_requested: Any) -> None:
        raise RuntimeError("agent-autostop exited with status 1")

    monkeypatch.setattr(adapter, "run_job", failed)

    with pytest.raises(RuntimeError, match="status 1"):
        recorder.run(None, SimpleNamespace(is_cancelled=False))


def test_the_worker_serves_every_job_it_is_given() -> None:
    engine, recorder = _engine()

    engine.serve(JOBS[:3])

    assert recorder.worker_options["name"] == "jobs"
    assert len(recorder.worker_options["workflows"]) == 3


def test_the_real_client_accepts_every_task_without_a_server() -> None:
    # Hatchet reads the task function's annotations when it registers it; an import that
    # only exists for the type checker fails here and nowhere else before the worker starts.
    engine = HatchetJobEngine(_offline_client())

    assert [engine.task(job).name for job in JOBS] == [job.name for job in JOBS]
