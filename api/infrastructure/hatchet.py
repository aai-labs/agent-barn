"""The Hatchet implementation of `api.core.jobs.JobEngine`.

The only module that imports `hatchet_sdk`; `api/tests/unit/test_jobs_app.py` keeps it
that way. Connection settings come from the SDK's own `HATCHET_CLIENT_*` environment
variables.
"""

from datetime import timedelta

# Hatchet resolves a task's annotations at runtime, so these cannot be TYPE_CHECKING imports.
from hatchet_sdk import ConcurrencyStrategy, Context, Hatchet
from hatchet_sdk.exceptions import NonRetryableError
from hatchet_sdk.runnables.workflow import Standalone

from api.core.jobs import STOP_GRACE_SECONDS, Job, JobStopped, run_job

WORKER_NAME = "jobs"
# Jobs that may run at the same moment. The busiest minute starts three.
WORKER_SLOTS = 8
# Hatchet releases a run it times out whether or not the worker's code has returned, and
# then lets the next tick start. `run_job` therefore enforces the limit, and Hatchet's own
# is this much longer: time for the pass to be killed and the failure reported.
ENGINE_TIMEOUT_MARGIN = timedelta(seconds=STOP_GRACE_SECONDS + 20)
RETRY_BACKOFF_FACTOR = 2.0
RETRY_BACKOFF_MAX = timedelta(seconds=60)


class HatchetJobEngine:
    def __init__(self, hatchet: Hatchet | None = None) -> None:
        self.hatchet = hatchet or Hatchet()

    def task(self, job: Job) -> Standalone[None, None]:
        def run(input: None, ctx: Context) -> None:
            try:
                run_job(job, stop_requested=lambda: ctx.is_cancelled)
            except JobStopped as exc:
                raise NonRetryableError(str(exc)) from exc

        return self.hatchet.task(
            name=job.name,
            on_crons=[job.cron],
            # The CronJobs' `concurrencyPolicy: Forbid`: a tick that finds a run in flight is dropped.
            concurrency=ConcurrencyStrategy(expression="'singleton'", max_runs=1, strategy="CANCEL_NEWEST"),
            execution_timeout=timedelta(seconds=job.timeout_seconds) + ENGINE_TIMEOUT_MARGIN,
            retries=job.retries,
            backoff_factor=RETRY_BACKOFF_FACTOR if job.retries else None,
            backoff_max=RETRY_BACKOFF_MAX if job.retries else None,
        )(run)

    def serve(self, jobs: tuple[Job, ...]) -> None:
        self.hatchet.worker(WORKER_NAME, slots=WORKER_SLOTS, workflows=[self.task(job) for job in jobs]).start()
