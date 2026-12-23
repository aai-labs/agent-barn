import { createFileRoute } from "@tanstack/react-router";

import { PlatformAdminOnly } from "@/auth/components/platform-admin-only";
import { PlatformResourceUsagePage } from "@/features/resource-usage/components/platform-resource-usage-page";

function AgentResourceUsageRoute() {
  return (
    <PlatformAdminOnly>
      <PlatformResourceUsagePage agentsOnly />
    </PlatformAdminOnly>
  );
}

export const Route = createFileRoute("/_app/dashboard/platform/agents/resource-usage")({
  component: AgentResourceUsageRoute,
  head: () => ({ meta: [{ title: "Agent Resource Usage | Agent Barn" }] }),
});
