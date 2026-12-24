import { createFileRoute, stripSearchParams } from "@tanstack/react-router";
import { z } from "zod";

import { DEFAULT_OVERVIEW_PERIOD, OVERVIEW_PERIOD_VALUES } from "@/features/resource-usage/utils";
import { oneOfOr } from "@/shared/search";

import { AgentsOverviewPage } from "@/features/resource-usage/components/agents-overview-page";

function OrganizationAgentsPage() {
  return <AgentsOverviewPage />;
}

export const Route = createFileRoute("/_app/dashboard/$orgId/agents/")({
  validateSearch: z.object({ period: oneOfOr(OVERVIEW_PERIOD_VALUES, DEFAULT_OVERVIEW_PERIOD) }),
  search: { middlewares: [stripSearchParams({ period: DEFAULT_OVERVIEW_PERIOD })] },
  component: OrganizationAgentsPage,
  head: () => ({ meta: [{ title: "Usage | Agent Barn" }] }),
});
