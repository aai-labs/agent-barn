import { useQuery } from "@tanstack/react-query";

import { api } from "@/shared/api";
import { useOrganizationApiBase } from "@/features/organizations/hooks/use-organization-api-base";

import { type Agent, type AgentIdleAutostop, AgentIdleAutostopSchema } from "../schemas";
import { agentsKey, canAgent } from "../utils";

/**
 * When the Agent would be stopped for being idle. Asked only where the answer can be a date:
 * a running Agent that is not a Bot, for someone who may read its activity.
 */
export function useAgentIdleAutostop(agent: Agent) {
  const orgApiBase = useOrganizationApiBase();
  const agentApiBase = `${orgApiBase}/agents/${agent.id}`;
  const query = useQuery({
    queryKey: agentsKey.idleAutostop(agent.id),
    queryFn: async () =>
      (
        await api.get<AgentIdleAutostop>(`${agentApiBase}/idle-autostop`, {
          schema: AgentIdleAutostopSchema,
        })
      ).data,
    enabled: agent.status === "RUNNING" && !agent.parentAgentId && canAgent(agent, "activity.read"),
    // Use moves the date; a few minutes behind is fine for a window counted in days.
    staleTime: 5 * 60_000,
    refetchInterval: 5 * 60_000,
  });
  return query.data?.stopsAfter ? query.data : null;
}
