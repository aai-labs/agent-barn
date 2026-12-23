import { createFileRoute, stripSearchParams } from "@tanstack/react-router";
import { z } from "zod";

import { COST_SEARCH_DEFAULTS, costSearch } from "@/features/costs/search";
import { text } from "@/shared/search";

import { CostsPage } from "@/features/costs/components/costs-page";

function OrganizationCostsPage() {
  return <CostsPage />;
}

export const Route = createFileRoute("/_app/dashboard/$orgId/costs")({
  validateSearch: z.object({ ...costSearch, agentId: text }),
  search: { middlewares: [stripSearchParams(COST_SEARCH_DEFAULTS)] },
  component: OrganizationCostsPage,
  head: () => ({ meta: [{ title: "Costs | Agent Barn" }] }),
});
