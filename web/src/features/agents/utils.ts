import { createQueryKeyStructure } from "@/shared/query-keys";

import type {
  Agent,
  AgentAccessSettingsRead,
  AgentPermissionKey,
  CommandApprovalMode,
  TemplateRequiredSkill,
} from "./schemas";

export const AGENTS_PAGE_SIZE = 50;
/** How many Bots a Parent Agent may hold until the organization's own Bot limit has loaded
 *  (`DEFAULT_BOT_LIMIT`); the API refuses one past the limit in force. */
export const DEFAULT_BOT_LIMIT = 5;
/** The highest Bot limit anyone may set: a Bot's slot names its ports (`MAX_BOT_LIMIT`). */
export const MAX_BOT_LIMIT = 10;
export const TEMPLATES_PAGE_SIZE = 50;
export const CONVERSATION_MESSAGES_PAGE_SIZE = 6;
export const TOOL_CALLS_PAGE_SIZE = 20;
const OPENCLAW_MANUAL_HINT = "OpenClaw can't ask for approval yet, so every command in a conversation is refused.";
const _agentsKeyBase = createQueryKeyStructure("agents");

export const templatesKey = createQueryKeyStructure("templates");

export type ConversationsFiltersKey = {
  fromDate: string;
  toDate: string;
};

export const agentsKey = {
  ..._agentsKeyBase,
  /**
   * An Agent itself, as read under one Organization's address. Its id is unique across
   * Organizations, but an address can name another Organization for it (one in history, or
   * typed), and the copy read under the first must not answer for the second. Under
   * `detail(id)`, so invalidating the Agent's family still reaches it.
   */
  agent: (organizationId: string, id: string) => [..._agentsKeyBase.detail(id), organizationId] as const,
  nameSuggestion: (orgApiBase: string, openingId: string) =>
    [..._agentsKeyBase.all, "name-suggestion", orgApiBase, openingId] as const,
  diagnostics: (org: string, id: string) => [..._agentsKeyBase.detail(id), "diagnostics", org] as const,
  health: (id: string) => [..._agentsKeyBase.detail(id), "health"] as const,
  idleAutostop: (id: string) => [..._agentsKeyBase.detail(id), "idle-autostop"] as const,
  commandApprovals: (id: string) => [..._agentsKeyBase.detail(id), "command-approvals"] as const,
  schedules: (id: string) => [..._agentsKeyBase.detail(id), "schedules"] as const,
  bots: (id: string) => [..._agentsKeyBase.detail(id), "bots"] as const,
  configuration: (id: string) => [..._agentsKeyBase.detail(id), "configuration"] as const,
  draftCheck: (id: string) => [..._agentsKeyBase.detail(id), "draft-check"] as const,
  llmBudget: (id: string) => [..._agentsKeyBase.detail(id), "llm-budget"] as const,
  llmBudgets: (organizationId: string) => [..._agentsKeyBase.all, "llm-budgets", organizationId] as const,
  shareSettings: (id: string) => [..._agentsKeyBase.detail(id), "share"] as const,
  shareRoles: () => [..._agentsKeyBase.all, "share-roles"] as const,
  conversationChannels: (agentId: string) => [..._agentsKeyBase.detail(agentId), "conversation-channels"] as const,
  conversationMessages: (agentId: string, connectionId: string, channelId: string, filters: ConversationsFiltersKey) =>
    [..._agentsKeyBase.detail(agentId), "conversation-messages", connectionId, channelId, filters] as const,
  webChatMessages: (agentId: string, threadId: string) =>
    [..._agentsKeyBase.detail(agentId), "web-chat-messages", threadId] as const,
  webChatThreads: (agentId: string) => [..._agentsKeyBase.detail(agentId), "web-chat-threads"] as const,
  webChatThread: (agentId: string, threadId?: string) =>
    [..._agentsKeyBase.detail(agentId), "web-chat-thread", ...(threadId === undefined ? [] : [threadId])] as const,
  webChatArchivedThreads: (agentId: string) =>
    [..._agentsKeyBase.detail(agentId), "web-chat-archived-threads"] as const,
  logs: (id: string) => [..._agentsKeyBase.detail(id), "logs"] as const,
  restorePoints: (id: string) => [..._agentsKeyBase.detail(id), "restore-points"] as const,
  slackChannels: (id: string) => [..._agentsKeyBase.detail(id), "slack-channels"] as const,
  slackUsers: (id: string) => [..._agentsKeyBase.detail(id), "slack-users"] as const,
  models: () => [..._agentsKeyBase.all, "models"] as const,
  activity: (id: string, part: string, params: Record<string, unknown>) =>
    [..._agentsKeyBase.detail(id), "activity", part, params] as const,
};

export const toolCallsKey = createQueryKeyStructure("tool-calls");

const AGENT_COLORS = [
  ["#4f46e5", "#7c3aed"],
  ["#0d9488", "#15803d"],
  ["#b45309", "#c2410c"],
  ["#be185d", "#9d174d"],
  ["#0e6fd4", "#0369a1"],
  ["#7c2d12", "#9a3412"],
  ["#4338ca", "#5b21b6"],
  ["#0f766e", "#0e7490"],
];

export const podIdOf = (agent: Pick<Agent, "id" | "parentAgentId">) => agent.parentAgentId ?? agent.id;

export function withBotsAfterTheirParents<T extends Pick<Agent, "id" | "parentAgentId">>(agents: T[]): T[] {
  const parents = agents.filter((agent) => !agent.parentAgentId);
  const placed = parents.flatMap((parent) => [parent, ...agents.filter((agent) => agent.parentAgentId === parent.id)]);
  return [...placed, ...agents.filter((agent) => !placed.includes(agent))];
}

export function agentLabels(agents: Pick<Agent, "id" | "name" | "parentAgentId">[]): Map<string, string> {
  const names = new Map(agents.map((agent) => [agent.id, agent.name]));
  return new Map(
    agents.map((agent) => {
      const parent = agent.parentAgentId ? names.get(agent.parentAgentId) : undefined;
      return [agent.id, parent ? `${agent.name} · ${parent}` : agent.name];
    }),
  );
}

/**
 * Whether the server holds off anything that starts, stops or reuses the Agent's storage: while a
 * managed update runs, and while a move of its files to new storage has not finished, running or
 * interrupted. Controls that would only get a refusal are disabled instead.
 */
export function volumeHeld(agent: Pick<Agent, "updateInProgress" | "storageMove">): boolean {
  return agent.updateInProgress || Boolean(agent.storageMove?.inProgress || agent.storageMove?.interrupted);
}

export function canAgent(
  agent: Pick<Agent, "allowedActions"> | null | undefined,
  permission: AgentPermissionKey,
): boolean {
  return agent?.allowedActions.includes(permission) ?? false;
}

export function agentColor(id: string): string {
  // An Agent's id is a UUID, whose first hex digit picks the color. An id that is not hex
  // picks by its first character's code instead of failing.
  const first = id.replace(/-/g, "")[0] ?? "0";
  const hex = parseInt(first, 16);
  const seed = Number.isNaN(hex) ? first.charCodeAt(0) : hex;
  const c = AGENT_COLORS[seed % AGENT_COLORS.length];
  return `linear-gradient(135deg, ${c[0]} 0%, ${c[1]} 100%)`;
}

export function agentInitials(name: string): string {
  return name.slice(0, 2).toUpperCase();
}

const OPENROUTER_DISPLAY_PREFIX = "litellm/openrouter/";
const GATEWAY_DISPLAY_PREFIX = "litellm/";

/** Bounds of an Agent's own Hermes turn limit, the same ones the API enforces. */
export const MAX_TURNS_MIN = 1;
export const MAX_TURNS_MAX = 500;

export function turnLimitText(maxTurns: number | null): string {
  return maxTurns === null ? "Platform default" : `${maxTurns} turns per run`;
}

/** Names the platform default only when the Agent follows it; that is the only read that knows it. */
export function turnLimitLabel(agent: Pick<Agent, "maxTurns" | "effectiveMaxTurns">): string {
  return agent.maxTurns === null ? `Platform default (${agent.effectiveMaxTurns})` : turnLimitText(agent.maxTurns);
}

// Strips the internal routing prefix for display: an OpenRouter model reads as its
// provider/model slug (e.g. "openai/gpt-5-mini"), any other connection's as
// connection/model (e.g. "anthropic/claude-sonnet-4-5"). No-op if neither prefix is present.
/** A channel's platform key as people read it: "slack" is Slack. */
export function channelLabel(platformKey: string) {
  return platformKey.charAt(0).toUpperCase() + platformKey.slice(1);
}

export function formatModelName(model: string): string {
  if (model.startsWith(OPENROUTER_DISPLAY_PREFIX)) return model.slice(OPENROUTER_DISPLAY_PREFIX.length);
  return model.startsWith(GATEWAY_DISPLAY_PREFIX) ? model.slice(GATEWAY_DISPLAY_PREFIX.length) : model;
}

export type RequiredSkillGroup = {
  key: string;
  members: TemplateRequiredSkill[];
};

// Splits a template's required skills into standalone (AND-required) skills
// and "at least one of" groups. A group with only one member behaves exactly
// like a standalone required skill (there's nothing to choose between), so it
// gets folded into `standalone` — the hire dialog never has to render a
// choose-one section for a group of one.
export function splitRequiredSkills(skills: TemplateRequiredSkill[]): {
  standalone: TemplateRequiredSkill[];
  groups: RequiredSkillGroup[];
} {
  const byGroup = new Map<string, TemplateRequiredSkill[]>();
  const standalone: TemplateRequiredSkill[] = [];
  for (const skill of skills) {
    if (!skill.groupKey) {
      standalone.push(skill);
      continue;
    }
    const members = byGroup.get(skill.groupKey) ?? [];
    members.push(skill);
    byGroup.set(skill.groupKey, members);
  }
  const groups: RequiredSkillGroup[] = [];
  for (const [key, members] of byGroup) {
    if (members.length === 1) {
      standalone.push(members[0]);
    } else {
      groups.push({ key, members });
    }
  }
  return { standalone, groups };
}

export type RequiredPinChange = {
  skillId: string;
  name: string;
  from: number;
  version: number;
};

export type RequiredAddition = { skillId: string; name: string; version: number };

export type TemplateRequirementDelta = {
  pinChanges: RequiredPinChange[];
  additions: RequiredAddition[];
  pendingGroups: RequiredSkillGroup[];
};

export function templateRequirementDelta(
  requiredSkills: TemplateRequiredSkill[],
  assignedSkills: { id: string; version: number }[],
): TemplateRequirementDelta {
  const pinChanges: RequiredPinChange[] = [];
  const additions: RequiredAddition[] = [];
  const pendingGroups: RequiredSkillGroup[] = [];
  const assigned = new Map(assignedSkills.map((skill) => [skill.id, skill.version]));
  const { standalone, groups } = splitRequiredSkills(requiredSkills);

  for (const skill of standalone) {
    const from = assigned.get(skill.id);
    if (from === undefined) {
      additions.push({ skillId: skill.id, name: skill.name, version: skill.version });
    } else if (from !== skill.version) {
      pinChanges.push({ skillId: skill.id, name: skill.name, from, version: skill.version });
    }
  }

  for (const group of groups) {
    const assignedMembers = group.members.flatMap((member) => {
      const from = assigned.get(member.id);
      return from === undefined ? [] : [{ member, from }];
    });
    if (assignedMembers.length === 0) {
      pendingGroups.push(group);
      continue;
    }
    if (assignedMembers.some(({ member, from }) => from === member.version)) continue;
    const { member, from } = assignedMembers[0];
    pinChanges.push({ skillId: member.id, name: member.name, from, version: member.version });
  }

  return { pinChanges, additions, pendingGroups };
}

// Derives a stable, human-legible group_key from member names for a
// newly-authored OR-group — there's no separate "group label" field, so the
// key itself is what's persisted and re-displayed as "One of: X, Y" via name
// lookup. Sorting member slugs before joining makes the key independent of
// pick order; the length cap plus numeric-suffix dedup keeps it within the
// backend's 100-char group_key constraint even after a collision.
export function generateGroupKey(members: { name: string }[], existingKeys: string[]): string {
  const base = members
    .map((m) =>
      m.name
        .trim()
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, "-")
        .replace(/^-+|-+$/g, ""),
    )
    .sort()
    .join("-or-")
    .slice(0, 90);
  let key = base;
  let n = 2;
  while (existingKeys.includes(key)) {
    key = `${base}-${n}`;
    n += 1;
  }
  return key;
}

export type ShareDraftRow = {
  userId: string;
  roleId: string;
};

export type ShareDraftGeneralAccess = { all: boolean; roleId: string | null };

export function isShareDraftDirty(
  settings: AgentAccessSettingsRead | undefined,
  rows: ShareDraftRow[],
  draftGeneral: ShareDraftGeneralAccess,
): boolean {
  if (!settings) return false;
  const generalRoleId = settings.generalAccess.role?.id ?? null;
  if (draftGeneral.all !== !!settings.generalAccess.role) return true;
  if (draftGeneral.all && draftGeneral.roleId !== generalRoleId) return true;
  if (rows.length !== settings.assignments.length) return true;
  return rows.some((row) => {
    const original = settings.assignments.find((a) => a.userId === row.userId);
    return !original || original.accessRole.id !== row.roleId;
  });
}

/**
 * The model an Agent is serving right now.
 *
 * Not the same as `effectiveModel`, which is what it *would* start on: a running pod
 * reads its model once at container start, so a default change does not reach it until
 * it restarts. Falls back to the resolved value when nothing is running.
 */
export function currentModelOf(agent: { runningModel: string; effectiveModel: string }) {
  return agent.runningModel || agent.effectiveModel;
}

export const QUIET_AFTER_DAYS = 14;

/** An Agent that has been active before but not in the last {@link QUIET_AFTER_DAYS} days. */
export function isQuiet(lastActivityAt: string | null | undefined, now = Date.now()) {
  return !!lastActivityAt && now - new Date(lastActivityAt).getTime() >= QUIET_AFTER_DAYS * 86_400_000;
}

/** Last activity within the past day. */
export function isRecent(lastActivityAt: string | null | undefined, now = Date.now()) {
  return !!lastActivityAt && now - new Date(lastActivityAt).getTime() < 86_400_000;
}

/** What a command approval choice does differently on this runtime, when it needs saying. */
export function approvalHint(agentType: Agent["agentType"], mode: CommandApprovalMode): string | undefined {
  return agentType === "openclaw" && mode === "manual" ? OPENCLAW_MANUAL_HINT : undefined;
}
