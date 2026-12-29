import { createFileRoute } from "@tanstack/react-router";
import { z } from "zod";

import { AnomalySeveritySchema } from "@/features/anomalies/schemas";
import { REVIEW_PARAM_CHOICES } from "@/features/anomalies/utils";
import { oneOf, text } from "@/shared/search";

import { OrganizationAnomaliesPage } from "@/features/anomalies/components/organization-anomalies-page";

function OrganizationUnusualActivityPage() {
  return <OrganizationAnomaliesPage />;
}

export const Route = createFileRoute("/_app/dashboard/$orgId/unusual-activity")({
  validateSearch: z.object({
    agent: text,
    // No value lists what still needs review; `all` lists every status.
    status: oneOf(REVIEW_PARAM_CHOICES),
    severity: oneOf(AnomalySeveritySchema.options),
  }),
  component: OrganizationUnusualActivityPage,
  head: () => ({ meta: [{ title: "Unusual activity | Agent Barn" }] }),
});
