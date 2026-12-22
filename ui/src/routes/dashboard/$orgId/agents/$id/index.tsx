import { createFileRoute } from "@tanstack/react-router";
import { agentQuery } from "@/features/agents/hooks/use-agent";
import { warm } from "@/shared/query-client";
import { AgentDetailPage } from "@/features/agents/components/agent-detail-page";

function AgentPage() {
  const { id } = Route.useParams();
  return <AgentDetailPage agentId={id} />;
}

export const Route = createFileRoute("/dashboard/$orgId/agents/$id/")({
  loader: ({ params }) => warm(agentQuery(`/api/v1/organizations/${params.orgId}`, params.id)),
  component: AgentPage,
});
