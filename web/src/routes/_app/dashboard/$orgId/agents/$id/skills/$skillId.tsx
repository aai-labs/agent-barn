import { createFileRoute } from "@tanstack/react-router";
import { AgentSkillDetailPage } from "@/features/agents/components/agent-skill-detail-page";

function AgentSkillDetailRoute() {
  const { id, skillId } = Route.useParams();
  return <AgentSkillDetailPage agentId={id} skillId={skillId} />;
}

export const Route = createFileRoute("/_app/dashboard/$orgId/agents/$id/skills/$skillId")({
  component: AgentSkillDetailRoute,
});
