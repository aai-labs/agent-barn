import { createFileRoute } from "@tanstack/react-router";

import { PlatformAdminOnly } from "@/auth/components/platform-admin-only";
import { EnvironmentHealthPage } from "@/features/environment-health/components/environment-health-page";

function EnvironmentHealthRoute() {
  return (
    <PlatformAdminOnly>
      <EnvironmentHealthPage />
    </PlatformAdminOnly>
  );
}

export const Route = createFileRoute("/_app/dashboard/platform/environment-health/")({
  component: EnvironmentHealthRoute,
  head: () => ({ meta: [{ title: "Environment Health | Agent Barn" }] }),
});
