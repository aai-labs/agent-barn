"""What a periodic job is, how one pass of it runs, and what its runner must provide.

Nothing here knows which job engine is in use; `api/infrastructure/hatchet.py` is the only
implementation of `JobEngine`. The registry and the worker entry point are in
`api/jobs_app.py`. See `docs/adr/2026-12-15-hatchet-runs-platform-jobs.md`.
"""

import subprocess
import sys
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from threading import Thread
from typing import IO, Protocol

# How often a running pass is checked for its time limit and for a stop request.
POLL_SECONDS = 0.5
# How long a pass gets between SIGTERM and SIGKILL once it has to stop.
STOP_GRACE_SECONDS = 10.0
# Lines of a failed pass's stderr that travel with the failure to the engine.
ERROR_TAIL_LINES = 30


@dataclass(frozen=True)
class Job:
    name: str
    cron: str
    timeout_seconds: int
    # The module whose `main()` is one pass: the entry point the job's CronJob runs.
    module: str
    # Further attempts after a failed pass. A pass stopped at its time limit or on request
    # is not attempted again.
    retries: int


class JobStopped(Exception):
    """The pass was killed: it reached its time limit, or its runner asked it to stop."""


def run_job(job: Job, stop_requested: Callable[[], bool] | None = None) -> None:
    """One pass of `job` in a process of its own, as its CronJob's pod was: fresh module
    state, its own database connections, and a kill that works whatever the code is doing.
    Returns when the pass exits cleanly. Raises `JobStopped` once the pass has been killed
    at `job.timeout_seconds` or because `stop_requested()` turned true, and `RuntimeError`
    with the end of its stderr when it exits non-zero."""
    process = subprocess.Popen(
        [sys.executable, "-c", f"from {job.module} import main; main()"],
        stderr=subprocess.PIPE,
        text=True,
        errors="replace",
    )
    assert process.stderr is not None
    tail: deque[str] = deque(maxlen=ERROR_TAIL_LINES)
    relay = Thread(target=_relay, args=(process.stderr, tail), daemon=True)
    relay.start()
    deadline = time.monotonic() + job.timeout_seconds
    try:
        while True:
            try:
                status = process.wait(timeout=POLL_SECONDS)
                break
            except subprocess.TimeoutExpired:
                if time.monotonic() >= deadline:
                    raise JobStopped(f"{job.name} passed its {job.timeout_seconds}s time limit") from None
                if stop_requested is not None and stop_requested():
                    raise JobStopped(f"{job.name} was asked to stop") from None
    finally:
        _stop(process)
        relay.join(timeout=STOP_GRACE_SECONDS)
    if status != 0:
        raise RuntimeError(f"{job.name} exited with status {status}\n{''.join(tail)}".rstrip())


def _relay(stream: IO[str], tail: deque[str]) -> None:
    # The pass's stderr still reaches the worker's own log, line by line as it is written.
    for line in stream:
        sys.stderr.write(line)
        tail.append(line)


def _stop(process: subprocess.Popen[str]) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=STOP_GRACE_SECONDS)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


class JobEngine(Protocol):
    """What the jobs worker needs from a job engine: start each job on its UTC cron, never
    start a job while a run of it is in flight (that tick is dropped), run a failed pass
    again up to `job.retries` times but never one that raised `JobStopped`, and call
    `run_job(job, stop_requested)` for each run with a `stop_requested` that turns true when
    someone cancels the run. `run_job` enforces the time limit itself; an engine's own
    limit, if it has one, must be longer by at least `STOP_GRACE_SECONDS`, so the engine
    never frees a job's place while its process is still alive. Blocks until the worker
    stops."""

    def serve(self, jobs: tuple[Job, ...]) -> None: ...
