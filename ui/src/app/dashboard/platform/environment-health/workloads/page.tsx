import { Metadata } from "next";

import { PlatformAdminOnly } from "@/auth/components/platform-admin-only";
import { WorkloadsHealthPage } from "@/features/environment-health/components/workloads-health-page";

export const metadata: Metadata = {
  title: "Environment Health: Workloads | Agent Barn",
};

export default function WorkloadsHealthRoute() {
  return (
    <PlatformAdminOnly>
      <WorkloadsHealthPage />
    </PlatformAdminOnly>
  );
}
