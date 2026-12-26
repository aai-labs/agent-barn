import { createFileRoute, stripSearchParams } from "@tanstack/react-router";
import { z } from "zod";

import { PlatformUsagePage } from "@/features/platform-usage/components/platform-usage-page";
import { USAGE_PERIODS } from "@/features/platform-usage/schemas";
import { oneOfOr, text } from "@/shared/search";

function PlatformUsageRoute() {
  return <PlatformUsagePage />;
}

export const Route = createFileRoute("/_app/dashboard/platform/usage")({
  validateSearch: z.object({ period: oneOfOr(USAGE_PERIODS, "month"), from: text, to: text }),
  search: { middlewares: [stripSearchParams({ period: "month" })] },
  component: PlatformUsageRoute,
  head: () => ({ meta: [{ title: "Platform Usage | Agent Barn" }] }),
});
