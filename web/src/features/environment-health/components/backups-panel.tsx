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
  const { failedTotal, overdueTotal, storageRefusedTotal, runningAgents, failureWindowHours } = backups;
  if (failedTotal === 0 && overdueTotal === 0) {
    return `${storageRefusedTotal} of ${runningAgents} running agents ${storageRefusedTotal === 1 ? "has its" : "have their"} next backup held up by restore point storage`;
  }
  const overdue = overdueTotal === 1 ? "1 more is overdue" : `${overdueTotal} more are overdue`;
  const refused = storageRefusedTotal > 0 ? ` · ${storageRefusedTotal} held up by restore point storage` : "";
  if (failedTotal === 0) {
    return `${overdueTotal} of ${runningAgents} running agents ${overdueTotal === 1 ? "is" : "are"} overdue for a backup${refused}`;
  }
  const failed = `${failedTotal} of ${runningAgents} running agents failed a backup in the last ${failureWindowHours} hours`;
  return overdueTotal === 0 ? `${failed}${refused}` : `${failed} · ${overdue}${refused}`;
}

function HeldUp({ refusal }: { refusal: StorageRefusal | null }) {
  if (!refusal) return null;
  return <span data-testid="backup-storage-refusal"> · held up: {REFUSAL_TEXT[refusal]}</span>;
}

/**
 * Running agents whose scheduled backups fail, have stopped or are held up by storage, the worst
 * named. From the platform's own records.
 */
function BackupsList({ backups }: { backups: ScheduledBackups }) {
  if (!backups.enabled) {
    return <EmptyRow>Scheduled backups are switched off.</EmptyRow>;
  }
  const { failed, overdue, heldUp, failureWindowHours } = backups;
  if (failed.length === 0 && overdue.length === 0 && heldUp.length === 0) {
    return <EmptyRow>Every running agent has a recent backup.</EmptyRow>;
  }
  return (
    <ExpandableList
      total={backups.failedTotal + backups.overdueTotal + backups.heldUpTotal}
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
            <HeldUp refusal={row.storageRefusal} />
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
            <HeldUp refusal={row.storageRefusal} />
          </p>
        </li>
      ))}
      {heldUp.map((row) => (
        <li key={`held-up-${row.agent.agentId}`} className="px-4 py-2.5 text-[13px]" data-testid="backup-held-up">
          <span className="flex items-center gap-2">
            <StatusDot tone="warn" label="held up" />
            <AgentLabel agent={row.agent} />
          </span>
          <p className="m-0 mt-1" style={{ color: "var(--ink-3)" }}>
            Due · {row.lastBackupAt ? `last backed up ${formatAge(row.lastBackupAt)}` : "never backed up"}
            <HeldUp refusal={row.storageRefusal} />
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
