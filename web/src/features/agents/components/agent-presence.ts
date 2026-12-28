import { formatDistanceToNowStrict } from "date-fns";

import type { AgentHealth, AgentSummary } from "../schemas";
import { canAgent, isQuiet, isRecent } from "../utils";

export type PresenceLabel = "Needs attention" | "Idle" | "Running" | "Initializing" | "Working" | "Disconnected";

export type Presence = { label: PresenceLabel; dot: string; badge: { bg: string; fg: string }; pulse?: boolean };

/** Mirrors StatusLine's states as an avatar dot plus a badge; the Team page's cards, rows and status filter share it. */
export function presenceOf(
  status: AgentSummary["status"],
  health: AgentHealth | null | undefined,
  hasActivityPermission: boolean,
): Presence {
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
    return {
      label: "Working",
      dot: "var(--ok)",
      badge: { bg: "color-mix(in srgb, var(--ok) 7%, var(--bg-elev))", fg: "var(--ok)" },
    };
  }
  return { label: "Disconnected", dot: "var(--warn)", badge: { bg: "var(--warn-soft)", fg: "var(--warn)" } };
}

export type LastActive = {
  /** Whether the viewer may read the Agent's activity and the API reported it. */
  readable: boolean;
  at: Date | null;
  label: string;
  color: string;
};

/**
 * When the Agent last did anything (any message or model call, so one working only on
 * schedules or webhooks is not read as dormant), as the Team page's cards and rows show it:
 * warn when silent for two weeks or never active, ink when active in the past day.
 */
export function lastActiveOf(agent: Pick<AgentSummary, "allowedActions" | "lastActivityAt">): LastActive {
  const readable = canAgent(agent, "activity.read") && agent.lastActivityAt !== undefined;
  const at = agent.lastActivityAt ? new Date(agent.lastActivityAt) : null;
  let color = "var(--ink-3)";
  if (readable && (!at || isQuiet(agent.lastActivityAt))) color = "var(--warn)";
  else if (isRecent(agent.lastActivityAt)) color = "var(--ink)";
  const label = !readable
    ? "Not available"
    : at
      ? formatDistanceToNowStrict(at, { addSuffix: true })
      : "No activity yet";
  return { readable, at, label, color };
}
