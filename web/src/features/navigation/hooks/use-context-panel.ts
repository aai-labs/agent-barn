import { linkOptions, useLocation } from "@tanstack/react-router";
import { useQueryClient } from "@tanstack/react-query";
import { Scaling, Settings2 } from "lucide-react";

import {
  AGENT_PAGE_TAB_LABELS,
  AGENT_POD_TABS,
  DEFAULT_AGENT_TAB,
  visibleAgentPageTabs,
  type AgentPageTab,
} from "@/features/agents/agent-page-tabs";
import {
  AGENT_CONFIGURATION_ICONS,
  configurationSectionLabel,
  visibleAgentConfigurationSections,
} from "@/features/agents/components/agent-configuration-utils";
import { conversationChannelsQuery } from "@/features/agents/hooks/use-conversations";
import type { Agent } from "@/features/agents/schemas";
import { useAnomalyAvailability } from "@/features/anomalies/hooks/use-anomaly-availability";
import { canAgent } from "@/features/agents/utils";
import {
  ORGANIZATION_SETTINGS_ICONS,
  visibleOrganizationSettingsSections,
} from "@/features/organizations/components/organization-settings-utils";
import { useActiveOrgRole } from "@/features/organizations/hooks/use-active-org-role";
import { useCurrentUser } from "@/auth/providers/user-context-provider";
import { isPlatformViewerOnly } from "@/features/platform-usage/access";
import {
  PLATFORM_SETTINGS_SECTIONS,
  type PlatformSettingsSectionKey,
} from "@/features/platform-settings/components/platform-settings";

import {
  AGENT_CONFIGURATION_GROUPS,
  AGENT_TAB_GROUPS,
  AGENT_TAB_ICONS,
  PLATFORM_AREAS,
  PLATFORM_BASE,
  platformAreasFor,
  isPlatformPageActive,
  parseAgentRoute,
  type NavGroup,
  type NavItem,
} from "../nav-model";
import { useAwaitingApprovals } from "@/features/workflows/hooks/use-workflow-runs";
import { waitsOnViewer } from "@/features/workflows/run-schemas";
import type { LinkTarget } from "@/shared/link";

import { useCachedAgent } from "./use-cached-agent";

export type ContextPanelModel = {
  title: string;
  subtitle?: string;
  /** The way up a level, shown above the title. */
  crumb?: { label: string; link: LinkTarget };
  /** Shown as the panel's header instead of the title when the panel is an Agent's. */
  agent?: Agent;
  groups: NavGroup[];
  footer?: NavItem;
};

/**
 * The navigation panel beside the rail: the sections of whatever the current page
 * belongs to (an Agent, its settings, the Organization's settings, Platform View).
 * Null where the page has no sections, so the panel is left out.
 */
export function useContextPanel(): ContextPanelModel | null {
  const pathname = useLocation({ select: (location) => location.pathname });
  // The address as it is being navigated to, like the path: the panel follows a click at once.
  const search = useLocation({ select: (location) => location.search });
  const { role, canManage, selectedOrganization } = useActiveOrgRole();
  const agentRoute = parseAgentRoute(pathname);
  const agent = useCachedAgent(agentRoute?.orgId, agentRoute?.agentId);
  const pod = useCachedAgent(agentRoute?.orgId, agent?.parentAgentId ?? agentRoute?.agentId);
  const queryClient = useQueryClient();
  const awaiting = useAwaitingApprovals(agentRoute?.agentId, Boolean(agent));
  const anomalies = useAnomalyAvailability();
  const { user } = useCurrentUser();

  if (pathname.startsWith(PLATFORM_BASE)) {
    return platformPanel(pathname, search.section ?? null, isPlatformViewerOnly(user));
  }

  if (agentRoute) {
    const { orgId, agentId, rest } = agentRoute;
    const team = linkOptions({ to: "/dashboard/$orgId", params: { orgId } });
    const agentParams = { orgId, id: agentId };
    const agentPage = linkOptions({ to: "/dashboard/$orgId/agents/$id", params: agentParams });

    if (rest === "configuration") {
      const sections = visibleAgentConfigurationSections(agent);
      const requested = search.section;
      const activeKey = sections.some((section) => section.key === requested) ? requested : "profile";
      return {
        title: agent?.name ?? "Agent",
        subtitle: "Agent settings",
        crumb: { label: `Back to ${agent?.name ?? "Agent"}`, link: agentPage },
        agent,
        groups: agent
          ? AGENT_CONFIGURATION_GROUPS.map((group) => ({
              key: group.key,
              label: group.label,
              items: group.sections
                .filter((key) => sections.some((section) => section.key === key))
                .map((key) => ({
                  key,
                  label: configurationSectionLabel(key),
                  link: linkOptions({
                    to: "/dashboard/$orgId/agents/$id/configuration",
                    params: agentParams,
                    search: { section: key },
                  }),
                  icon: AGENT_CONFIGURATION_ICONS[key],
                  active: key === activeKey,
                  tone: key === "danger" ? ("danger" as const) : undefined,
                })),
            })).filter((group) => group.items.length > 0)
          : [],
      };
    }

    const tabs = agent ? visibleAgentPageTabs(agent, role, anomalies.activity) : [];
    const requested = search.tab as AgentPageTab | undefined;
    // Only the Agent page itself has a selected section; its sub-pages (a connection,
    // a skill) are reached from settings and leave every section unselected.
    const activeTab = rest ? null : requested && tabs.includes(requested) ? requested : DEFAULT_AGENT_TAB;
    const podGroups = pod ? [podNavGroup(pod, orgId, role, activeTab, anomalies.activity)] : [];
    return {
      title: agent?.name ?? "Agent",
      crumb: { label: "Your team", link: team },
      agent,
      groups: [
        ...AGENT_TAB_GROUPS.map((group) => ({
          key: group.key,
          label: group.label,
          items: group.tabs
            .filter((tab) => tabs.includes(tab) && !(pod && AGENT_POD_TABS.includes(tab)))
            .map((tab) => ({
              key: tab,
              label: AGENT_PAGE_TAB_LABELS[tab],
              // The route leaves the default section out of the address.
              link: linkOptions({ ...agentPage, search: { tab } }),
              icon: AGENT_TAB_ICONS[tab],
              active: tab === activeTab,
              // Only approvals this viewer may decide are waiting on them.
              badge: tab === "workflows" ? awaiting.data?.items.filter(waitsOnViewer).length || undefined : undefined,
              // Conversations swaps the panel for its channel list; fetching the list as the
              // pointer arrives means the first visit shows it at once, as later ones do.
              onIntent:
                tab === "conversations"
                  ? () =>
                      void queryClient.prefetchQuery({
                        ...conversationChannelsQuery(`/api/v1/organizations/${orgId}`, agentId),
                        staleTime: 30_000,
                      })
                  : undefined,
            })),
        })),
        ...podGroups,
      ].filter((group) => group.items.length > 0),
      footer: agent
        ? {
            key: "agent-settings",
            label: "Agent settings",
            link: linkOptions({ to: "/dashboard/$orgId/agents/$id/configuration", params: agentParams }),
            icon: Settings2,
            active: rest === "configuration",
          }
        : undefined,
    };
  }

  const settingsMatch = /^\/dashboard\/([^/]+)\/settings(?:\/([^/]+))?/.exec(pathname);
  if (settingsMatch) {
    const [, orgId, subPage] = settingsMatch;
    const sections = visibleOrganizationSettingsSections(
      canManage,
      role === "OWNER" || role === "ADMIN",
      anomalies.settings,
    );
    const requested = subPage ?? search.tab;
    const activeKey = sections.some((section) => section.key === requested) ? requested : sections[0]?.key;
    return {
      title: "Settings",
      subtitle: selectedOrganization?.name,
      groups: [
        {
          key: "sections",
          items: sections.map((section) => ({
            key: section.key,
            label: section.label,
            link: linkOptions({
              to: "/dashboard/$orgId/settings",
              params: { orgId },
              search: { tab: section.key },
            }),
            icon: ORGANIZATION_SETTINGS_ICONS[section.key],
            active: section.key === activeKey,
          })),
        },
      ],
    };
  }

  return null;
}

function podNavGroup(
  pod: Agent,
  orgId: string,
  role: ReturnType<typeof useActiveOrgRole>["role"],
  activeTab: AgentPageTab | null,
  unusualActivity: boolean,
): NavGroup {
  const params = { orgId, id: pod.id };
  const settings = (section: "restore" | "profile") =>
    linkOptions({ to: "/dashboard/$orgId/agents/$id/configuration", params, search: { section } });
  const tabs = visibleAgentPageTabs(pod, role, unusualActivity);
  return {
    key: "pod",
    label: "Agent",
    hint: "Shared by every bot",
    items: [
      ...AGENT_POD_TABS.filter((tab) => tabs.includes(tab)).map((tab) => ({
        key: tab,
        label: AGENT_PAGE_TAB_LABELS[tab],
        link: linkOptions({ to: "/dashboard/$orgId/agents/$id", params, search: { tab } }),
        icon: AGENT_TAB_ICONS[tab],
        active: tab === activeTab,
      })),
      ...(canAgent(pod, "activity.read")
        ? [
            {
              key: "restore",
              label: configurationSectionLabel("restore"),
              link: settings("restore"),
              icon: AGENT_CONFIGURATION_ICONS.restore,
              active: false,
            },
          ]
        : []),
      { key: "size", label: "Size", link: settings("profile"), icon: Scaling, active: false },
    ],
  };
}

function platformPanel(
  pathname: string,
  requestedSection: string | null,
  viewerOnly: boolean,
): ContextPanelModel | null {
  const settingsSection: PlatformSettingsSectionKey =
    requestedSection && Object.hasOwn(PLATFORM_SETTINGS_SECTIONS, requestedSection)
      ? (requestedSection as PlatformSettingsSectionKey)
      : "agent-memory";
  if (pathname === `${PLATFORM_BASE}/settings`) {
    const sections = Object.entries(PLATFORM_SETTINGS_SECTIONS) as [
      PlatformSettingsSectionKey,
      (typeof PLATFORM_SETTINGS_SECTIONS)[PlatformSettingsSectionKey],
    ][];
    return {
      title: "Settings",
      subtitle: "Platform",
      groups: [
        {
          key: "settings",
          items: sections.map(([key, section]) => ({
            key,
            label: section.label,
            link: linkOptions({ to: "/dashboard/platform/settings", search: { section: key } }),
            icon: section.Icon,
            active: key === settingsSection,
          })),
        },
      ],
    };
  }
  const toItem = (page: (typeof PLATFORM_AREAS)[number]["pages"][number]): NavItem => {
    const active = isPlatformPageActive(pathname, page.to);
    return {
      key: page.key,
      label: page.label,
      link: linkOptions({ to: page.to }),
      icon: page.icon,
      active,
      // Platform settings' sections are listed whether or not you are on them, so each is
      // one click from anywhere in the area; one is selected only on the settings page.
      expanded: page.key === "settings",
      children:
        page.key === "settings"
          ? (
              Object.entries(PLATFORM_SETTINGS_SECTIONS) as [
                PlatformSettingsSectionKey,
                (typeof PLATFORM_SETTINGS_SECTIONS)[PlatformSettingsSectionKey],
              ][]
            ).map(([key, section]) => ({
              key,
              label: section.label,
              link: linkOptions({ to: "/dashboard/platform/settings", search: { section: key } }),
              icon: section.Icon,
              active: pathname === page.to && key === settingsSection,
            }))
          : undefined,
    };
  };

  // The rail picks the area, the panel lists that area's pages, styled like every other
  // panel. An area of one page needs no panel, as with the Organization's pages.
  const area = platformAreasFor(viewerOnly).find((candidate) =>
    candidate.pages.some((page) => isPlatformPageActive(pathname, page.to)),
  );
  if (!area || area.pages.length < 2) return null;
  return {
    title: area.label,
    subtitle: "Platform",
    groups: [{ key: area.key, items: area.pages.map((page) => toItem(page)) }],
  };
}
