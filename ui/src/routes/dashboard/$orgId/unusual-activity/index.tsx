import { createFileRoute } from "@tanstack/react-router";

import { OrganizationAnomaliesPage } from "@/features/anomalies/components/organization-anomalies-page";

function OrganizationUnusualActivityPage() {
  return <OrganizationAnomaliesPage />;
}

export const Route = createFileRoute("/dashboard/$orgId/unusual-activity/")({
  component: OrganizationUnusualActivityPage,
  head: () => ({ meta: [{ title: "Unusual activity | Agent Barn" }] }),
});
