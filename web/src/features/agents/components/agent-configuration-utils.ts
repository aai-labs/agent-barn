import {
  Brain,
  FileCode2,
  History,
  KeyRound,
  MessageSquare,
  PlugZap,
  ShieldAlert,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  UserRound,
  Wallet,
  Webhook,
} from "lucide-react";

import type { TemplateFileKey } from "@/features/templates/utils";

import type {
  Agent,
  AgentConfigurationVersion,
  AgentOverrideDraft,
  AgentOverrideVersion,
  AgentTemplateRead,
} from "../schemas";
import { hasCommandApprovals } from "../hooks/use-command-approvals";
import { canAgent } from "../utils";

export type ArtifactKey = TemplateFileKey;
export type ConfigurationSnapshot =
  | AgentConfigurationVersion
  | AgentOverrideDraft
  | AgentOverrideVersion;
export type Snapshot = ConfigurationSnapshot | AgentTemplateRead;
export type AgentConfigurationSectionKey =
  | "profile"
  | "template"
  | "channels"
  | "webhooks"
  | "skills"
  | "memory"
  | "keys"
  | "mcp"
  | "override"
  | "approvals"
  | "restore"
  | "spend"
  | "danger";

export type AgentConfigurationSection = {
  key: AgentConfigurationSectionKey;
  label: string;
  description: string;
};

export const AGENT_CONFIGURATION_SECTIONS: AgentConfigurationSection[] = [
  {
    key: "profile",
    label: "Profile",
    description: "Identity, runtime, and deployment facts for this Agent.",
  },
  {
    key: "template",
    label: "Template selection",
    description: "Inspect any published shared or Agent-owned version and apply it with a restart.",
  },
  {
    key: "channels",
    label: "Messaging",
    description: "Where this Agent receives messages and sends replies.",
  },
  {
    key: "webhooks",
    label: "Webhooks",
    description: "URLs external systems can call to make this Agent run a job.",
  },
  {
    key: "skills",
    label: "Skills",
    description: "Assigned tools and the credentials they require.",
  },
  {
    key: "memory",
    label: "Memory",
    description: "Built-in memory is always on; long-term memory is an optional add-on.",
  },
  {
    key: "keys",
    label: "Integrations",
    description: "Platform tokens and encrypted integration credentials.",
  },
  {
    key: "mcp",
    label: "MCP servers",
    description: "MCP servers this Agent can call tools on: its own, and the organization's shared ones.",
  },
  {
    key: "override",
    label: "Agent-owned override",
    description: "Draft, edit, and publish a private template snapshot.",
  },
  {
    key: "approvals",
    label: "Allowed commands",
    description: "Commands someone approved with “Always”. The Agent runs these without asking again.",
  },
  {
    key: "restore",
    label: "Restore points",
    description: "Capture and roll back the Agent's working files.",
  },
  {
    key: "spend",
    label: "Model spend limit",
    description: "The most this Agent can spend on model calls.",
  },
  {
    key: "danger",
    label: "Danger zone",
    description: "Irreversible lifecycle actions.",
  },
];

export const AGENT_CONFIGURATION_ICONS = {
  template: FileCode2,
  profile: UserRound,
  channels: MessageSquare,
  webhooks: Webhook,
  skills: Sparkles,
  memory: Brain,
  keys: KeyRound,
  mcp: PlugZap,
  override: SlidersHorizontal,
  approvals: ShieldCheck,
  restore: History,
  spend: Wallet,
  danger: ShieldAlert,
} as const;

export function configurationSectionLabel(
  key: AgentConfigurationSectionKey,
): string {
  return AGENT_CONFIGURATION_SECTIONS.find((section) => section.key === key)?.label ?? key;
}

/**
 * The configuration sections this viewer may open. Restore points read from the
 * activity surface and the spend limit from the cost surface, so an Agent the viewer
 * can see without that access does not offer them. Allowed commands exist only
 * on a Hermes Agent: OpenClaw never asks, and a Bot's commands are listed on its Agent.
 */
export function visibleAgentConfigurationSections(
  agent: Pick<Agent, "allowedActions" | "parentAgentId" | "agentType"> | null | undefined,
): AgentConfigurationSection[] {
  const canReadActivity = canAgent(agent, "activity.read");
  const canReadCosts = canAgent(agent, "cost.read");
  return AGENT_CONFIGURATION_SECTIONS.filter(
    (item) =>
      (item.key !== "restore" || (canReadActivity && !agent?.parentAgentId)) &&
      (item.key !== "spend" || canReadCosts) &&
      (item.key !== "approvals" || (!!agent && hasCommandApprovals(agent))),
  );
}

export type RequiredSkillGroupDraft = { groupKey: string; skillIds: string[] };
export type DraftTextField = ArtifactKey | "description" | "templateName";
export type DraftForm = Record<ArtifactKey, string> & {
  description: string;
  templateName: string;
  requiredSkillIds: string[];
  requiredSkillGroups: RequiredSkillGroupDraft[];
};

export type AgentConfigurationEditHandle = {
  apply: () => Promise<void>;
  cancel: () => void;
};

export function draftToForm(draft: AgentOverrideDraft): DraftForm {
  const requiredSkillIds = draft.requiredSkills
    .filter((skill) => !skill.groupKey)
    .map((skill) => skill.id);
  const groups = new Map<string, string[]>();
  for (const skill of draft.requiredSkills) {
    if (skill.groupKey) {
      groups.set(skill.groupKey, [
        ...(groups.get(skill.groupKey) ?? []),
        skill.id,
      ]);
    }
  }

  return {
    templateName: draft.templateName,
    description: draft.description ?? "",
    soulMd: draft.soulMd,
    identityMd: draft.identityMd,
    userMd: draft.userMd,
    toolsMd: draft.toolsMd,
    agentsMd: draft.agentsMd,
    bootMd: draft.bootMd,
    bootstrapMd: draft.bootstrapMd,
    heartbeatMd: draft.heartbeatMd,
    requiredSkillIds,
    requiredSkillGroups: Array.from(groups, ([groupKey, skillIds]) => ({
      groupKey,
      skillIds,
    })),
  };
}

export type SnapshotSourceDetails = {
  label: string;
  explanation: string;
  templateKey: string;
  templateVersion: number;
};

export function isConfigurationSnapshot(
  snapshot: Snapshot,
): snapshot is ConfigurationSnapshot {
  return "pinType" in snapshot;
}

export function snapshotSourceDetails(
  snapshot: Snapshot,
): SnapshotSourceDetails {
  if (!isConfigurationSnapshot(snapshot)) {
    if (snapshot.organizationId === null) {
      return {
        label: "Built-in platform template",
        explanation: "Maintained by the platform and available to every organization.",
        templateKey: snapshot.templateKey,
        templateVersion: snapshot.version,
      };
    }

    if (snapshot.forkedFromPlatformTemplateId) {
      return {
        label: "Organization fork of a built-in template",
        explanation: "An organization-owned copy of a built-in platform template.",
        templateKey: snapshot.templateKey,
        templateVersion: snapshot.version,
      };
    }

    return {
      label: "Organization template",
      explanation: "Created and maintained by your organization.",
      templateKey: snapshot.templateKey,
      templateVersion: snapshot.version,
    };
  }

  const overrideSuffix =
    snapshot.pinType === "override"
      ? " This Agent-owned override is based on it."
      : " This is the shared template version selected for the Agent.";

  if (snapshot.sourceType === "platform") {
    return {
      label: "Built-in platform template",
      explanation: `Maintained by the platform.${overrideSuffix}`,
      templateKey: snapshot.sourceTemplateKey,
      templateVersion: snapshot.sourceTemplateVersion,
    };
  }

  if (snapshot.sourcePlatformTemplateId) {
    return {
      label: "Organization fork of a built-in template",
      explanation: `An organization-owned copy of a built-in platform template.${overrideSuffix}`,
      templateKey: snapshot.sourceTemplateKey,
      templateVersion: snapshot.sourceTemplateVersion,
    };
  }

  return {
    label: "Organization template",
    explanation: `Created and maintained by your organization.${overrideSuffix}`,
    templateKey: snapshot.sourceTemplateKey,
    templateVersion: snapshot.sourceTemplateVersion,
  };
}

export type TemplateSelectionType = "platform" | "organization" | "override";

export type TemplateSelectionOption = {
  value: string;
  selectionType: TemplateSelectionType;
  templateKey?: string;
  templateVersion?: number;
  overrideVersion?: number;
  snapshot: Snapshot;
  typeLabel:
    | "Built-in platform"
    | "Organization fork"
    | "Organization-owned"
    | "Agent override";
  name: string;
  version: number;
  updatedAt: string;
  isLatest: boolean;
  platformUpdateAvailable: boolean;
  sourceUpdateAvailable: boolean;
  searchText: string;
};

export function templateSelectionValue(
  selectionType: TemplateSelectionType,
  templateKey: string | undefined,
  version: number | undefined,
): string {
  return selectionType === "override"
    ? `override:${version ?? ""}`
    : `${selectionType}:${templateKey ?? ""}:${version ?? ""}`;
}
