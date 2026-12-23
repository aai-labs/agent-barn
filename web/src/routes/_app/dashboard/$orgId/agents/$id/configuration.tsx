import { createFileRoute } from "@tanstack/react-router";
import { AgentConfigurationPage } from "@/features/agents/components/agent-configuration-page";

function AgentConfigurationRoute() {
  const { id } = Route.useParams();
  return <AgentConfigurationPage agentId={id} />;
}

export const Route = createFileRoute("/_app/dashboard/$orgId/agents/$id/configuration")({
  component: AgentConfigurationRoute,
});
