import { createFileRoute } from "@tanstack/react-router";
import { z } from "zod";
import { text } from "@/shared/search";
import { AgentSkillDetailPage } from "@/features/agents/components/agent-skill-detail-page";

function AgentSkillDetailRoute() {
  const { id, skillId } = Route.useParams();
  const { edit } = Route.useSearch();
  return <AgentSkillDetailPage agentId={id} skillId={skillId} autoOpenEditor={edit === "1"} />;
}

export const Route = createFileRoute("/_app/dashboard/$orgId/agents/$id/skills/$skillId")({
  validateSearch: z.object({ edit: text }),
  component: AgentSkillDetailRoute,
});
