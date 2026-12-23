import { createFileRoute } from "@tanstack/react-router";

import { EnvironmentHealthPage } from "@/features/environment-health/components/environment-health-page";

function EnvironmentHealthRoute() {
  return <EnvironmentHealthPage />;
}

export const Route = createFileRoute("/_app/dashboard/platform/environment-health/")({
  component: EnvironmentHealthRoute,
  head: () => ({ meta: [{ title: "Environment Health | Agent Barn" }] }),
});
