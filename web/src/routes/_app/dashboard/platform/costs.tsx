import { createFileRoute, stripSearchParams } from "@tanstack/react-router";
import { z } from "zod";

import { COST_SEARCH_DEFAULTS, costSearch } from "@/features/costs/search";
import { text } from "@/shared/search";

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
  // `orgName` rides with `orgId` so the picker can name the Organization before its list loads.
  validateSearch: z.object({ ...costSearch, orgId: text, orgName: text, agentId: text }),
  search: { middlewares: [stripSearchParams(COST_SEARCH_DEFAULTS)] },
  component: PlatformCostsRoute,
  head: () => ({ meta: [{ title: "Platform Costs | Agent Barn" }] }),
});
