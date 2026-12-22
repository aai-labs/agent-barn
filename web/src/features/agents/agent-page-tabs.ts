import type { OrganizationRole } from "@/features/organizations/schemas";

import type { Agent } from "./schemas";
import { canAgent } from "./utils";

export type AgentPageTab =
  | "chat"
  | "conversations"
  | "shared-chats"
  | "tool-calls"
  | "logs"
  | "memory"
  | "files"
  | "workflows"
  | "playbooks"
  | "tasks"
  | "schedules"
  | "file-sync"
  | "activity"
  | "costs"
  | "resource-usage"
  | "unusual-activity"
  | "about";

export const AGENT_PAGE_TABS: AgentPageTab[] = [
  "chat",
  "conversations",
  "shared-chats",
  "tool-calls",
  "logs",
  "memory",
  "files",
  "workflows",
  "playbooks",
  "tasks",
  "schedules",
  "file-sync",
  "activity",
  "costs",
  "resource-usage",
  "unusual-activity",
  "about",
];

export const AGENT_PAGE_TAB_LABELS: Record<AgentPageTab, string> = {
  chat: "Chat",
  conversations: "Conversations",
  "shared-chats": "Shared chats",
  "tool-calls": "Tool calls",
  logs: "Logs",
  memory: "Memory",
  files: "Artifacts",
  workflows: "Workflows",
  playbooks: "Playbooks",
  tasks: "Tasks",
  schedules: "Schedules",
  "file-sync": "File sync",
  activity: "Activity",
  costs: "Costs",
  "resource-usage": "Resource usage",
  "unusual-activity": "Unusual activity",
  about: "Overview",
};

export const AGENT_POD_TABS: AgentPageTab[] = ["logs", "file-sync", "resource-usage"];

/** Where an Agent opens: its Overview, listed first in the navigation panel. */
export const DEFAULT_AGENT_TAB: AgentPageTab = "about";

/**
 * The Agent page sections this viewer may open. Shared by the page and the navigation
 * panel, so both gate on the same Permissions.
 */
export function visibleAgentPageTabs(
  agent: (Pick<Agent, "allowedActions" | "parentAgentId"> & Partial<Pick<Agent, "quarantinedAt">>) | null | undefined,
  role: OrganizationRole | undefined,
  /** Whether unusual activity shows in this Organization (`useAnomalyAvailability().activity`). */
  unusualActivity: boolean,
): AgentPageTab[] {
  const canReadActivity = canAgent(agent, "activity.read");
  const canReadCosts = canAgent(agent, "cost.read");
  // A run reads this Agent's activity and writes an Organization Skill, so it needs both
  // activity.read and the Owner/Admin Organization Role that holds skill.manage.
  const canExtractPlaybooks = canReadActivity && (role === "OWNER" || role === "ADMIN");
  const tabs: AgentPageTab[] = [
    // Memory content is conversation content, so it follows activity.read.
    ...(canReadActivity ? (["chat", "conversations", "tool-calls", "logs", "memory"] as AgentPageTab[]) : []),
    // The Agent's workflow runs are readable with agent.read. Workflows themselves belong
    // to the Organization.
    // Every share of this Agent, for those who may publish its conversations: Agent Owners
    // and, through implicit Agent Owner authority, Organization Owners and Admins.
    ...(canAgent(agent, "agent.conversation.share") ? (["shared-chats"] as AgentPageTab[]) : []),
    ...(canAgent(agent, "agent.read") ? (["workflows", "files"] as AgentPageTab[]) : []),
    ...(canExtractPlaybooks ? (["playbooks"] as AgentPageTab[]) : []),
    ...(canAgent(agent, "task.read") ? (["tasks"] as AgentPageTab[]) : []),
    // The jobs an Agent runs on its own; reading them shows what they last said, so they
    // follow activity.read. Pausing or removing one needs agent.update, checked in the tab.
    ...(canReadActivity ? (["schedules"] as AgentPageTab[]) : []),
    ...(canReadActivity ? (["file-sync"] as AgentPageTab[]) : []),
    // Every part of Activity needs activity.read: the runtime diagnostics on
    // their own, the usage sections together with cost.read. The tab itself
    // decides what to show a reader who has only the first.
    ...(canReadActivity ? (["activity"] as AgentPageTab[]) : []),
    // Costs is gated on cost.read alone, independent of activity.read: a custom
    // Agent Access Role can grant one Permission without the other, and this is
    // the only tab that surfaces cost.read on its own — Activity's usage section
    // needs activity.read too.
    ...(canReadCosts ? (["costs"] as AgentPageTab[]) : []),
    // How the container is doing, so it follows Activity's gate rather than Costs':
    // the same activity.read that guards runtime diagnostics and health.
    ...(canReadActivity ? (["resource-usage"] as AgentPageTab[]) : []),
    // Oversight of the Organization's Agents, held by Owners and Admins through the
    // Organization Permissions anomaly.read and anomaly.manage, never by an Agent role.
    // Only while the checks are on for the platform and in the Organization's tier, or for
    // an Agent they stopped: releasing it is done there, whatever has changed since.
    ...((unusualActivity || Boolean(agent?.quarantinedAt)) && (role === "OWNER" || role === "ADMIN")
      ? (["unusual-activity"] as AgentPageTab[])
      : []),
    "about",
  ];
  return agent?.parentAgentId ? tabs.filter((tab) => !AGENT_POD_TABS.includes(tab)) : tabs;
}
