import {
  BarChart3,
  CalendarClock,
  Activity,
  BookOpen,
  Bot,
  Brain,
  Building2,
  CreditCard,
  Cpu,
  FileText,
  FolderSync,
  LayoutDashboard,
  Layers,
  LayoutGrid,
  ListChecks,
  PackageOpen,
  MessageSquare,
  MessagesSquare,
  Share2,
  Receipt,
  Send,
  Settings2,
  ShieldAlert,
  Sparkles,
  SquareTerminal,
  Users,
  Wallet,
  Wrench,
  type LucideIcon,
  Workflow,
  HeartPulse,
} from "lucide-react";

import type { AgentPageTab } from "@/features/agents/agent-page-tabs";
import type { LinkTarget } from "@/shared/link";
import type { AgentConfigurationSectionKey } from "@/features/agents/components/agent-configuration-utils";

export type NavItem = {
  key: string;
  label: string;
  link: LinkTarget;
  icon: LucideIcon;
  active: boolean;
  tone?: "danger";
  /** A count of things waiting on the viewer here, such as workflow approvals. */
  badge?: number;
  /** Shown nested under the item while it is active, or always when `expanded`. */
  children?: NavItem[];
  expanded?: boolean;
  /** Called when someone points at, focuses or presses the item: a moment to fetch ahead. */
  onIntent?: () => void;
};

export type NavGroup = { key: string; label?: string; hint?: string; items: NavItem[] };

/** The Platform's tint, for its rail. */
export const PLATFORM_RAIL_BACKGROUND = "#1e1a4d";
export const RAIL_BACKGROUND = "#1a1815";

export const PLATFORM_BASE = "/dashboard/platform" satisfies PlatformPath;

/** An Agent's page or one of its sub-pages: `/dashboard/{orgId}/agents/{agentId}[/{rest}]`. */
export type AgentRoute = { orgId: string; agentId: string; rest?: string };

const AGENT_ROUTE = /^\/dashboard\/(?!platform(?:\/|$))([^/]+)\/agents\/([^/]+)(?:\/(.*))?$/;

export function parseAgentRoute(pathname: string): AgentRoute | null {
  const match = AGENT_ROUTE.exec(pathname);
  return match ? { orgId: match[1], agentId: match[2], rest: match[3] || undefined } : null;
}

/** A Platform page's address. None takes a parameter, so the route's path is the address. */
type PlatformPath = Exclude<
  Extract<NonNullable<LinkTarget["to"]>, `/dashboard/platform${string}`>,
  `${string}$${string}`
>;

type PlatformPage = {
  key: string;
  label: string;
  to: PlatformPath;
  icon: LucideIcon;
  /** Open to a Platform Viewer, who sees only these pages. */
  viewer?: boolean;
};

export type PlatformArea = {
  key: string;
  label: string;
  icon: LucideIcon;
  pages: PlatformPage[];
};

/**
 * Platform View's pages, grouped into the areas its rail lists; an area with more than
 * one page gets a panel listing them.
 */
export const PLATFORM_AREAS: PlatformArea[] = [
  {
    key: "overview",
    label: "Overview",
    icon: LayoutGrid,
    pages: [
      {
        key: "overview",
        label: "Overview",
        to: PLATFORM_BASE,
        icon: LayoutGrid,
      },
      { key: "environment-health", label: "Health", to: "/dashboard/platform/environment-health", icon: HeartPulse },
      { key: "resources", label: "Resource Usage", to: "/dashboard/platform/resource-usage", icon: Cpu },
      { key: "event-deliveries", label: "Events", to: "/dashboard/platform/event-deliveries", icon: Send },
    ],
  },
  {
    key: "users",
    label: "Users",
    icon: Users,
    pages: [
      {
        key: "users",
        label: "Users",
        to: "/dashboard/platform/users",
        icon: Users,
      },
    ],
  },
  {
    key: "organizations",
    label: "Orgs",
    icon: Building2,
    pages: [
      {
        key: "organizations",
        label: "Organizations",
        to: "/dashboard/platform/organizations",
        icon: Building2,
      },
    ],
  },
  {
    key: "agents",
    label: "Agents",
    icon: Bot,
    pages: [
      { key: "agent-resources", label: "Resource Usage", to: "/dashboard/platform/agents/resource-usage", icon: Cpu },
      {
        key: "agents",
        label: "Specs",
        to: "/dashboard/platform/agents",
        icon: Bot,
      },
    ],
  },
  {
    key: "usage",
    label: "Usage",
    icon: BarChart3,
    pages: [
      { key: "usage", label: "Overview", to: "/dashboard/platform/usage", icon: BarChart3, viewer: true },
      {
        key: "usage-organizations",
        label: "Organizations",
        to: "/dashboard/platform/usage/organizations",
        icon: Building2,
        viewer: true,
      },
      { key: "usage-users", label: "Users", to: "/dashboard/platform/usage/users", icon: Users, viewer: true },
      { key: "costs", label: "Costs", to: "/dashboard/platform/costs", icon: Receipt },
      { key: "billing", label: "Billing", to: "/dashboard/platform/billing", icon: CreditCard },
    ],
  },
  {
    key: "catalog",
    label: "Catalog",
    icon: Layers,
    pages: [
      {
        key: "templates",
        label: "Templates",
        to: "/dashboard/platform/templates",
        icon: FileText,
      },
      {
        key: "skills",
        label: "Skills",
        to: "/dashboard/platform/skills",
        icon: Sparkles,
      },
    ],
  },
  {
    key: "settings",
    label: "Settings",
    icon: Settings2,
    pages: [{ key: "settings", label: "Settings", to: "/dashboard/platform/settings", icon: Settings2 }],
  },
];

/** The areas and pages a reader sees: all of them, or a Platform Viewer's alone. */
export function platformAreasFor(viewerOnly: boolean): PlatformArea[] {
  if (!viewerOnly) return PLATFORM_AREAS;
  return PLATFORM_AREAS.map((area) => ({ ...area, pages: area.pages.filter((page) => page.viewer) })).filter(
    (area) => area.pages.length > 0,
  );
}

/** An area's first page is the prefix of its others, so it matches exactly. */
export function isPlatformPageActive(pathname: string, to: PlatformPath) {
  if (to === PLATFORM_BASE || to === "/dashboard/platform/agents" || to === "/dashboard/platform/usage") {
    return pathname === to;
  }
  return pathname === to || pathname.startsWith(`${to}/`);
}

export const AGENT_TAB_ICONS: Record<AgentPageTab, LucideIcon> = {
  chat: MessageSquare,
  conversations: MessagesSquare,
  "shared-chats": Share2,
  "tool-calls": Wrench,
  logs: SquareTerminal,
  memory: Brain,
  workflows: Workflow,
  files: PackageOpen,
  playbooks: BookOpen,
  tasks: ListChecks,
  schedules: CalendarClock,
  "file-sync": FolderSync,
  activity: Activity,
  costs: Wallet,
  "resource-usage": Cpu,
  "unusual-activity": ShieldAlert,
  about: LayoutDashboard,
};

export const AGENT_TAB_GROUPS: { key: string; label?: string; tabs: AgentPageTab[] }[] = [
  // The Overview (the About section) opens the Agent, so it leads the list.
  { key: "talk", tabs: ["about", "chat", "conversations", "shared-chats", "memory"] },
  {
    key: "work",
    label: "Work",
    tabs: ["tool-calls", "logs", "workflows", "files", "playbooks", "tasks", "schedules", "file-sync"],
  },
  { key: "health", label: "Health", tabs: ["activity", "costs", "unusual-activity", "resource-usage"] },
];

export const AGENT_CONFIGURATION_GROUPS: {
  key: string;
  label: string;
  sections: AgentConfigurationSectionKey[];
}[] = [
  { key: "identity", label: "Identity", sections: ["profile", "template"] },
  { key: "connections", label: "Connections", sections: ["channels", "webhooks", "keys", "mcp"] },
  { key: "behaviour", label: "Behaviour", sections: ["skills", "memory", "override"] },
  { key: "safety", label: "Safety", sections: ["approvals", "restore", "spend", "danger"] },
];
