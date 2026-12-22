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

function matches(agent: AgentSummary, health: Map<string, AgentHealth | null>, filters: TeamFilters, search: string) {
  return (
    agent.name.toLowerCase().includes(search) &&
    (!filters.status || statusMatches(agent, health.get(agent.id) ?? null, filters.status)) &&
    (!filters.model || currentModelOf(agent) === filters.model) &&
    (!filters.channel || agent.configuredPlatformKeys.includes(filters.channel))
  );
}

/** A Parent Agent as the Team page shows it, with the Bots its list row lists under it. */
export type TeamEntry = {
  agent: AgentSummary;
  /** Every Bot it has, or only the ones that match while a search or filter is on and any does. */
  bots: AgentSummary[];
  /** A search or filter matched one of its Bots, so its list row opens to show them. */
  botMatched: boolean;
};

/**
 * The teammates the search box and the filters leave; every filter must match. A Parent
 * Agent stays when it matches or any of its Bots does, so a Bot can be found by its name,
 * status, model or channel even though it shows inside its parent.
 */
export function filterTeam(
  agents: AgentSummary[],
  botsByParent: Map<string, AgentSummary[]>,
  health: Map<string, AgentHealth | null>,
  filters: TeamFilters,
): TeamEntry[] {
  const search = filters.search.trim().toLowerCase();
  const filtering = !!(search || filters.status || filters.model || filters.channel);
  const entries: TeamEntry[] = [];
  for (const agent of agents) {
    const bots = botsByParent.get(agent.id) ?? [];
    const matchingBots = filtering ? bots.filter((bot) => matches(bot, health, filters, search)) : [];
    if (filtering && matchingBots.length === 0 && !matches(agent, health, filters, search)) continue;
    const botMatched = matchingBots.length > 0;
    entries.push({ agent, bots: botMatched ? matchingBots : bots, botMatched });
  }
  return entries;
}

/** The models and channels the team uses, Bots included, for the filters to offer. */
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
