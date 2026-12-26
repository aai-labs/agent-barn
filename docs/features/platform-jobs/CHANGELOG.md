# Platform jobs on a job engine — change log

Status: Active
Epic: [AF-573](https://aai-labs.atlassian.net/browse/AF-573)
Related context: [ADR: run the platform's periodic jobs on a Hatchet engine](../../adr/2026-12-15-hatchet-runs-platform-jobs.md), [service deployment](../../architecture/runtime-and-deployment.md#service-deployment), [operations: job engine](../../guidelines/operations.md#job-engine)

## Current state

- Delivered: the engine-neutral job registry and worker (`api/jobs_app.py`), the child-process runner and engine seam (`api/core/jobs.py`), its one Hatchet adapter (`api/infrastructure/hatchet.py`), a local engine and worker that `./run.sh` starts (`make jobs-up`), and in clusters the `hatchet` release and the jobs worker, which run every periodic job, the activity review included. The engine's dashboard has its own host on staging and production, and on the public instance when `PUBLIC_HATCHET_HOST` is set, linked from Platform → Environment health. Alertmanager says when the engine or the worker is down or no job succeeds (`agent-barn.jobs`). The chart has no CronJobs and no way back to them. The registry is the only place a schedule, time limit or retry count is set.
- In production since 2026-12-16, and on the public instance and gggroup since v0.31.1 (2026-12-20). Locally, too, only the engine runs the jobs: there are no Compose loop services and no `--watch` loops.
- Next: nothing scheduled; the follow-ups below.
- Blockers: none. Decided by the maintainer on 2026-12-16: one worker, not two split by privilege; and the CronJob templates and `JOBS_ON_ENGINE` removed the day production moved.
- Follow-up: an alert for one job failing while the others succeed; an engine-neutral interface for the Jobs page to list, pause, run and cancel, and the platform Jobs page; restricting who can reach the engine dashboards (an IP allowlist or the platform's own sign-in in front, through the chart's `ingress.annotations`); the environment health page's scheduled jobs section, which no longer shows the platform's jobs; dropping the removal of retired loop containers from `docker/hatchet/jobs-up.sh` once no local stack predates it.

### 2026-12-26 — AF-572 — alerts when the engine or the worker stops

- Added: the engine serves its own Prometheus metrics (`SERVER_PROMETHEUS_ENABLED`, pod port `metrics`, 9090; no Service port, no Ingress), the monitoring chart scrapes them as the `hatchet` job, and three critical alerts read them, each after five minutes: `JobEngineDown`, `JobsWorkerDown` (the engine is up and no worker named `jobs` holds slots) and `NoJobSucceeding` (a worker is connected and no run succeeded in 15 minutes). They take Alertmanager's default route to Slack, repeating every 4 hours.
- Chosen over watching the two pods with kube-state-metrics: a worker whose pod is Running but whose token the engine refuses, or whose passes all fail, runs no job either, and only the engine can say so.
- Measured on a throwaway engine from the pinned image (2026-12-26): `/metrics` on 9090 answered without a sign-in with every counter at 0 from the start; four passing and four failing runs showed as `hatchet_succeeded_tasks_total 4` and `hatchet_failed_tasks_total 4`; a connected worker showed as `hatchet_tenant_worker_slots{worker_name="jobs"} 8`, and that series was gone within 5 seconds of killing the worker.
- Accepted: the metrics need no sign-in, so anything in the namespace network, Agent pods included, can read run counts, the worker's name and the tenant ID.
- Not yet observed: the Prometheus server in a cluster scraping the pod, and an alert reaching Slack.

### 2026-12-21 — a dashboard host for the public instance

- Added: `deploy-public.yml` passes the optional `PUBLIC_HATCHET_HOST` variable to Helmfile as `HATCHET_HOST`; unset renders as before. The intended value is `jobs-cloud.agentbarn.dev`, a Cloudflare-proxied record. A proxied host must sit one level under `agentbarn.dev`: Cloudflare's edge certificate does not cover a deeper name, and `hatchet.cloud.agentbarn.dev` under the proxied `*.cloud` wildcard failed its TLS handshake at the edge. The certificate behind the proxy still comes from `letsencrypt-http01`, whose challenge path Cloudflare passes through to the cluster.
- Not yet observed: the public instance on a host. Its first deploy with one re-mints the worker token and rolls the jobs worker, as on staging.

### 2026-12-16 — AF-577 — local jobs on the engine only

- Removed: the ten Compose loop services that ran jobs locally (`workflow-maintenance`, `cost-sync`, `anomaly-checks`, `activity-review`, `tier-sweep`, `agent-autostop`, `restore-point-scheduler`, `restore-point-reconciler`, `budget-snapshots`, `artifact-purge`) and every job module's `--watch` / `--interval` loop, which only they used. Each job's `main()` is one pass.
- Changed: `./run.sh` starts the engine and the jobs worker as its last step (`docker/hatchet/jobs-up.sh`, still `make jobs-up` on its own), so locally all eighteen jobs run on the registry's schedules, as in a cluster. Two differences from before: `agent-autostop` now runs locally (daily; it stops a development Agent unused for the idle window, seven days by default), and artifact request recovery runs every ten minutes instead of every ten seconds. `JOBS_ENABLED` in `.env` narrows the jobs.
- Changed: `jobs-up.sh` removes the containers of the retired loop services from a stack started before this, so no job runs twice. The Garage credential test now holds the management credentials to the API and the jobs worker.
- Observed on staging after #543 (2026-12-16): the review Deployment is gone and the jobs worker ran the job at 14:16 and 14:31, each pass about 10 seconds, `Reviewed 0 agents in 13 organizations, 0 failed`; no Agent had stored activity since 12:31. The worker's memory peaked at 985Mi of 1536Mi with no OOM kill, and it was throttled in 33% of CPU periods since its start at 14:15.
- Not yet observed: a full `./run.sh` from a clean checkout with this change, and a review pass with activity on staging.

### 2026-12-16 — a hostname for the engine's dashboard (AF-572)

- Added: an optional `ingress.host` on the `hatchet` chart, from `HATCHET_HOST`, which `deploy.yml`'s `resolve-env` job sets per environment (no GitHub variable). Set, the release adds an Ingress for the whole host with a `letsencrypt-http01` certificate and derives the engine's `SERVER_URL`, cookie domain and secure cookie from it. Unset renders exactly as before. Staging gets `hatchet.agent-farm-staging.k8s.aai-labs.com` and production `hatchet.agentbarn.k8s.aai-labs.com` (decided by the maintainer on 2026-12-16), each named after the environment's API host; the public deploy passes none. Each dashboard is reachable from the internet behind the administrator password alone; an optional `ingress.annotations` value is the hook for restricting it later.
- Added: on a host, the engine refuses password changes from the dashboard (`SERVER_ALLOW_CHANGE_PASSWORD=false`), since the token hook signs in with the password in the Secret; and `make check-hatchet` renders the chart both ways in CI and holds the API's dashboard link to the engine's `SERVER_URL`.
- Added: a **Job engine dashboard** button in the Scheduled jobs section of Platform → Environment health that opens the dashboard in a new tab. The environment health response carries `job_engine_dashboard_url` (the API's `JOB_ENGINE_DASHBOARD_URL`, built by Helmfile from the host) and the button shows only when it is set.
- Found while checking Hatchet's source: the engine refuses tokens whose `server_url` claim differs from its current `SERVER_URL`, so turning the host on, changing it or clearing it invalidates the worker token. The token hook already re-mints on refusal, and the same deploy rolls the worker onto the new token: the host is in the API Secret too (the link above), so the worker's `checksum/secret` changes with it, even on a re-run of the same commit. On k3d, turning the host on and off again each re-minted the token, and a worker on the new token registered and ran a task.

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
