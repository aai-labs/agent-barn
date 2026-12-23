import { createFileRoute } from "@tanstack/react-router";

import { StorageHealthPage } from "@/features/environment-health/components/storage-health-page";

function StorageHealthRoute() {
  return <StorageHealthPage />;
}

export const Route = createFileRoute("/_app/dashboard/platform/environment-health/storage")({
  component: StorageHealthRoute,
  head: () => ({ meta: [{ title: "Environment Health: Storage | Agent Barn" }] }),
});
