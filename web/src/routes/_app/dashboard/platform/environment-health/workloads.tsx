import { createFileRoute } from "@tanstack/react-router";

import { WorkloadsHealthPage } from "@/features/environment-health/components/workloads-health-page";

function WorkloadsHealthRoute() {
  return <WorkloadsHealthPage />;
}

export const Route = createFileRoute("/_app/dashboard/platform/environment-health/workloads")({
  component: WorkloadsHealthRoute,
  head: () => ({ meta: [{ title: "Environment Health: Workloads | Agent Barn" }] }),
});
