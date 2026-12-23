import { createFileRoute } from "@tanstack/react-router";

import { PlatformAdminOnly } from "@/auth/components/platform-admin-only";
import { AgentsHealthPage } from "@/features/environment-health/components/agents-health-page";

function AgentsHealthRoute() {
  return (
    <PlatformAdminOnly>
      <AgentsHealthPage />
    </PlatformAdminOnly>
  );
}

export const Route = createFileRoute("/_app/dashboard/platform/environment-health/agents")({
  component: AgentsHealthRoute,
  head: () => ({ meta: [{ title: "Environment Health: Agents | Agent Barn" }] }),
});
