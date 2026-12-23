import { createFileRoute, useNavigate } from "@tanstack/react-router";
import { useEffect } from "react";

import { AuthLoadingFallback } from "@/auth/components/auth-loading-fallback";
import { useCurrentUser } from "@/auth/providers/user-context-provider";
import { NoOrganization } from "@/features/onboarding/components/no-organization";
import { useOnboarding } from "@/features/onboarding/hooks/use-onboarding";
import { useOrganizationContext } from "@/features/organizations/providers/organization-provider";

/**
 * The dashboard root has no org in its URL. Resolve the active org and redirect into
 * org view. Platform admins with no available org land in Platform View; anyone else
 * without one sees a read-only access message. A self-signed-up user who has
 * not finished onboarding goes back to it.
 */
function DashboardIndexPage() {
  const navigate = useNavigate();
  const { user } = useCurrentUser();
  const { selectedOrganization } = useOrganizationContext();
  const signedUp = Boolean(user.signedUpAt);
  const { onboarding, isLoadingOnboarding } = useOnboarding({ enabled: signedUp });

  useEffect(() => {
    // An onboarding check that fails never keeps anyone out of the dashboard.
    if (isLoadingOnboarding) return;
    if (onboarding?.required) {
      void navigate({ to: "/onboarding", replace: true });
    } else if (selectedOrganization) {
      void navigate({ to: "/dashboard/$orgId", params: { orgId: selectedOrganization.id }, replace: true });
    } else if (user.isPlatformAdmin) {
      void navigate({ to: "/dashboard/platform", replace: true });
    }
  }, [isLoadingOnboarding, onboarding?.required, selectedOrganization, user.isPlatformAdmin, navigate]);

  if (!isLoadingOnboarding && !onboarding?.required && !selectedOrganization && !user.isPlatformAdmin) {
    return <NoOrganization />;
  }
  return <AuthLoadingFallback message="Loading your workspace…" />;
}

export const Route = createFileRoute("/_app/dashboard/")({
  component: DashboardIndexPage,
});
