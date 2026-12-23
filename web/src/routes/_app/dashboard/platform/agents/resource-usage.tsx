import { createFileRoute, stripSearchParams } from "@tanstack/react-router";

import { PlatformAdminOnly } from "@/auth/components/platform-admin-only";
import { PLATFORM_USAGE_SEARCH_DEFAULTS, platformUsageSearch } from "@/features/resource-usage/search";
import { PlatformResourceUsagePage } from "@/features/resource-usage/components/platform-resource-usage-page";

function AgentResourceUsageRoute() {
  return (
    <PlatformAdminOnly>
      <PlatformResourceUsagePage agentsOnly />
    </PlatformAdminOnly>
  );
}

export const Route = createFileRoute("/_app/dashboard/platform/agents/resource-usage")({
  validateSearch: platformUsageSearch,
  search: { middlewares: [stripSearchParams(PLATFORM_USAGE_SEARCH_DEFAULTS)] },
  component: AgentResourceUsageRoute,
  head: () => ({ meta: [{ title: "Agent Resource Usage | Agent Barn" }] }),
});
