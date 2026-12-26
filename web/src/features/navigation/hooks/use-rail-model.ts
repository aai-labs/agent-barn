import { linkOptions, useLocation } from "@tanstack/react-router";
import {
  ArrowLeft,
  ChartColumn,
  CreditCard,
  House,
  ListChecks,
  Receipt,
  Settings2,
  ShieldAlert,
  Target,
  Users,
  Workflow,
} from "lucide-react";

import { useOrganizationBilling } from "@/features/billing/hooks/use-organization-billing";
import { usePlatformView } from "@/features/organizations/hooks/use-platform-view";
import { useCurrentUser } from "@/auth/providers/user-context-provider";
import { isPlatformViewerOnly } from "@/features/platform-usage/access";
import { useAnomalyAvailability } from "@/features/anomalies/hooks/use-anomaly-availability";
import { useActiveOrgRole } from "@/features/organizations/hooks/use-active-org-role";
import { useAwaitingApprovals } from "@/features/workflows/hooks/use-workflow-runs";
import { waitsOnViewer } from "@/features/workflows/run-schemas";

import type { LinkTarget } from "@/shared/link";

import { isPlatformPageActive, platformAreasFor, type NavItem } from "../nav-model";

/** The Organization's pages the rail lists: each takes the Organization and nothing else. */
type OrganizationPage =
  | "/dashboard/$orgId/agents"
  | "/dashboard/$orgId/workflows"
  | "/dashboard/$orgId/costs"
  | "/dashboard/$orgId/kpis"
  | "/dashboard/$orgId/members"
  | "/dashboard/$orgId/tasks"
  | "/dashboard/$orgId/unusual-activity"
  | "/dashboard/$orgId/billing"
  | "/dashboard/$orgId/settings";

export type RailModel = {
  /** `platform` tints the rail: Platform View has a rail of its own. */
  tone: "neutral" | "platform";
  items: NavItem[];
  /**
   * The way back to the Organization from Platform View. Phones list it under More;
   * on desktop the path bar's switcher does this.
   */
  exit?: NavItem;
};

/**
 * The rail's destinations for the current route: the Organization's pages, or inside
 * Platform View Platform's own areas.
 */
export function useRailModel(): RailModel {
  const pathname = useLocation({ select: (location) => location.pathname });
  // Owners/admins (and platform admins) manage members and see org spend; plain members can't.
  const { canManage, role, selectedOrganization } = useActiveOrgRole();
  const anomalies = useAnomalyAvailability();
  // From the view you are in, which a page outside both (your Account) keeps.
  const isPlatformView = usePlatformView();
  const { user } = useCurrentUser();
  // A Platform Viewer's rail lists Usage alone; the route sends them nowhere else.
  const viewerOnly = isPlatformViewerOnly(user);
  // Only the owner buys credit, and only where this organization can.
  const { billing } = useOrganizationBilling(selectedOrganization?.id, {
    enabled: role === "OWNER" && !isPlatformView,
  });
  const orgId = selectedOrganization?.id;
  const orgBase = orgId ? `/dashboard/${orgId}` : "/dashboard";
  // With no Organization to be in, every destination is the dashboard's own page, which says so.
  const home = orgId ? linkOptions({ to: "/dashboard/$orgId", params: { orgId } }) : linkOptions({ to: "/dashboard" });
  const page = (to: OrganizationPage): LinkTarget => (orgId ? { to, params: { orgId } } : home);
  // Workflows belong to the Organization and are open to every Member. The badge counts
  // the approvals (commands and Approval steps) the viewer may decide.
  const inOrganization = Boolean(selectedOrganization) && !isPlatformView;
  // The rail is on every page, so its badge checks less often than the inbox itself.
  const awaiting = useAwaitingApprovals(undefined, inOrganization, 30_000);

  if (isPlatformView) {
    return {
      tone: "platform",
      items: platformAreasFor(viewerOnly).map((area) => ({
        key: area.key,
        label: area.label,
        link: linkOptions({ to: area.pages.find((page) => page.key === area.key)?.to ?? area.pages[0].to }),
        icon: area.icon,
        active: area.pages.some((page) => isPlatformPageActive(pathname, page.to)),
      })),
      // A Platform Viewer without an Organization has nowhere to go back to: the
      // dashboard would only send them to Usage again.
      exit:
        viewerOnly && !selectedOrganization
          ? undefined
          : {
              key: "exit",
              label: selectedOrganization?.name ?? "Organizations",
              link: home,
              icon: ArrowLeft,
              active: false,
            },
    };
  }

  const items: NavItem[] = [
    {
      key: "team",
      label: "Team",
      link: home,
      icon: House,
      // Agent pages belong to the team; Usage lives at /agents itself.
      active: pathname === orgBase || pathname.startsWith(`${orgBase}/agents/`),
    },
    {
      key: "usage",
      label: "Usage",
      link: page("/dashboard/$orgId/agents"),
      icon: ChartColumn,
      active: pathname === `${orgBase}/agents`,
    },
    {
      key: "workflows",
      label: "Workflows",
      link: page("/dashboard/$orgId/workflows"),
      icon: Workflow,
      active: pathname.startsWith(`${orgBase}/workflows`),
      // Only approvals this viewer may decide are waiting on them.
      badge: awaiting.data?.items.filter(waitsOnViewer).length || undefined,
    },
    // Costs and KPIs are owner/admin-only (their endpoints are gated too); hide them from members.
    ...(canManage
      ? [
          {
            key: "costs",
            label: "Costs",
            link: page("/dashboard/$orgId/costs"),
            icon: Receipt,
            active: pathname.startsWith(`${orgBase}/costs`),
          },
          {
            key: "kpis",
            label: "KPIs",
            link: page("/dashboard/$orgId/kpis"),
            icon: Target,
            active: pathname.startsWith(`${orgBase}/kpis`),
          },
          {
            key: "members",
            label: "Members",
            link: page("/dashboard/$orgId/members"),
            icon: Users,
            active: pathname.startsWith(`${orgBase}/members`),
          },
        ]
      : []),
    // Every member may open it: the list holds only Tasks of Agents they can see. After the
    // Owner/Admin pages, so a phone's bottom bar keeps its destinations.
    {
      key: "tasks",
      label: "Tasks",
      link: page("/dashboard/$orgId/tasks"),
      icon: ListChecks,
      active: pathname.startsWith(`${orgBase}/tasks`),
    },
    // Owners and Admins only, through anomaly.read; a Platform Administrator outside the
    // Organization has no access to it, unlike the Owner/Admin pages above. Only while the
    // checks are on for the platform and in the Organization's tier.
    ...(anomalies.activity
      ? [
          {
            key: "unusual-activity",
            // Short enough for the rail; the page it opens is titled Unusual activity.
            label: "Flagged",
            link: page("/dashboard/$orgId/unusual-activity"),
            icon: ShieldAlert,
            active: pathname.startsWith(`${orgBase}/unusual-activity`),
          },
        ]
      : []),
    ...(billing?.available || billing?.subscriptionsAvailable || billing?.subscription
      ? [
          {
            key: "billing",
            label: "Billing",
            link: page("/dashboard/$orgId/billing"),
            icon: CreditCard,
            active: pathname.startsWith(`${orgBase}/billing`),
          },
        ]
      : []),
    {
      key: "settings",
      label: "Settings",
      link: page("/dashboard/$orgId/settings"),
      icon: Settings2,
      active: pathname.startsWith(`${orgBase}/settings`),
    },
  ];

  return {
    tone: "neutral",
    items,
  };
}
