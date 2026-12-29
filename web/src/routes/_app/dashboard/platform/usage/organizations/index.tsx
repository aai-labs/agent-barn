import { createFileRoute, retainSearchParams, stripSearchParams } from "@tanstack/react-router";
import { z } from "zod";

import { UsageOrganizationsPage } from "@/features/platform-usage/components/usage-organizations-page";
import { USAGE_PERIOD_KEYS, usagePeriodSearch, usageOrganizationSearch } from "@/features/platform-usage/search";

export const Route = createFileRoute("/_app/dashboard/platform/usage/organizations/")({
  validateSearch: z.object({ ...usagePeriodSearch, ...usageOrganizationSearch }),
  search: {
    middlewares: [
      retainSearchParams([...USAGE_PERIOD_KEYS]),
      stripSearchParams({ period: "month", org: "", spent: false } as const),
    ],
  },
  component: UsageOrganizationsPage,
  head: () => ({ meta: [{ title: "Usage by Organization | Agent Barn" }] }),
});
