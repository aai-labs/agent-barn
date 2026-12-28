import type { BadgeVariant } from "@/components/badge";

import type { ActivityKind, AnomalyCategory, AnomalySeverity, AnomalySignal, RateSignal, Sensitivity } from "./schemas";

export const anomaliesKey = {
  all: ["anomalies"] as const,
  platform: () => ["platform-anomaly-settings"] as const,
  detection: (organizationId: string) => ["anomalies", "detection", organizationId] as const,
  agent: (organizationId: string, agentId: string) => ["anomalies", "agent", organizationId, agentId] as const,
  list: (organizationId: string, agentId: string, statuses: readonly string[] = []) =>
    ["anomalies", "agent", organizationId, agentId, "list", statuses] as const,
  normal: (organizationId: string, agentId: string) =>
    ["anomalies", "agent", organizationId, agentId, "normal"] as const,
  activity: (organizationId: string, agentId: string, anomalyId: string) =>
    ["anomalies", "agent", organizationId, agentId, "activity", anomalyId] as const,
  organization: (organizationId: string, filters: object) =>
    ["anomalies", "organization", organizationId, filters] as const,
};

/** The status choices on the Organization page and an Agent's tab, and the review statuses each one lists. */
export const REVIEW_FILTERS = {
  unresolved: { label: "Needs review", statuses: ["NEW", "ACKNOWLEDGED"] },
  resolved: { label: "Resolved", statuses: ["RESOLVED"] },
} as const;
export type ReviewFilter = keyof typeof REVIEW_FILTERS;

/** How the status filter is kept in the address: no value is what needs review, "all" is every status. */
export const REVIEW_PARAM_CHOICES = ["resolved", "all"] as const;
export type ReviewParam = (typeof REVIEW_PARAM_CHOICES)[number];

export function reviewFromParam(param: ReviewParam | null | undefined): ReviewFilter | null {
  return param === "all" ? null : (param ?? "unresolved");
}

export function paramFromReview(review: string | null): ReviewParam | undefined {
  return review === null ? "all" : review === "resolved" ? "resolved" : undefined;
}

/** Agents need activity on this many different days before anything is flagged. */
export const MIN_ACTIVE_DAYS = 3;
export const BASELINE_DAYS = 14;

export const SIGNAL_LABELS: Record<AnomalySignal, string> = {
  LLM_TOKENS_PER_HOUR: "Model tokens per hour",
  LLM_CALLS_PER_HOUR: "Model calls per hour",
  TOOL_CALLS_PER_HOUR: "Tool calls per hour",
  TOOL_ERROR_RATE: "Failed tool calls",
  LLM_ERROR_RATE: "Failed model calls",
  WRITES_PER_HOUR: "Changes and deletions per hour",
  LLM_TOKENS_CAP: "Over the hourly token cap",
  LLM_CALLS_CAP: "Over the hourly model call cap",
  NEW_TOOL: "New tool",
  NEW_INTEGRATION: "New integration",
  NEW_INTEGRATION_ACTION: "New action on an integration",
  NEW_DESTINATION: "New destination",
  RISKY_ACTIVITY: "Risky activity",
};

/** Risky activity is named by what it was. */
export const ACTIVITY_LABELS: Record<ActivityKind, string> = {
  TOOL_CALL: "Risky tool call",
  INBOUND_MESSAGE: "Concerning message received",
  OUTBOUND_MESSAGE: "Concerning message sent",
};

export const CATEGORY_LABELS: Record<AnomalyCategory, string> = {
  RUNAWAY_LOOP: "Runaway loop",
  FAILING_DEPENDENCY: "Something it relies on is failing",
  MORE_WORK: "More work than usual",
  NEW_CAPABILITY: "Expected new use",
  RISKY_ACTION: "Risky action",
  DATA_LEAK: "Data leak",
  PROMPT_INJECTION: "Prompt injection",
  ORDINARY_WORK: "Ordinary work",
  OTHER: "Other",
};

export const SEVERITY_LABELS: Record<AnomalySeverity, string> = {
  LOW: "Low severity",
  MEDIUM: "Medium severity",
  HIGH: "High severity",
  CRITICAL: "Critical severity",
};

export const SEVERITY_BADGES: Record<AnomalySeverity, BadgeVariant> = {
  LOW: "neutral",
  MEDIUM: "warn",
  HIGH: "danger",
  CRITICAL: "danger",
};

/** Below this, a flagged item is more likely noise than something to look at. */
const LIKELY_UNUSUAL = 0.5;

export function isProbablyFine(unusualProbability: number | null): boolean {
  return unusualProbability !== null && unusualProbability < LIKELY_UNUSUAL;
}

export const SENSITIVITY_LABELS: Record<Sensitivity, string> = {
  LOW: "Low",
  NORMAL: "Normal",
  HIGH: "High",
};

export const SENSITIVITY_HINTS: Record<Sensitivity, string> = {
  LOW: "Flags only large jumps.",
  NORMAL: "Flags clear jumps from what is usual.",
  HIGH: "Flags smaller jumps too, so expect more to review.",
};

const FIRST_USE: ReadonlySet<AnomalySignal> = new Set([
  "NEW_TOOL",
  "NEW_INTEGRATION",
  "NEW_INTEGRATION_ACTION",
  "NEW_DESTINATION",
]);

export function isFirstUse(signal: AnomalySignal): boolean {
  return FIRST_USE.has(signal);
}

export function formatSignalValue(signal: AnomalySignal | RateSignal, value: number): string {
  if (signal === "TOOL_ERROR_RATE" || signal === "LLM_ERROR_RATE") return `${Math.round(value * 100)}%`;
  return Math.round(value).toLocaleString("en-US");
}

/** A positive whole number, empty for none, or an error to show next to the field. */
// The largest cap the server keeps.
const MAX_CAP = 2_147_483_647;

export function parseCap(value: string): { cap: number | null; error: string | null } {
  const trimmed = value.trim().replace(/,/g, "");
  if (trimmed === "") return { cap: null, error: null };
  if (!/^\d+$/.test(trimmed) || Number(trimmed) <= 0 || Number(trimmed) > MAX_CAP) {
    return {
      cap: null,
      error: `Enter a whole number from 1 to ${MAX_CAP.toLocaleString("en-US")}, or leave it empty for no cap.`,
    };
  }
  return { cap: Number(trimmed), error: null };
}
