import { LayoutGrid, List } from "lucide-react";

import type { ViewOption } from "@/components/view-toggle";

import type { AgentHealth, AgentSummary } from "../schemas";
import { canAgent, channelLabel, currentModelOf, formatModelName, isQuiet } from "../utils";
import { presenceOf, type PresenceLabel } from "./agent-presence";

export type TeamView = "grid" | "list";
export const TEAM_VIEW_OPTIONS: ViewOption<TeamView>[] = [
  { view: "grid", label: "Grid", icon: LayoutGrid },
  { view: "list", label: "List", icon: List },
];

export type TeamStatusFilter = "working" | "initializing" | "running" | "disconnected" | "attention" | "idle" | "quiet";

const STATUS_BY_PRESENCE: Record<PresenceLabel, TeamStatusFilter> = {
  Working: "working",
  Initializing: "initializing",
  Running: "running",
  Disconnected: "disconnected",
  "Needs attention": "attention",
  Idle: "idle",
};

/** The statuses a card can show, in the order the filter offers them, plus the header's "quiet". */
export const TEAM_STATUS_OPTIONS: { value: TeamStatusFilter; label: string }[] = [
  { value: "working", label: "Working" },
  { value: "initializing", label: "Initializing" },
  { value: "running", label: "Running" },
  { value: "disconnected", label: "Disconnected" },
  { value: "attention", label: "Needs attention" },
  { value: "idle", label: "Idle" },
  { value: "quiet", label: "Quiet for 2+ weeks" },
];
export const TEAM_STATUSES = TEAM_STATUS_OPTIONS.map((option) => option.value);

export type TeamFilters = {
  search: string;
  status: TeamStatusFilter | null;
  model: string | null;
  channel: string | null;
};

/** Whether the viewer reads this Agent's health on the Team page, as its card does. */
export function readsHealth(agent: AgentSummary) {
  return agent.status === "RUNNING" && canAgent(agent, "activity.read");
}

function statusMatches(agent: AgentSummary, health: AgentHealth | null, status: TeamStatusFilter) {
  // As the page header counts quiet teammates: any not stopped and silent for two weeks.
  if (status === "quiet") return agent.status !== "STOPPED" && isQuiet(agent.lastActivityAt);
  return STATUS_BY_PRESENCE[presenceOf(agent.status, health, canAgent(agent, "activity.read")).label] === status;
}

/** The teammates the search box and the list's filters leave; every filter must match. */
export function filterTeam(agents: AgentSummary[], health: Map<string, AgentHealth | null>, filters: TeamFilters): AgentSummary[] {
  const search = filters.search.trim().toLowerCase();
  return agents.filter(
    (agent) =>
      agent.name.toLowerCase().includes(search) &&
      (!filters.status || statusMatches(agent, health.get(agent.id) ?? null, filters.status)) &&
      (!filters.model || currentModelOf(agent) === filters.model) &&
      (!filters.channel || agent.configuredPlatformKeys.includes(filters.channel)),
  );
}

/** The models and channels the team uses, for the filters to offer. */
export function teamFilterOptions(agents: AgentSummary[]) {
  const models = new Set<string>();
  const channels = new Set<string>();
  for (const agent of agents) {
    const model = currentModelOf(agent);
    if (model) models.add(model);
    for (const key of agent.configuredPlatformKeys) channels.add(key);
  }
  const byLabel = (a: { label: string }, b: { label: string }) => a.label.localeCompare(b.label);
  return {
    models: [...models].map((model) => ({ value: model, label: formatModelName(model) })).sort(byLabel),
    channels: [...channels].map((key) => ({ value: key, label: channelLabel(key) })).sort(byLabel),
  };
}
