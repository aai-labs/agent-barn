# Platform jobs on a job engine — change log

Status: Active
Epic: not yet ticketed
Related context: [ADR: run the platform's periodic jobs on a Hatchet engine](../../adr/2026-12-15-hatchet-runs-platform-jobs.md), [service deployment](../../architecture/runtime-and-deployment.md#service-deployment), [operations: job engine](../../guidelines/operations.md#job-engine)

## Current state

- Delivered: the engine-neutral job registry and worker (`api/jobs_app.py`), the child-process runner and engine seam (`api/core/jobs.py`), its one Hatchet adapter (`api/infrastructure/hatchet.py`), and an opt-in local engine and worker (`make jobs-up`). Tests hold the registry to the Helm CronJobs' names, schedules, time limits, entry points and retries.
- In transition: every job still runs as a CronJob in clusters and as a Compose loop service under `./run.sh`. Nothing deploys the engine or the worker to a cluster. Locally the engine runs the jobs only after `make jobs-up`, which stops the loop services.
- Next: a Helm release for the engine and a `jobs` Deployment in the API chart, with no job moved (`JOBS_ENABLED` naming none that a CronJob still runs) and each CronJob template switched off by the same setting.
- Blockers: where the engine's database lives in clusters (a capped database on `postgres-app`, or its own server); one worker or two split by privilege; how worker tokens are rotated; how the chart's per-job switches (`artifacts.purgeEnabled`, `memory.enabled`) map onto `JOBS_ENABLED`.

## Changes

### 2026-12-15 — registry, worker and opt-in local engine

- Delivered: `api/jobs_app.py` registers all sixteen periodic jobs; `run_job` in `api/core/jobs.py` runs each pass as a child process with its CronJob's command and kills it at its time limit or on cancel; only `api/infrastructure/hatchet.py` imports the Hatchet SDK; `make jobs-up` starts the engine and worker locally and stops the loop services.
- Changed: `hatchet-sdk` dependency; `hatchet-lite` and `jobs` Compose services under the `hatchet` profile; `./stop.sh` stops them. No Helm, CI or deployment change.
- Follow-up: cluster deployment; moving jobs over in batches behind `JOBS_ENABLED`; an engine-neutral interface for the Jobs page to list, pause, run and cancel; the `activity-review` Deployment as a one-minute job; removing the CronJob templates, loop services and each module's `--watch` loop; the platform Jobs page.
