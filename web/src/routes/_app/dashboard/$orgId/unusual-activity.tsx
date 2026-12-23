import { createFileRoute } from "@tanstack/react-router";

import { OrganizationAnomaliesPage } from "@/features/anomalies/components/organization-anomalies-page";

function OrganizationUnusualActivityPage() {
  return <OrganizationAnomaliesPage />;
}

export const Route = createFileRoute("/_app/dashboard/$orgId/unusual-activity")({
  component: OrganizationUnusualActivityPage,
  head: () => ({ meta: [{ title: "Unusual activity | Agent Barn" }] }),
});
