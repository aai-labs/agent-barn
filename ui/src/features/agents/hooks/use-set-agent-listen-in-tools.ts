"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";

import { useOrganizationApiBase } from "@/features/organizations/hooks/use-organization-api-base";
import { api } from "@/shared/api";

import { type Agent, AgentSchema } from "../schemas";
import { agentsKey } from "../utils";

/**
 * Set the tools an Agent's listen-in turns may use from its next start: null for every tool,
 * a list for only those. Never restarts the Agent: a running one reports
 * `pendingListenInTools` until its next start.
 */
export function useSetAgentListenInTools() {
  const queryClient = useQueryClient();
  const orgApiBase = useOrganizationApiBase();

  return useMutation({
    mutationFn: async ({
      agentId,
      allowedTools,
    }: {
      agentId: string;
      allowedTools: string[] | null;
    }) =>
      (
        await api.put<Agent>(
          `${orgApiBase}/agents/${agentId}/listen-in-tools`,
          { allowedTools },
          { schema: AgentSchema },
        )
      ).data,
    onSuccess: (agent) => {
      queryClient.setQueryData(agentsKey.detail(agent.id), agent);
      void queryClient.invalidateQueries({ queryKey: agentsKey.lists() });
    },
  });
}
