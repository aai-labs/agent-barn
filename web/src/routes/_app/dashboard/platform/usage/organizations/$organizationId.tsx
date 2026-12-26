import { createFileRoute, stripSearchParams } from "@tanstack/react-router";
import { z } from "zod";

import { UsageOrganizationPage } from "@/features/platform-usage/components/usage-organization-page";
import { usagePeriodSearch } from "@/features/platform-usage/search";

export const Route = createFileRoute("/_app/dashboard/platform/usage/organizations/$organizationId")({
  validateSearch: z.object({ ...usagePeriodSearch }),
  search: { middlewares: [stripSearchParams({ period: "month" } as const)] },
  component: UsageOrganizationPage,
  head: () => ({ meta: [{ title: "Organization usage | Agent Barn" }] }),
});
