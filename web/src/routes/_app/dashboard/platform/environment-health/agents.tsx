import { createFileRoute } from "@tanstack/react-router";

import { AgentsHealthPage } from "@/features/environment-health/components/agents-health-page";

function AgentsHealthRoute() {
  return <AgentsHealthPage />;
}

export const Route = createFileRoute("/_app/dashboard/platform/environment-health/agents")({
  component: AgentsHealthRoute,
  head: () => ({ meta: [{ title: "Environment Health: Agents | Agent Barn" }] }),
});
