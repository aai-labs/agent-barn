import { createFileRoute } from "@tanstack/react-router";

import { PlatformAdminOnly } from "@/auth/components/platform-admin-only";
import { WorkloadsHealthPage } from "@/features/environment-health/components/workloads-health-page";

function WorkloadsHealthRoute() {
  return (
    <PlatformAdminOnly>
      <WorkloadsHealthPage />
    </PlatformAdminOnly>
  );
}

export const Route = createFileRoute("/_app/dashboard/platform/environment-health/workloads")({
  component: WorkloadsHealthRoute,
  head: () => ({ meta: [{ title: "Environment Health: Workloads | Agent Barn" }] }),
});
