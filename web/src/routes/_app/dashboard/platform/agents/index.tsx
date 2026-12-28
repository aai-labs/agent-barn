import { createFileRoute } from "@tanstack/react-router";

import { PlatformAgentsPage } from "@/features/platform-agents/components/platform-agents-page";

function PlatformAgentsRoute() {
  return <PlatformAgentsPage />;
}

export const Route = createFileRoute("/_app/dashboard/platform/agents/")({
  component: PlatformAgentsRoute,
  head: () => ({ meta: [{ title: "Platform Agents | Agent Barn" }] }),
});
