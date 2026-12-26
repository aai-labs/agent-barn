import { createFileRoute, stripSearchParams } from "@tanstack/react-router";
import { z } from "zod";

import { PlatformUsagePage } from "@/features/platform-usage/components/platform-usage-page";
import { USAGE_PERIODS } from "@/features/platform-usage/schemas";
import { BILLING_FILTERS } from "@/features/platform-usage/utils";
import { flag, oneOf, oneOfOr, text, textOrEmpty } from "@/shared/search";

function PlatformUsageRoute() {
  return <PlatformUsagePage />;
}

const DEFAULTS = { period: "month", org: "", spent: false, user: "", userSpent: false } as const;

export const Route = createFileRoute("/_app/dashboard/platform/usage")({
  validateSearch: z.object({
    period: oneOfOr(USAGE_PERIODS, "month"),
    from: text,
    to: text,
    // The Organizations table: search, billing kind, and only those that spent.
    org: textOrEmpty,
    billing: oneOf(BILLING_FILTERS),
    spent: flag,
    // The Users table: search, and only those whose Organizations spent.
    user: textOrEmpty,
    userSpent: flag,
  }),
  search: { middlewares: [stripSearchParams(DEFAULTS)] },
  component: PlatformUsageRoute,
  head: () => ({ meta: [{ title: "Platform Usage | Agent Barn" }] }),
});
