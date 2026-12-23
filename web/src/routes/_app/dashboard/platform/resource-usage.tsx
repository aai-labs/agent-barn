import { createFileRoute, stripSearchParams } from "@tanstack/react-router";

import { PlatformAdminOnly } from "@/auth/components/platform-admin-only";
import { PLATFORM_USAGE_SEARCH_DEFAULTS, platformUsageSearch } from "@/features/resource-usage/search";
import { PlatformResourceUsagePage } from "@/features/resource-usage/components/platform-resource-usage-page";

function PlatformResourceUsageRoute() {
  return (
    <PlatformAdminOnly>
      <PlatformResourceUsagePage />
    </PlatformAdminOnly>
  );
}

export const Route = createFileRoute("/_app/dashboard/platform/resource-usage")({
  validateSearch: platformUsageSearch,
  search: { middlewares: [stripSearchParams(PLATFORM_USAGE_SEARCH_DEFAULTS)] },
  component: PlatformResourceUsageRoute,
  head: () => ({ meta: [{ title: "Platform Resource Usage | Agent Barn" }] }),
});
