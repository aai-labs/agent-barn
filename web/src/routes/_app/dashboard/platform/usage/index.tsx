import { createFileRoute, stripSearchParams } from "@tanstack/react-router";
import { z } from "zod";

import { UsageOverviewPage } from "@/features/platform-usage/components/usage-overview-page";
import { usagePeriodSearch } from "@/features/platform-usage/search";

export const Route = createFileRoute("/_app/dashboard/platform/usage/")({
  validateSearch: z.object({ ...usagePeriodSearch }),
  search: { middlewares: [stripSearchParams({ period: "month" } as const)] },
  component: UsageOverviewPage,
  head: () => ({ meta: [{ title: "Platform Usage | Agent Barn" }] }),
});
