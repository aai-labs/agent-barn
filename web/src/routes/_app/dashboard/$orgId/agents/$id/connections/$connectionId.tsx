import { createFileRoute } from "@tanstack/react-router";
import { AgentCommunicationConnectionDetailPage } from "@/features/agents/components/agent-communication-connection-detail-page";

function AgentCommunicationConnectionDetailRoute() {
  const { id, connectionId } = Route.useParams();
  return <AgentCommunicationConnectionDetailPage agentId={id} connectionId={connectionId} />;
}

export const Route = createFileRoute("/_app/dashboard/$orgId/agents/$id/connections/$connectionId")({
  component: AgentCommunicationConnectionDetailRoute,
});
