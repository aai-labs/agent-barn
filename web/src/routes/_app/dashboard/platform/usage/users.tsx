import { createFileRoute, retainSearchParams, stripSearchParams } from "@tanstack/react-router";
import { z } from "zod";

import { UsageUsersPage } from "@/features/platform-usage/components/usage-users-page";
import { USAGE_PERIOD_KEYS, usagePeriodSearch, usageUserSearch } from "@/features/platform-usage/search";

export const Route = createFileRoute("/_app/dashboard/platform/usage/users")({
  validateSearch: z.object({ ...usagePeriodSearch, ...usageUserSearch }),
  search: {
    middlewares: [
      retainSearchParams([...USAGE_PERIOD_KEYS]),
      stripSearchParams({ period: "month", user: "", spent: false } as const),
    ],
  },
  component: UsageUsersPage,
  head: () => ({ meta: [{ title: "Usage by User | Agent Barn" }] }),
});
