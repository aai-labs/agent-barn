import { createFileRoute } from "@tanstack/react-router";

import { PlatformAdminOnly } from "@/auth/components/platform-admin-only";
import { StorageHealthPage } from "@/features/environment-health/components/storage-health-page";

function StorageHealthRoute() {
  return (
    <PlatformAdminOnly>
      <StorageHealthPage />
    </PlatformAdminOnly>
  );
}

export const Route = createFileRoute("/_app/dashboard/platform/environment-health/storage")({
  component: StorageHealthRoute,
  head: () => ({ meta: [{ title: "Environment Health: Storage | Agent Barn" }] }),
});
