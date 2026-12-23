import { createFileRoute } from "@tanstack/react-router";

import { OrganizationTasksPage } from "@/features/tasks/components/organization-tasks-page";

function OrganizationTasksRoute() {
  return <OrganizationTasksPage />;
}

export const Route = createFileRoute("/_app/dashboard/$orgId/tasks")({
  component: OrganizationTasksRoute,
  head: () => ({ meta: [{ title: "Tasks | Agent Barn" }] }),
});
