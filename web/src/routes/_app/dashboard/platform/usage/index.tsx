import { createFileRoute, retainSearchParams, stripSearchParams } from "@tanstack/react-router";
import { z } from "zod";

import { UsageOverviewPage } from "@/features/platform-usage/components/usage-overview-page";
import { USAGE_PERIOD_KEYS, usagePeriodSearch } from "@/features/platform-usage/search";

export const Route = createFileRoute("/_app/dashboard/platform/usage/")({
  validateSearch: z.object({ ...usagePeriodSearch }),
  search: {
    middlewares: [retainSearchParams([...USAGE_PERIOD_KEYS]), stripSearchParams({ period: "month" } as const)],
  },
  component: UsageOverviewPage,
  head: () => ({ meta: [{ title: "Platform Usage | Agent Barn" }] }),
});
