import { createFileRoute } from "@tanstack/react-router";

import { AgentsOverviewPage } from "@/features/resource-usage/components/agents-overview-page";

function OrganizationAgentsPage() {
  return <AgentsOverviewPage />;
}

export const Route = createFileRoute("/_app/dashboard/$orgId/agents/")({
  component: OrganizationAgentsPage,
  head: () => ({ meta: [{ title: "Usage | Agent Barn" }] }),
});
