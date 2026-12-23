import { createFileRoute } from "@tanstack/react-router";

import { WorkflowsPage } from "@/features/workflows/components/workflows-page";

function OrganizationWorkflowsPage() {
  const { orgId } = Route.useParams();
  return <WorkflowsPage key={orgId} organizationId={orgId} />;
}

export const Route = createFileRoute("/_app/dashboard/$orgId/workflows")({
  component: OrganizationWorkflowsPage,
  head: () => ({ meta: [{ title: "Workflows | Agent Barn" }] }),
});
