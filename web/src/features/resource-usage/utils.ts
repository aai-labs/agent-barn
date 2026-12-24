import { agentsKey } from "@/features/agents/utils";

import type { ResourceUsageRange } from "./schemas";

/** Prometheus keeps 15 days, so the longest range is 14. */
export const RESOURCE_USAGE_RANGES: { value: ResourceUsageRange; label: string }[] = [
  { value: "1h", label: "Last hour" },
  { value: "6h", label: "Last 6 hours" },
  { value: "24h", label: "Last 24 hours" },
  { value: "7d", label: "Last 7 days" },
  { value: "14d", label: "Last 14 days" },
];

export const RESOURCE_USAGE_RANGE_VALUES = RESOURCE_USAGE_RANGES.map((range) => range.value);

export const DEFAULT_USAGE_RANGE: ResourceUsageRange = "24h";

/** The periods the agents overview can total spend over. */
export const OVERVIEW_PERIODS = [
  { value: "SEVEN_DAYS", label: "Last 7 days" },
  { value: "THIRTY_DAYS", label: "Last 30 days" },
  { value: "NINETY_DAYS", label: "Last 90 days" },
] as const;

export type OverviewPeriod = (typeof OVERVIEW_PERIODS)[number]["value"];
export const OVERVIEW_PERIOD_VALUES = OVERVIEW_PERIODS.map((period) => period.value);

export const DEFAULT_OVERVIEW_PERIOD: OverviewPeriod = "THIRTY_DAYS";

/** Prometheus keeps 15 days, so the longer periods stop at 14 and the panel's labels say so. */
const USAGE_RANGE_FOR_PERIOD: Record<OverviewPeriod, ResourceUsageRange> = {
  SEVEN_DAYS: "7d",
  THIRTY_DAYS: "14d",
  NINETY_DAYS: "14d",
};

/** The usage range an overview period is read over. */
export function usageRangeForPeriod(period: OverviewPeriod): ResourceUsageRange {
  return USAGE_RANGE_FOR_PERIOD[period];
}

/** Both figures move slowly; a minute matches how often Prometheus is worth asking. */
export const RESOURCE_USAGE_REFETCH_MS = 60_000;

/** How often the overview rereads its rows' health (one request for the whole table);
 *  less often than the Agent page, which watches one Agent. */
export const OVERVIEW_HEALTH_REFETCH_MS = 30_000;

/** A meter turns amber at this share of its limit, and red at the next. */
export const METER_WARN_RATIO = 0.75;
export const METER_CRITICAL_RATIO = 0.9;

/** Share of scheduling periods spent throttled above which the CPU limit is worth
 *  calling out. A quarter means the Agent waited for CPU one period in four. */
export const THROTTLING_WARN_RATIO = 0.25;

export type MeterTone = "ok" | "warn" | "err";

/** Value as a share of its limit, or null when either is unknown. Not clamped: the
 *  meter clamps what it draws, and the text should say what was measured. */
export function usageRatio(value: number | null, limit: number | null): number | null {
  if (value === null || limit === null || limit <= 0) return null;
  return value / limit;
}

export function meterTone(ratio: number | null): MeterTone {
  if (ratio !== null && ratio >= METER_CRITICAL_RATIO) return "err";
  if (ratio !== null && ratio >= METER_WARN_RATIO) return "warn";
  return "ok";
}

export type CapacityState = "unset" | "unknown" | "ok" | "warn" | "critical" | "over";

export interface CapacityStatus {
  state: CapacityState;
  /** Committed as a share of the limit; null while either is missing. Not clamped. */
  ratio: number | null;
}

/**
 * How close what the namespace commits is to the ceiling an administrator entered.
 *
 * Over the ceiling is its own state: the quota itself cannot be exceeded, so a figure past
 * it means the entered limit is out of date. Exactly at the ceiling is "critical".
 */
export function capacityStatus(committed: number | null, limit: number | null): CapacityStatus {
  if (limit === null || limit <= 0) return { state: "unset", ratio: null };
  if (committed === null) return { state: "unknown", ratio: null };
  const ratio = committed / limit;
  if (ratio > 1) return { state: "over", ratio };
  if (ratio >= METER_CRITICAL_RATIO) return { state: "critical", ratio };
  if (ratio >= METER_WARN_RATIO) return { state: "warn", ratio };
  return { state: "ok", ratio };
}

export const resourceUsageKey = {
  /** Under the Agent's own key, so anything that refreshes the Agent refreshes this. */
  agent: (agentId: string, range: ResourceUsageRange) =>
    [...agentsKey.detail(agentId), "resource-usage", range] as const,
  /**
   * Under the Agent lists, so starting, stopping or deleting one refreshes the overview.
   * Names the Organization, so one Organization's answer is never another's.
   */
  overview: (organizationId: string, period: string) =>
    agentsKey.list({ scope: { view: "overview" }, filters: { organizationId, period } }),
  /** Not under the Agent keys: it is Platform data, and no Organization's cache is its. */
  platform: (range: ResourceUsageRange, organizationId: string | null) =>
    ["platform", "resource-usage", range, organizationId] as const,
  /** Every Platform usage query, whatever its range or filter. */
  platformAll: ["platform", "resource-usage"] as const,
  /** One opened Heaviest agents row. */
  platformAgent: (agentId: string, range: ResourceUsageRange) =>
    ["platform", "resource-usage", "agent", agentId, range] as const,
};
