# Platform jobs on a job engine — change log

Status: Active
Epic: not yet ticketed
Related context: [ADR: run the platform's periodic jobs on a Hatchet engine](../../adr/2026-12-15-hatchet-runs-platform-jobs.md), [service deployment](../../architecture/runtime-and-deployment.md#service-deployment), [operations: job engine](../../guidelines/operations.md#job-engine)

## Current state

- Delivered: the engine-neutral job registry and worker (`api/jobs_app.py`), the child-process runner and engine seam (`api/core/jobs.py`), its one Hatchet adapter (`api/infrastructure/hatchet.py`), and an opt-in local engine and worker (`make jobs-up`). Tests hold the registry to the Helm CronJobs' names, schedules, time limits, entry points and retries.
- In transition: on staging every job runs on the engine and no CronJob is deployed (`JOB_ENGINE_ENABLED`, set by `deploy.yml` there only); the CronJob templates stay in the chart as the way back (`STAGING_JOBS_ON_ENGINE`). Every other cluster still runs every job as a CronJob, and `./run.sh` still runs them as Compose loop services unless `make jobs-up` is used.
- Next: watch the jobs on staging's engine against their CronJobs' last runs, then turn the engine on for the other environments.
- Blockers: none. Decided by the maintainer on 2026-12-16: one worker, not two split by privilege. The staging deploy account may read and write Secrets and create Jobs, volume claims and ingresses (asked of the API server on 2026-12-16).

## Changes

### 2026-12-15 — registry, worker and opt-in local engine

- Delivered: `api/jobs_app.py` registers all sixteen periodic jobs; `run_job` in `api/core/jobs.py` runs each pass as a child process with its CronJob's command and kills it at its time limit or on cancel; only `api/infrastructure/hatchet.py` imports the Hatchet SDK; `make jobs-up` starts the engine and worker locally and stops the loop services.
- Changed: `hatchet-sdk` dependency; `hatchet-lite` and `jobs` Compose services under the `hatchet` profile; `./stop.sh` stops them. No Helm, CI or deployment change.
- Follow-up: cluster deployment; moving jobs over in batches behind `JOBS_ENABLED`; an engine-neutral interface for the Jobs page to list, pause, run and cancel; the `activity-review` Deployment as a one-minute job; removing the CronJob templates, loop services and each module's `--watch` loop; the platform Jobs page.

### 2026-12-15 — engine release and jobs worker for clusters

- Delivered: a `hatchet` chart (the engine, its config volume, a hook that creates its role and database on `postgres-app`, and a hook that keeps a worker token in a Secret), with its queries going through the application's PgBouncer, installed only where the deploy sets `JOB_ENGINE_ENABLED=true`, with passwords the chart makes and keeps; a `jobs` worker Deployment in the API chart that exists while `jobsWorker.jobs` names a job; every CronJob template now gives way when its job is named there.
- Changed: `deploy.yml` turns the engine on for staging only, where every job then runs on it; the optional `STAGING_JOBS_ON_ENGINE` variable narrows that. `.env.deploy.spec` documents `JOB_ENGINE_ENABLED` and `JOBS_ON_ENGINE` for operator deploys. PgBouncer checks roles it has no password for against PostgreSQL (`auth_user`), and `pgbouncer-app` gets a 15-connection `hatchet` pool where the engine is installed. `postgres-app` allows 150 connections. With the engine off, the Helmfile renders what it rendered before except for those last two changes, which restart the pooler and PostgreSQL once on the next deploy.
- Follow-up: the Jobs page and its engine-neutral interface; the `activity-review` Deployment as a one-minute job; a hostname for the engine's dashboard (it cannot share a host whose `/api` belongs to AgentBarn); removing the CronJob templates, loop services and each module's `--watch` loop once every job has moved; an alert when the worker is down or a job has not run.
