# Platform jobs on a job engine — change log

Status: Active
Epic: not yet ticketed
Related context: [ADR: run the platform's periodic jobs on a Hatchet engine](../../adr/2026-12-15-hatchet-runs-platform-jobs.md), [service deployment](../../architecture/runtime-and-deployment.md#service-deployment), [operations: job engine](../../guidelines/operations.md#job-engine)

## Current state

- Delivered: the engine-neutral job registry and worker (`api/jobs_app.py`), the child-process runner and engine seam (`api/core/jobs.py`), its one Hatchet adapter (`api/infrastructure/hatchet.py`), and an opt-in local engine and worker (`make jobs-up`). Tests hold the registry to the Helm CronJobs' names, schedules, time limits, entry points and retries.
- In transition: in clusters every deploy installs the engine and runs every job on it, with no CronJob deployed; the CronJob templates stay in the chart as the way back (`JOBS_ON_ENGINE`). Staging gets this first; each other environment gets it at its next deploy. `./run.sh` still runs the jobs as Compose loop services unless `make jobs-up` is used.
- Next: watch the jobs on staging's engine against their CronJobs' last runs before the next production release.
- Blockers: none. Decided by the maintainer on 2026-12-16: one worker, not two split by privilege. The staging deploy account may read and write Secrets and create Jobs, volume claims and ingresses (asked of the API server on 2026-12-16).

## Changes

### 2026-12-15 — registry, worker and opt-in local engine

- Delivered: `api/jobs_app.py` registers all sixteen periodic jobs; `run_job` in `api/core/jobs.py` runs each pass as a child process with its CronJob's command and kills it at its time limit or on cancel; only `api/infrastructure/hatchet.py` imports the Hatchet SDK; `make jobs-up` starts the engine and worker locally and stops the loop services.
- Changed: `hatchet-sdk` dependency; `hatchet-lite` and `jobs` Compose services under the `hatchet` profile; `./stop.sh` stops them. No Helm, CI or deployment change.
- Follow-up: cluster deployment; moving jobs over in batches behind `JOBS_ENABLED`; an engine-neutral interface for the Jobs page to list, pause, run and cancel; the `activity-review` Deployment as a one-minute job; removing the CronJob templates, loop services and each module's `--watch` loop; the platform Jobs page.

### 2026-12-15 — engine release and jobs worker for clusters

- Delivered: a `hatchet` chart (the engine, its config volume, a hook that creates its role and database on `postgres-app`, and a hook that keeps a worker token in a Secret), with its queries going through the application's PgBouncer, installed by every deploy, with passwords the chart makes and keeps; a `jobs` worker Deployment in the API chart that exists while `jobsWorker.jobs` names a job; every CronJob template now gives way when its job is named there.
- Changed: every job runs on the engine in every environment; the optional `JOBS_ON_ENGINE` variable (`STAGING_JOBS_ON_ENGINE` on staging, `JOBS_ON_ENGINE` in `.env.deploy`) narrows that. PgBouncer checks roles it has no password for against PostgreSQL (`auth_user`), and `pgbouncer-app` has a 15-connection `hatchet` pool. `postgres-app` allows 150 connections, which restarts PostgreSQL once on the next deploy.
- Fixed after the first staging deploy (2026-12-15): the database setup hook connected once, in the first second of its pod's life, and was refused although PostgreSQL was up, which failed the deploy before the API release; it now waits up to two minutes for the server.
- Worker CPU limit raised from one core to two (2026-12-16): on staging every run completed, but passes that cost 6.6 CPU-seconds took about 20 seconds because overlapping passes shared one core, against a 55-second limit on `workflow-maintenance`.
- Follow-up: the Jobs page and its engine-neutral interface; the `activity-review` Deployment as a one-minute job; a hostname for the engine's dashboard (it cannot share a host whose `/api` belongs to AgentBarn); removing the CronJob templates, loop services and each module's `--watch` loop once every job has moved; an alert when the worker is down or a job has not run.
