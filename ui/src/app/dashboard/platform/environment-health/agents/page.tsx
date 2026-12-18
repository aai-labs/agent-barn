import { Metadata } from "next";

import { PlatformAdminOnly } from "@/auth/components/platform-admin-only";
import { AgentsHealthPage } from "@/features/environment-health/components/agents-health-page";

export const metadata: Metadata = {
  title: "Environment Health: Agents | Agent Barn",
};

export default function AgentsHealthRoute() {
  return (
    <PlatformAdminOnly>
      <AgentsHealthPage />
    </PlatformAdminOnly>
  );
}
