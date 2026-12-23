import { createFileRoute } from "@tanstack/react-router";

import { KpisPage } from "@/features/business-value/components/kpis-page";

function OrganizationKpisPage() {
  return <KpisPage />;
}

export const Route = createFileRoute("/_app/dashboard/$orgId/kpis")({
  component: OrganizationKpisPage,
  head: () => ({ meta: [{ title: "KPIs | Agent Barn" }] }),
});
