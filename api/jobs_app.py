"""The platform's periodic jobs, and the worker process that runs them on a job engine.

A job engine owns schedules, run history, retries, pause and cancel; this process starts
each pass it hands out as a child process (`api/core/jobs.py`). Started as
`python -c "from api.jobs_app import main; main()"`.

Nothing here knows which engine that is: it sits behind `JobEngine`, and its only
implementation is `api/infrastructure/hatchet.py`. Replacing the engine is a new
implementation of that Protocol and one line in `main`.

This registry owns each job's schedule (cron, UTC), time limit and retries. A job is one
module whose `main()` is one pass. In a cluster the chart tells the worker which jobs are
switched on (`JOBS_ENABLED`). See `docs/adr/2026-12-15-hatchet-runs-platform-jobs.md`.
"""

import logging
import os

from api.core.jobs import Job, JobEngine

# What the jobs had as CronJobs: Kubernetes' default `backoffLimit`.
RETRIES = 6

JOBS = (
    # A pass stops going back to busy Agents after eight minutes (`REVIEW_PASS_BUDGET`), so
    # this limit is for one that hangs. A killed pass keeps every turn it recorded. No
    # retries: a failed pass would only review again what the next one will.
    Job("activity-review", "1-59/15 * * * *", 840, "api.domains.anomalies.reviews", 0),
    Job("agent-autostop", "2 3 * * *", 3600, "api.domains.agents.idle_autostop", RETRIES),
    Job("agent-health-check", "* * * * *", 55, "api.domains.agents.health_check", RETRIES),
    # Not retried: a failed pass, or a cleanup stopped by an error, is taken up by the next day's.
    Job("agent-leftover-report", "37 4 * * *", 900, "api.domains.agents.leftover_report", 0),
    Job("analytics-message-counts", "15 * * * *", 3300, "api.domains.analytics.message_counts", RETRIES),
    Job("anomaly-checks", "11-59/15 * * * *", 840, "api.domains.anomalies.checks", RETRIES),
    Job("artifact-purge", "4-59/10 * * * *", 600, "api.domains.artifacts.maintenance", RETRIES),
    Job("cost-sync", "6-59/15 * * * *", 840, "api.domains.costs.sync", RETRIES),
    Job("event-delivery-reconciliation", "*/5 * * * *", 280, "api.domains.events.reconciliation", RETRIES),
    Job("llm-budget-alerts", "3-59/5 * * * *", 280, "api.domains.organizations.llm_budget_alerts", RETRIES),
    Job(
        "llm-budget-reconciliation",
        "12-59/15 * * * *",
        840,
        "api.domains.organizations.llm_budget_reconciliation",
        RETRIES,
    ),
    Job("memory-purge", "1-59/5 * * * *", 280, "api.domains.agent_memory.purge", RETRIES),
    Job("oauth-purge", "47 * * * *", 280, "api.domains.connected_apps.purge", RETRIES),
    Job("restore-point-reconciliation", "9-59/10 * * * *", 540, "api.domains.restore_points.reconciliation", RETRIES),
    Job("restore-point-schedule", "2-59/5 * * * *", 280, "api.domains.restore_points.scheduling", RETRIES),
    # Room for one move's worst case at the chart's restore point timeouts: a 1800 s backup,
    # a failed 2700 s restore, the 2700 s recovery, then the start.
    Job("storage-move-resume", "3-59/5 * * * *", 9000, "api.domains.agents.storage_move_resume", 0),
    Job("tier-sweep", "4-59/5 * * * *", 280, "api.domains.subscriptions.sweep", RETRIES),
    Job("volume-alerts", "0-59/10 * * * *", 300, "api.domains.agents.volume_alerts", 0),
    Job("workflow-maintenance", "* * * * *", 55, "api.domains.workflows.maintenance", RETRIES),
)


def enabled_jobs(setting: str | None, jobs: tuple[Job, ...] = JOBS) -> tuple[Job, ...]:
    """The jobs this worker runs. `JOBS_ENABLED` names them (comma-separated): in a cluster,
    the jobs whose chart switch is on. Unset or empty means all of them."""
    names = {name.strip() for name in (setting or "").split(",") if name.strip()}
    if not names:
        return jobs
    unknown = names - {job.name for job in jobs}
    if unknown:
        raise ValueError(f"JOBS_ENABLED names unknown jobs: {sorted(unknown)}")
    return tuple(job for job in jobs if job.name in names)


def main() -> None:
    from api.infrastructure.hatchet import HatchetJobEngine

    logging.basicConfig(level=logging.INFO)
    engine: JobEngine = HatchetJobEngine()
    engine.serve(enabled_jobs(os.environ.get("JOBS_ENABLED")))
