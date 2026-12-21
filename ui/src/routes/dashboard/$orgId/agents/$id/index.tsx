import { createFileRoute } from "@tanstack/react-router";
import { AgentDetailPage } from "@/features/agents/components/agent-detail-page";

function AgentPage() {
  const { id } = Route.useParams();
  return <AgentDetailPage agentId={id} />;
}

export const Route = createFileRoute("/dashboard/$orgId/agents/$id/")({
  component: AgentPage,
});
