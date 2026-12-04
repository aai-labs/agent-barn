import type { ScheduledBackups, StorageRefusal } from "../schemas";
import { formatAge } from "../utils";
import { AgentLabel, EmptyRow, ExpandableList, Section, StatusDot } from "./section";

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
  if (failed.length === 0 && overdue.length === 0) {
    return <EmptyRow>Every running agent has a recent backup.</EmptyRow>;
  }
  return (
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
  );
}

export function BackupsPanel({ backups }: { backups: ScheduledBackups }) {
  return (
    <Section
      title="Agent backups"
      testId="environment-backups"
      description={backups.enabled && `${every(backups.intervalMinutes)} for each running agent.`}
    >
      <BackupsList backups={backups} />
    </Section>
  );
}
