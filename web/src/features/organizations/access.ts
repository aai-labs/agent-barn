import { redirect } from "@tanstack/react-router";

import type { CurrentUserContext } from "@/auth/schemas";

import { organizationLink } from "./links";
import { useOrgStore } from "./stores/org-store";

/** The Organization a page with none in its address works in: the one last used, else the first. */
export function activeOrganizationOf(user: CurrentUserContext) {
  const organizations = (user.organizationUsers ?? []).map((membership) => membership.organization);
  const stored = useOrgStore.getState().selectedByUser[user.id];
  return organizations.find((organization) => organization.id === stored) ?? organizations[0] ?? null;
}

/** Owners and Admins manage an Organization; a Platform admin manages every one. */
export function canManageOrganization(user: CurrentUserContext, orgId: string): boolean {
  if (user.isPlatformAdmin) return true;
  const role = user.organizationUsers?.find((membership) => membership.organizationId === orgId)?.role;
  return role === "OWNER" || role === "ADMIN";
}

/**
 * A `beforeLoad` guard for a page only Owners and Admins open. A Member who lands on it
 * (say, by switching Organizations while on it, which keeps the page) goes to the
 * Organization's home instead of a page the API would answer with 403.
 */
export function requireOrganizationManager({
  context,
  params,
}: {
  context: { user: CurrentUserContext };
  params: { orgId: string };
}) {
  if (!canManageOrganization(context.user, params.orgId)) {
    throw redirect({ ...organizationLink(params.orgId), replace: true });
  }
}
