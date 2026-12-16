# Platform jobs on a job engine — change log

Status: Active
Epic: [AF-573](https://aai-labs.atlassian.net/browse/AF-573)
Related context: [ADR: run the platform's periodic jobs on a Hatchet engine](../../adr/2026-12-15-hatchet-runs-platform-jobs.md), [service deployment](../../architecture/runtime-and-deployment.md#service-deployment), [operations: job engine](../../guidelines/operations.md#job-engine)

## Current state

- Delivered: the engine-neutral job registry and worker (`api/jobs_app.py`), the child-process runner and engine seam (`api/core/jobs.py`), its one Hatchet adapter (`api/infrastructure/hatchet.py`), an opt-in local engine and worker (`make jobs-up`), and in clusters the `hatchet` release and the jobs worker, which run every periodic job, the activity review included. The engine's dashboard has its own host on staging and production (none on the public instance), linked from Platform → Environment health. The chart has no CronJobs and no way back to them. The registry is the only place a schedule, time limit or retry count is set.
- In production since 2026-12-16; the public instance gets it at its next release. `./run.sh` still runs the jobs as Compose loop services unless `make jobs-up` is used.
- Next: an alert when the worker or engine is down.
- Blockers: none. Decided by the maintainer on 2026-12-16: one worker, not two split by privilege; and the CronJob templates and `JOBS_ON_ENGINE` removed the day production moved.
- Follow-up: an engine-neutral interface for the Jobs page to list, pause, run and cancel, and the platform Jobs page; restricting who can reach the engine dashboards (an IP allowlist or the platform's own sign-in in front, through the chart's `ingress.annotations`); removing the Compose loop services and each module's `--watch` loop; the environment health page's scheduled jobs section, which no longer shows the platform's jobs.

### 2026-12-16 — a hostname for the engine's dashboard (AF-572)

- Added: an optional `ingress.host` on the `hatchet` chart, from `HATCHET_HOST`, which `deploy.yml`'s `resolve-env` job sets per environment (no GitHub variable). Set, the release adds an Ingress for the whole host with a `letsencrypt-http01` certificate and derives the engine's `SERVER_URL`, cookie domain and secure cookie from it. Unset renders exactly as before. Staging gets `hatchet.agent-farm-staging.k8s.aai-labs.com` and production `hatchet.agentbarn.k8s.aai-labs.com` (decided by the maintainer on 2026-12-16), each named after the environment's API host; the public deploy passes none. Each dashboard is reachable from the internet behind the administrator password alone; an optional `ingress.annotations` value is the hook for restricting it later.
- Added: on a host, the engine refuses password changes from the dashboard (`SERVER_ALLOW_CHANGE_PASSWORD=false`), since the token hook signs in with the password in the Secret; and `make check-hatchet` renders the chart both ways in CI and holds the API's dashboard link to the engine's `SERVER_URL`.
- Added: a **Job engine dashboard** button in the Scheduled jobs section of Platform → Environment health that opens the dashboard in a new tab. The environment health response carries `job_engine_dashboard_url` (the API's `JOB_ENGINE_DASHBOARD_URL`, built by Helmfile from the host) and the button shows only when it is set.
- Found while checking Hatchet's source: the engine refuses tokens whose `server_url` claim differs from its current `SERVER_URL`, so turning the host on, changing it or clearing it invalidates the worker token. The token hook already re-mints on refusal, and the same deploy rolls the worker onto the new token: the host is in the API Secret too (the link above), so the worker's `checksum/secret` changes with it, even on a re-run of the same commit. On k3d, turning the host on and off again each re-minted the token, and a worker on the new token registered and ran a task.

### 2026-12-16 — AF-575 — the activity review's Compose service removed

- Removed: the `activity-review` Compose loop service and the `--watch` loop of `api/domains/anomalies/reviews.py`, which only it used. `./run.sh` no longer starts it and `make jobs-up` no longer stops it. Locally the review runs only in the worker `make jobs-up` starts, or once with `make run-activity-review`; detection is off locally by default.
- Observed on staging after #543 (2026-12-16): the review Deployment is gone and the jobs worker ran the job at 14:16 and 14:31, each pass about 10 seconds, `Reviewed 0 agents in 13 organizations, 0 failed`; no Agent had stored activity since 12:31. The worker's memory peaked at 985Mi of 1536Mi with no OOM kill, and it was throttled in 33% of CPU periods since its start at 14:15.
- Not yet observed: a pass reviewing an Agent with activity on staging.

### 2026-12-16 — AF-575 — the activity review as a job

- Delivered: `activity-review` is the eighteenth job in the registry, every 15 minutes on minutes 1, 16, 31 and 46, killed at 14 minutes, no retries. Its Deployment, liveness probe, heartbeat file and `activityReview.resources` / `heartbeatMaxAgeSeconds` values are removed; `activityReview.enabled` is now the job's switch. Locally `make jobs-up` stops the `activity-review` loop service with the others.
- Changed: the review ran every minute as a loop and now runs every 15 minutes, decided by the maintainer on 2026-12-16. A pass skips Agents that stored nothing in the last hour, and gives a busy Agent further turns in the same pass instead of leaving the rest to the next one ([activity review](../anomaly-detection.md#activity-review)).
- Changed: no minute starts more than four jobs, as before. The worker's memory limit goes from 1Gi to 1536Mi; its CPU is unchanged. The Deployment that is gone had 500m / 384Mi limits and a 50m / 192Mi request.
- Measured on staging before the change (2026-12-16, read from the pods' cgroup files): the worker at rest held 136Mi and peaked at 981Mi of 1Gi with four passes running, about 211Mi a pass, with no OOM kill yet; in a minute that started four, each pass took 16 to 17 seconds. The review loop held 215Mi and an idle pass over 26 Agents took 0.6 seconds.
- Not yet observed: how long a pass with decisions to make takes in a cluster.
- Follow-up: the worker allows eight passes at once (`WORKER_SLOTS`), more than its memory limit holds if long passes pile up; nothing ties the two together.

### 2026-12-16 — production, and the CronJobs removed

- Delivered: production runs every job on the engine. One hour after its deploy: 181 runs across 15 of the 16 jobs then registered, none failed, the two hourly jobs included; `agent-autostop` (daily) had not come due. The 17 CronJob templates (`agent-health-check` joined on 2026-12-16), the `jobsWorker.jobs` value, the `JOBS_ON_ENGINE` setting, the `jobs.resources` value and the twelve schedule values only the templates read are removed.
- Changed: the worker Deployment always exists and runs every job whose chart switch is on. The chart checks (`api/scripts/check_*_charts.py`) assert on the worker instead of the CronJobs. The registry tests no longer compare against templates; they hold the registry to the chart's switches, to at most four jobs starting in one minute, and to the restore point jobs' time limits.
- Lost with the CronJobs: per-job least privilege. `memory-purge` ran with three variables and no service account token, and `artifact-purge` with no token; both now run in the worker, which holds the API's environment, kubeconfig and the Hindsight key.
- Seen in production: for the first hour PgBouncer logged `got packet 'A' from server when not linked` about once a second for one `hatchet` connection, then stopped. Runs were unaffected. The cause is not confirmed.

### 2026-12-15 — engine release and jobs worker for clusters

- Delivered: a `hatchet` chart (the engine, its config volume, a hook that creates its role and database on `postgres-app`, and a hook that keeps a worker token in a Secret), with its queries going through the application's PgBouncer, installed by every deploy, with passwords the chart makes and keeps; a `jobs` worker Deployment in the API chart that exists while `jobsWorker.jobs` names a job; every CronJob template now gives way when its job is named there.
- Changed: every job runs on the engine in every environment; the optional `JOBS_ON_ENGINE` variable (`STAGING_JOBS_ON_ENGINE` on staging, `JOBS_ON_ENGINE` in `.env.deploy`) narrows that. PgBouncer checks roles it has no password for against PostgreSQL (`auth_user`), and `pgbouncer-app` has a 15-connection `hatchet` pool. `postgres-app` allows 150 connections, which restarts PostgreSQL once on the next deploy.
- Fixed after the first staging deploy (2026-12-15): the database setup hook connected once, in the first second of its pod's life, and was refused although PostgreSQL was up, which failed the deploy before the API release; it now waits up to two minutes for the server.
- Worker CPU limit raised from one core to two (2026-12-16): on staging every run completed, but passes that cost 6.6 CPU-seconds took about 20 seconds because overlapping passes shared one core, against a 55-second limit on `workflow-maintenance`.
- Follow-up: the Jobs page and its engine-neutral interface; the `activity-review` Deployment as a one-minute job; a hostname for the engine's dashboard (it cannot share a host whose `/api` belongs to AgentBarn); removing the CronJob templates, loop services and each module's `--watch` loop once every job has moved; an alert when the worker is down or a job has not run.
