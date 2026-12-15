# Platform jobs on a job engine — change log

Status: Active
Epic: not yet ticketed
Related context: [ADR: run the platform's periodic jobs on a Hatchet engine](../../adr/2026-12-15-hatchet-runs-platform-jobs.md), [service deployment](../../architecture/runtime-and-deployment.md#service-deployment), [operations: job engine](../../guidelines/operations.md#job-engine)

## Current state

- Delivered: the engine-neutral job registry and worker (`api/jobs_app.py`), the child-process runner and engine seam (`api/core/jobs.py`), its one Hatchet adapter (`api/infrastructure/hatchet.py`), and an opt-in local engine and worker (`make jobs-up`). Tests hold the registry to the Helm CronJobs' names, schedules, time limits, entry points and retries.
- In transition: every job still runs as a CronJob in clusters and as a Compose loop service under `./run.sh`. The engine can be deployed to a cluster (the `hatchet` release, installed only where the deploy sets `HATCHET_DB_PASSWORD`) and the API chart can move jobs to it one at a time (`JOBS_ON_ENGINE`), but no environment has either set. Locally the engine runs the jobs only after `make jobs-up`, which stops the loop services.
- Next: set the staging secrets so the engine is installed there, then move a first batch of jobs with `STAGING_JOBS_ON_ENGINE` and compare each with its CronJob's last runs.
- Blockers: one worker or two split by privilege (today one worker holds the API's whole environment); whether the staging deploy account may read Secrets, which the token hook needs (it is the account the LiteLLM key hooks write Secrets with).

## Changes

### 2026-12-15 — registry, worker and opt-in local engine

- Delivered: `api/jobs_app.py` registers all sixteen periodic jobs; `run_job` in `api/core/jobs.py` runs each pass as a child process with its CronJob's command and kills it at its time limit or on cancel; only `api/infrastructure/hatchet.py` imports the Hatchet SDK; `make jobs-up` starts the engine and worker locally and stops the loop services.
- Changed: `hatchet-sdk` dependency; `hatchet-lite` and `jobs` Compose services under the `hatchet` profile; `./stop.sh` stops them. No Helm, CI or deployment change.
- Follow-up: cluster deployment; moving jobs over in batches behind `JOBS_ENABLED`; an engine-neutral interface for the Jobs page to list, pause, run and cancel; the `activity-review` Deployment as a one-minute job; removing the CronJob templates, loop services and each module's `--watch` loop; the platform Jobs page.

### 2026-12-15 — engine release and jobs worker for clusters

- Delivered: a `hatchet` chart (the engine, its config volume, a hook that creates its role and database on `postgres-app`, and a hook that keeps a worker token in a Secret), with its queries going through the application's PgBouncer, installed only where the deploy sets `HATCHET_DB_PASSWORD`; a `jobs` worker Deployment in the API chart that exists while `jobsWorker.jobs` names a job; every CronJob template now gives way when its job is named there.
- Changed: `deploy.yml` passes `STAGING_HATCHET_DB_PASSWORD`, `STAGING_HATCHET_ADMIN_PASSWORD` and the `STAGING_JOBS_ON_ENGINE` variable on staging only; `.env.deploy.spec` documents the same three settings for operator deploys. The `pgbouncer` chart takes further users (`extraUsers`), and `pgbouncer-app` gets the `hatchet` role and a 15-connection pool where the engine is installed. With none of the three set, the Helmfile renders what it rendered before except for the pooler's start script, which gained the extra-user lines; that restarts the pooler once on the next deploy.
- Follow-up: the Jobs page and its engine-neutral interface; the `activity-review` Deployment as a one-minute job; removing the CronJob templates, loop services and each module's `--watch` loop once every job has moved; an alert when the worker is down or a job has not run.
