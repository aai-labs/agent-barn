import { ExternalLink } from "lucide-react";

import type { CronJob, ScheduledBackups, SourceState, StorageRefusal } from "../schemas";
import { formatAge, type Tone } from "../utils";
import { AgentLabel, EmptyRow, ExpandableList, Section, StatusDot } from "./section";

const STATE_TONE: Record<CronJob["state"], Tone> = { failing: "err", stalled: "warn", ok: "ok", suspended: "muted" };

const STATE_TEXT: Record<CronJob["state"], string> = {
  failing: "Last run failed",
  stalled: "No successful run in over a day",
  ok: "Working",
  suspended: "Switched off",
};

function lastWorked(cron: CronJob): string {
  if (cron.lastSuccessfulAt) return `last succeeded ${formatAge(cron.lastSuccessfulAt)}`;
  return "has never succeeded";
}

/** Why restore point storage would refuse an agent's next backup, as the capacity check decides it now. */
const REFUSAL_TEXT: Record<StorageRefusal, string> = {
  agent_full: "its restore points are at their storage limit",
  garage_full: "Garage is low on free space",
  unavailable: "Garage can't be reached",
  not_configured: "Garage is not set up",
};

function every(minutes: number): string {
  if (minutes % 60 === 0) {
    const hours = minutes / 60;
    return `Every ${hours === 1 ? "hour" : `${hours} hours`}`;
  }
  return `Every ${minutes} minutes`;
}

/** How many agents are affected, so a failure across the platform reads as one, not as a long list. */
function backupsSummary(backups: ScheduledBackups): string {
  const { failedTotal, overdueTotal, runningAgents, failureWindowHours } = backups;
  const overdue = overdueTotal === 1 ? "1 more is overdue" : `${overdueTotal} more are overdue`;
  const refused =
    backups.storageRefusedTotal > 0 ? ` · ${backups.storageRefusedTotal} held up by restore point storage` : "";
  if (failedTotal === 0) {
    return `${overdueTotal} of ${runningAgents} running agents ${overdueTotal === 1 ? "is" : "are"} overdue for a backup${refused}`;
  }
  const failed = `${failedTotal} of ${runningAgents} running agents failed a backup in the last ${failureWindowHours} hours`;
  return overdueTotal === 0 ? failed : `${failed} · ${overdue}${refused}`;
}

/** Running agents whose scheduled backups fail or have stopped, the worst named. From the platform's own records. */
function BackupsList({ backups }: { backups: ScheduledBackups }) {
  if (!backups.enabled) {
    return <EmptyRow>Scheduled backups are switched off.</EmptyRow>;
  }
  const { failed, overdue, failureWindowHours } = backups;
  return (
    <>
      <p className="m-0 mb-2 text-[12.5px]" style={{ color: "var(--ink-4)" }}>
        {every(backups.intervalMinutes)} for each running agent.
      </p>
      {failed.length === 0 && overdue.length === 0 ? (
        <EmptyRow>Every running agent has a recent backup.</EmptyRow>
      ) : (
        <ExpandableList
          total={backups.failedTotal + backups.overdueTotal}
          summary={<span data-testid="backups-summary">{backupsSummary(backups)}</span>}
        >
          {failed.map((row) => (
            <li key={`failed-${row.agent.agentId}`} className="px-4 py-2.5 text-[13px]" data-testid="backup-failed">
              <span className="flex items-center gap-2">
                <StatusDot tone="err" label="failing" />
                <AgentLabel agent={row.agent} />
              </span>
              <p className="m-0 mt-1" style={{ color: "var(--ink-3)" }}>
                {row.failures} failed in the last {failureWindowHours} hours · latest {formatAge(row.lastFailedAt)}
              </p>
            </li>
          ))}
          {overdue.map((row) => (
            <li key={`overdue-${row.agent.agentId}`} className="px-4 py-2.5 text-[13px]" data-testid="backup-overdue">
              <span className="flex items-center gap-2">
                <StatusDot tone="warn" label="overdue" />
                <AgentLabel agent={row.agent} />
              </span>
              <p className="m-0 mt-1" style={{ color: "var(--ink-3)" }}>
                Overdue · {row.lastBackupAt ? `last backed up ${formatAge(row.lastBackupAt)}` : "never backed up"}
                {row.storageRefusal && (
                  <span data-testid="backup-storage-refusal">
                    {" "}
                    · held up: {REFUSAL_TEXT[row.storageRefusal]}
                  </span>
                )}
              </p>
            </li>
          ))}
        </ExpandableList>
      )}
    </>
  );
}

/** The platform's scheduled jobs, the ones that stopped working first, then the agents' scheduled backups. */
export function ScheduledPanel({
  cronJobs,
  backups,
  state,
  runsState,
  jobEngineDashboardUrl,
}: {
  cronJobs: CronJob[];
  backups: ScheduledBackups;
  state: SourceState | undefined;
  /** Whether each job's runs could be read; without them a failing job only shows once it stalls. */
  runsState: SourceState | undefined;
  /** The platform's own jobs run on the job engine, not as CronJobs, so their runs are in its dashboard. */
  jobEngineDashboardUrl: string | null;
}) {
  return (
    <Section
      title="Scheduled jobs"
      testId="environment-scheduled"
      description="Kubernetes CronJobs in the namespace, and the agents' scheduled backups."
      actions={
        jobEngineDashboardUrl && (
          <a
            className="af-btn af-btn-sm inline-flex items-center gap-1.5"
            href={jobEngineDashboardUrl}
            target="_blank"
            rel="noopener noreferrer"
            data-testid="environment-job-engine-link"
          >
            Job engine dashboard <ExternalLink size={13} aria-hidden />
            <span className="sr-only">(opens in a new tab)</span>
          </a>
        )
      }
    >
      {cronJobs.length === 0 ? (
        <EmptyRow state={state}>
          <span data-testid="scheduled-on-job-engine">
            The platform&apos;s jobs run on the job engine, not as Kubernetes CronJobs, so they are not listed here.{" "}
            {jobEngineDashboardUrl
              ? "Their runs are in the job engine dashboard."
              : "Their runs are in the job engine's dashboard, which has no address in this environment."}
          </span>
        </EmptyRow>
      ) : (
        <ul className="af-card m-0 list-none divide-y p-0">
          {cronJobs.map((cron) => (
            <li
              key={cron.name}
              className="px-4 py-2.5 text-[13px]"
              data-testid={`cron-job-${cron.name}`}
              data-state={cron.state}
            >
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                <span className="flex min-w-0 max-w-full items-center gap-2">
                  <StatusDot tone={STATE_TONE[cron.state]} label={cron.state} />
                  <span className="min-w-0 truncate font-medium" style={{ color: "var(--ink)" }}>
                    {cron.name}
                  </span>
                </span>
                {cron.schedule && (
                  <span className="hidden font-mono text-[12px] sm:inline" style={{ color: "var(--ink-4)" }}>
                    {cron.schedule}
                  </span>
                )}
                {cron.running && (
                  <span className="ml-auto text-[12px]" style={{ color: "var(--ink-3)" }}>
                    Running now
                  </span>
                )}
              </div>
              <p className="m-0 mt-1" style={{ color: "var(--ink-3)" }}>
                {STATE_TEXT[cron.state]} · {lastWorked(cron)}
                {cron.lastFailedAt && cron.state !== "failing" ? ` · last failed ${formatAge(cron.lastFailedAt)}` : ""}
              </p>
            </li>
          ))}
        </ul>
      )}
      {cronJobs.length > 0 && runsState && runsState !== "available" && (
        <p className="m-0 mt-2 text-[12px]" style={{ color: "var(--ink-4)" }}>
          Whether each job&apos;s latest run worked could not be read, so a failing job shows only once it has not
          worked for a day.
        </p>
      )}

      <div data-testid="environment-backups">
        <h3 className="mb-2 mt-4 text-[13px] font-semibold" style={{ color: "var(--ink-2)" }}>
          Agent backups
        </h3>
        <BackupsList backups={backups} />
      </div>
    </Section>
  );
}
