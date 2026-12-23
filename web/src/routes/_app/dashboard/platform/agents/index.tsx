import { createFileRoute } from "@tanstack/react-router";

import { PlatformAdminOnly } from "@/auth/components/platform-admin-only";
import { PlatformAgentsPage } from "@/features/platform-agents/components/platform-agents-page";

function PlatformAgentsRoute() {
  return (
    <PlatformAdminOnly>
      <PlatformAgentsPage />
    </PlatformAdminOnly>
  );
}

export const Route = createFileRoute("/_app/dashboard/platform/agents/")({
  component: PlatformAgentsRoute,
  head: () => ({ meta: [{ title: "Platform Agents | Agent Barn" }] }),
});
