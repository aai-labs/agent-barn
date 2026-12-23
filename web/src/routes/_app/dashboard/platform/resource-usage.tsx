import { createFileRoute } from "@tanstack/react-router";

import { PlatformAdminOnly } from "@/auth/components/platform-admin-only";
import { PlatformResourceUsagePage } from "@/features/resource-usage/components/platform-resource-usage-page";

function PlatformResourceUsageRoute() {
  return (
    <PlatformAdminOnly>
      <PlatformResourceUsagePage />
    </PlatformAdminOnly>
  );
}

export const Route = createFileRoute("/_app/dashboard/platform/resource-usage")({
  component: PlatformResourceUsageRoute,
  head: () => ({ meta: [{ title: "Platform Resource Usage | Agent Barn" }] }),
});
