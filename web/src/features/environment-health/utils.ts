import { formatBytes, formatCores } from "@/features/resource-usage/format";

import type {
  CapacityLevel,
  CapacityLine,
  EnvironmentSource,
  HealthLevel,
  HealthSection,
  NotMeasuredReason,
  SourceState,
  VolumeGroup,
  VolumeUsageLevel,
} from "./schemas";

export const environmentHealthKey = {
  /** Platform data: no Organization's cache is its, so it is not under any Organization key. */
  all: ["platform", "environment-health"] as const,
  section: (section: HealthPart) => ["platform", "environment-health", section] as const,
};

/** The cluster changes faster than usage figures do, but a minute is enough for a status page. */
export const ENVIRONMENT_HEALTH_REFETCH_MS = 60_000;

export const SECTION_LABELS: Record<HealthSection, string> = {
  agents: "Agents",
  workloads: "Workloads",
  storage: "Storage",
};

/** What one request of the page answers: the overview, its level, or one of the other parts. */
export type HealthPart = HealthSection | "overview" | "status";

export const ENVIRONMENT_HEALTH_PATH = "/dashboard/platform/environment-health";

/** Each section's own page. */
export const HEALTH_SECTION_PATHS = {
  agents: "/dashboard/platform/environment-health/agents",
  workloads: "/dashboard/platform/environment-health/workloads",
  storage: "/dashboard/platform/environment-health/storage",
} as const satisfies Record<HealthSection, string>;

export const SOURCE_LABELS: Record<EnvironmentSource, string> = {
  pods: "Pods",
  deployments: "Deployments",
  stateful_sets: "StatefulSets",
  replica_sets: "ReplicaSets",
  volume_claims: "Volume claims",
  services: "Services",
  cron_jobs: "Scheduled jobs",
  jobs: "Job runs",
  resource_quotas: "Resource quota",
  events: "Events",
  prometheus: "Monitoring",
  // Without it, Agent volumes are still measured from inside each Agent; platform ones are not.
  kubelet: "Platform volume usage",
  garage: "Garage",
};

/** Why a source is missing, in the words an administrator would act on. */
export const SOURCE_STATE_TEXT: Record<Exclude<SourceState, "available">, string> = {
  forbidden: "not permitted for the service account",
  unavailable: "could not be read",
  not_configured: "not set up in this environment",
};

/** Why a volume shows no figure, rather than a number that would mislead. */
const NOT_MEASURED_TEXT: Record<NotMeasuredReason, string> = {
  not_mounted: "nothing running uses it",
  size_not_enforced: "this storage doesn't enforce volume sizes",
  no_reading: "no reading yet",
};

/** Why nothing running uses a volume, by what it belongs to; the others share the general reason. */
const NOT_MOUNTED_TEXT: Partial<Record<VolumeGroup, string>> = {
  stopped_agents: "the agent is stopped",
  restore_points: "a restore point is read only when it's restored",
  orphaned: "its agent no longer exists",
};

export function notMeasuredText(reason: NotMeasuredReason | null, group: VolumeGroup): string {
  if (reason === "not_mounted") return NOT_MOUNTED_TEXT[group] ?? NOT_MEASURED_TEXT.not_mounted;
  return NOT_MEASURED_TEXT[reason ?? "no_reading"];
}

export function volumeUsageTone(level: VolumeUsageLevel): Tone {
  if (level === "critical") return "err";
  if (level === "warning") return "warn";
  if (level === "ok") return "ok";
  return "muted";
}

export const VOLUME_GROUP_LABELS: Record<VolumeGroup, string> = {
  infrastructure: "Platform services",
  active_agents: "Running agents",
  stopped_agents: "Stopped agents",
  restore_points: "Restore points",
  orphaned: "Orphaned",
};

export type Tone = "ok" | "warn" | "err" | "muted";

export const TONE_COLOR: Record<Tone, string> = {
  ok: "var(--ok)",
  warn: "var(--warn)",
  err: "var(--err)",
  muted: "var(--ink-4)",
};

export function healthTone(level: HealthLevel): Tone {
  if (level === "critical") return "err";
  if (level === "warning") return "warn";
  if (level === "ok") return "ok";
  return "muted";
}

export function capacityTone(level: CapacityLevel): Tone {
  if (level === "critical" || level === "ceiling_out_of_date") return "err";
  if (level === "warning") return "warn";
  if (level === "ok") return "ok";
  return "muted";
}

/** A quota figure in the unit its line counts in. */
export function formatQuantity(value: number, unit: CapacityLine["unit"]): string {
  if (unit === "bytes") return formatBytes(value);
  if (unit === "cores") return `${formatCores(value)} cores`;
  return String(Math.round(value));
}

/** "just now", "5 min ago", "3 h ago", or the date once it is more than a day old. */
export function formatAgo(iso: string | null, now: Date = new Date()): string {
  if (!iso) return "—";
  const seconds = Math.max(0, (now.getTime() - new Date(iso).getTime()) / 1000);
  if (seconds < 60) return "just now";
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min ago`;
  if (seconds < 86_400) return `${Math.floor(seconds / 3600)} h ago`;
  return new Date(iso).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

/** The short form of a commit, as Git prints it. */
export function shortSha(sha: string): string {
  return sha.slice(0, 7);
}

/** How long ago, in days once it is a day or more, so a stale deploy reads as stale. */
export function formatAge(iso: string, now: Date = new Date()): string {
  const days = Math.floor((now.getTime() - new Date(iso).getTime()) / 86_400_000);
  if (days < 1) return formatAgo(iso, now);
  return `${days} ${days === 1 ? "day" : "days"} ago`;
}

export function formatTime(iso: string): string {
  return new Date(iso).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
}
