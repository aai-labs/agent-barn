import { createFileRoute } from "@tanstack/react-router";

import { CostsPage } from "@/features/costs/components/costs-page";

function OrganizationCostsPage() {
  return <CostsPage />;
}

export const Route = createFileRoute("/_app/dashboard/$orgId/costs")({
  component: OrganizationCostsPage,
  head: () => ({ meta: [{ title: "Costs | Agent Barn" }] }),
});
