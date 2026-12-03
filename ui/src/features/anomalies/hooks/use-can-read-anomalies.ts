"use client";

import { useActiveOrgRole } from "@/features/organizations/hooks/use-active-org-role";

/**
 * Whether the viewer may see the active Organization's unusual activity: its Owners and
 * Admins, through anomaly.read. Not a Platform Administrator outside it, unlike
 * `useActiveOrgRole().canManage`: the API grants them nothing here.
 */
export function useCanReadAnomalies(): boolean {
  const { role, selectedOrganization } = useActiveOrgRole();
  return !!selectedOrganization && (role === "OWNER" || role === "ADMIN");
}
