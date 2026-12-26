import { createFileRoute } from "@tanstack/react-router";
import { AgentSkillNewPage } from "@/features/agents/components/agent-skill-new-page";

function AgentSkillNewRoute() {
  const { id } = Route.useParams();
  return <AgentSkillNewPage agentId={id} />;
}

export const Route = createFileRoute("/_app/dashboard/$orgId/agents/$id/skills/new")({
  component: AgentSkillNewRoute,
});
