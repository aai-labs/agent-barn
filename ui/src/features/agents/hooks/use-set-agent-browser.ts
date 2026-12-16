"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";

import { useOrganizationApiBase } from "@/features/organizations/hooks/use-organization-api-base";
import { api } from "@/shared/api";

import { type Agent, AgentSchema } from "../schemas";
import { agentsKey } from "../utils";

/**
 * Turn Browser on or off for an Agent's next start. Never restarts the Agent: a running one
 * reports `pendingBrowser` until its next start.
 */
export function useSetAgentBrowser() {
  const queryClient = useQueryClient();
  const orgApiBase = useOrganizationApiBase();

  return useMutation({
    mutationFn: async ({
      agentId,
      enabled,
    }: {
      agentId: string;
      enabled: boolean;
    }) =>
      (
        await api.put<Agent>(
          `${orgApiBase}/agents/${agentId}/browser`,
          { enabled },
          { schema: AgentSchema },
        )
      ).data,
    onSuccess: (agent) => {
      queryClient.setQueryData(agentsKey.detail(agent.id), agent);
      void queryClient.invalidateQueries({ queryKey: agentsKey.lists() });
    },
  });
}
