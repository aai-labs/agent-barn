import { createFileRoute } from "@tanstack/react-router";

import { PlatformAdminOnly } from "@/auth/components/platform-admin-only";
import { PlatformCostsPage } from "@/features/costs/components/platform-costs-page";

function PlatformCostsRoute() {
  return (
    <PlatformAdminOnly>
      <PlatformCostsPage />
    </PlatformAdminOnly>
  );
}

export const Route = createFileRoute("/_app/dashboard/platform/costs")({
  component: PlatformCostsRoute,
  head: () => ({ meta: [{ title: "Platform Costs | Agent Barn" }] }),
});
