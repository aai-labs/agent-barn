import { useEffect } from "react";

import { useActiveOrgRole } from "./use-active-org-role";
import { useNavigate } from "@tanstack/react-router";
import { organizationLink } from "../links";

/**
 * Guards an owner/admin-only page. A member who lands on it — e.g. by switching orgs while
 * viewing it (the switcher preserves the sub-page), which the API would answer with 403 —
 * is redirected to that org's dashboard home instead of hitting a dead-end with no nav out.
 * Returns whether the user may view the page, so callers can render nothing meanwhile.
 */
export function useRequireOrgManager(): boolean {
  const navigate = useNavigate();
  const { canManage, selectedOrganization } = useActiveOrgRole();

  useEffect(() => {
    if (selectedOrganization && !canManage) {
      void navigate({ ...organizationLink(selectedOrganization.id), replace: true });
    }
  }, [canManage, selectedOrganization, navigate]);

  return canManage;
}
