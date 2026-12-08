import type { AgentHealth, AgentSummary } from "../schemas";

export type PresenceLabel = "Needs attention" | "Idle" | "Running" | "Initializing" | "Working" | "Disconnected";

export type Presence = { label: PresenceLabel; dot: string; badge: { bg: string; fg: string }; pulse?: boolean };

/** Mirrors StatusLine's states as an avatar dot plus a badge; the Team page's cards, rows and status filter share it. */
export function presenceOf(status: AgentSummary["status"], health: AgentHealth | null | undefined, hasActivityPermission: boolean): Presence {
  if (status === "ERROR" || health?.status === "crashed") {
    return { label: "Needs attention", dot: "var(--err)", badge: { bg: "var(--err-soft)", fg: "var(--err)" } };
  }
  if (status === "STOPPED") {
    return { label: "Idle", dot: "var(--ink-4)", badge: { bg: "var(--warn-soft)", fg: "var(--warn)" } };
  }
  if (!hasActivityPermission) {
    return { label: "Running", dot: "var(--ok)", badge: { bg: "var(--bg-soft)", fg: "var(--ink-3)" } };
  }
  if (!health || health.status === "starting" || health.status === "initializing") {
    return { label: "Initializing", dot: "var(--ok)", pulse: true, badge: { bg: "var(--ok-soft)", fg: "var(--ok)" } };
  }
  if (health.status === "ok") {
    return { label: "Working", dot: "var(--ok)", badge: { bg: "color-mix(in srgb, var(--ok) 7%, var(--bg-elev))", fg: "var(--ok)" } };
  }
  return { label: "Disconnected", dot: "var(--warn)", badge: { bg: "var(--warn-soft)", fg: "var(--warn)" } };
}
