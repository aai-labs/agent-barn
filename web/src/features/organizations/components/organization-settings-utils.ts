import {
  Brain,
  Cable,
  FileCode2,
  FolderSync,
  Globe,
  KeyRound,
  Layers,
  PlugZap,
  PowerOff,
  Share2,
  ShieldAlert,
  Sparkles,
  UserRound,
  Wallet,
} from "lucide-react";

export type OrganizationSettingsSectionKey =
  | "agents"
  | "spend-limits"
  | "idle-agents"
  | "templates"
  | "skills"
  | "organization-memory"
  | "memory-access"
  | "shared-credentials"
  | "mcp-servers"
  | "ai-apps"
  | "sync"
  | "tier"
  | "unusual-activity"
  | "network-access"
  | "shared-chats";

export type OrganizationSettingsSection = {
  key: OrganizationSettingsSectionKey;
  label: string;
  /** Rendered under the section heading, so it says what the section is for. */
  description: string;
  /** Hidden from Members entirely, the way Shared Credentials already is. */
  adminOnly: boolean;
  /**
   * Needs an Owner or Admin membership in this Organization specifically. A platform
   * administrator who is only a Member does not hold `memory.access.manage`.
   */
  membershipAdminOnly?: boolean;
};

export const ORGANIZATION_SETTINGS_SECTIONS: OrganizationSettingsSection[] = [
  {
    key: "agents",
    label: "Models",
    description: "Choose the default model and the models available to Agents in this organization.",
    adminOnly: true,
  },
  {
    key: "spend-limits",
    label: "Spend limits",
    description:
      "The most your organization and each of its Agents can spend on model calls. Each limit is held beneath the one above it.",
    adminOnly: true,
  },
  {
    key: "idle-agents",
    label: "Idle Agents",
    description: "Stop running Agents nobody is using, so they stop holding resources.",
    adminOnly: true,
  },
  {
    key: "templates",
    label: "Templates",
    description: "Reusable Agent definitions your team can hire from.",
    adminOnly: false,
  },
  {
    key: "skills",
    label: "Skills",
    description: "Vetted tools your Agents are allowed to call.",
    adminOnly: false,
  },
  {
    key: "organization-memory",
    label: "Organization Memory",
    description: "Shared knowledge saved by your Agents for this Organization.",
    adminOnly: true,
    membershipAdminOnly: true,
  },
  {
    key: "memory-access",
    label: "Memory access",
    description: "Which Agents may recall each other's memories or share Organization Memory.",
    adminOnly: true,
    membershipAdminOnly: true,
  },
  {
    key: "shared-credentials",
    label: "Shared Credentials",
    description: "Organization-wide integration keys reusable across Agents.",
    adminOnly: true,
  },
  {
    key: "mcp-servers",
    label: "MCP servers",
    description: "Remote MCP servers your Agents can call tools on, each with one organization credential.",
    adminOnly: false,
  },
  {
    key: "ai-apps",
    label: "AI apps",
    description:
      "Work with this organization's Agents from Claude and other AI apps, each person signed in as themselves.",
    adminOnly: false,
  },
  {
    key: "sync",
    label: "Sync",
    description: "Connect storage providers to keep your organization's files in sync.",
    adminOnly: false,
  },
  {
    key: "shared-chats",
    label: "Shared chats",
    description: "Public, read-only links to chats with your Agents, and how often each was opened.",
    adminOnly: false,
  },
  {
    key: "unusual-activity",
    label: "Unusual activity",
    description: "Check each Agent's activity against what is normal for it, and flag what is not.",
    adminOnly: true,
    membershipAdminOnly: true,
  },
  {
    key: "network-access",
    label: "Network access",
    description: "See which sites your Agents connect to.",
    adminOnly: true,
    membershipAdminOnly: true,
  },
  {
    key: "tier",
    label: "Tier",
    description: "What your organization's tier covers, and which agents and features are on hold.",
    adminOnly: true,
    membershipAdminOnly: true,
  },
];

export const ORGANIZATION_SETTINGS_SECTION_KEYS = ORGANIZATION_SETTINGS_SECTIONS.map((section) => section.key);

export const ORGANIZATION_SETTINGS_ICONS = {
  agents: UserRound,
  "spend-limits": Wallet,
  "idle-agents": PowerOff,
  templates: FileCode2,
  skills: Sparkles,
  "memory-access": Brain,
  "organization-memory": Brain,
  "shared-credentials": KeyRound,
  "mcp-servers": PlugZap,
  "ai-apps": Cable,
  sync: FolderSync,
  tier: Layers,
  "unusual-activity": ShieldAlert,
  "network-access": Globe,
  "shared-chats": Share2,
} as const;

export function visibleOrganizationSettingsSections(
  canManage: boolean,
  isMembershipAdmin: boolean,
  /** Whether unusual activity checks are on for the platform (`useAnomalyAvailability().settings`). */
  unusualActivity: boolean,
) {
  return ORGANIZATION_SETTINGS_SECTIONS.filter(
    (section) =>
      (!section.adminOnly || canManage) &&
      (!section.membershipAdminOnly || isMembershipAdmin) &&
      (section.key !== "unusual-activity" || unusualActivity),
  );
}
