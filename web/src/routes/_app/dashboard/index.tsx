import { createFileRoute, redirect } from "@tanstack/react-router";

import { AuthLoadingFallback } from "@/auth/components/auth-loading-fallback";
import { NoOrganization } from "@/features/onboarding/components/no-organization";
import { onboardingQuery } from "@/features/onboarding/hooks/use-onboarding";
import { activeOrganizationOf } from "@/features/organizations/access";
import { PLATFORM_USAGE_PATH, isPlatformViewerOnly } from "@/features/platform-usage/access";

/**
 * The dashboard root has no Organization in its address, so it only sends people on: a
 * self-signed-up user who has not finished onboarding goes back to it, anyone with an
 * Organization goes into the one they last used, and a Platform admin with none lands in
 * Platform View (a Platform Viewer, on its Usage page). Whoever is left has no Organization, and the page says so.
 */
export const Route = createFileRoute("/_app/dashboard/")({
  // In the loader, not `beforeLoad`: the onboarding check waits on the API, and this
  // page's own waiting screen shows meanwhile.
  loader: async ({ context }) => {
    const { user, queryClient } = context;
    if (user.signedUpAt) {
      // An onboarding check that fails never keeps anyone out of the dashboard.
      const onboarding = await queryClient.ensureQueryData(onboardingQuery).catch(() => null);
      if (onboarding?.required) throw redirect({ to: "/onboarding", replace: true });
    }
    const organization = activeOrganizationOf(user);
    if (organization) throw redirect({ to: "/dashboard/$orgId", params: { orgId: organization.id }, replace: true });
    if (user.isPlatformAdmin) throw redirect({ to: "/dashboard/platform", replace: true });
    if (isPlatformViewerOnly(user)) throw redirect({ to: PLATFORM_USAGE_PATH, replace: true });
  },
  pendingComponent: () => <AuthLoadingFallback message="Loading your workspace…" />,
  pendingMs: 0,
  pendingMinMs: 0,
  component: NoOrganization,
});
