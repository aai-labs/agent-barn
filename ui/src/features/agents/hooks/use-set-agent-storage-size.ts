"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";

import { useOrganizationApiBase } from "@/features/organizations/hooks/use-organization-api-base";
import { api } from "@/shared/api";

import { type Agent, AgentSchema } from "../schemas";
import { agentsKey } from "../utils";

/**
 * Choose the storage size an Agent gets; null follows the platform default. Never restarts the
 * Agent: its volume grows at its next start. A size smaller than it already has is refused.
 */
export function useSetAgentStorageSize() {
  const queryClient = useQueryClient();
  const orgApiBase = useOrganizationApiBase();

  return useMutation({
    mutationFn: async ({ agentId, agentStorageSizeId }: { agentId: string; agentStorageSizeId: string | null }) =>
      (
        await api.put<Agent>(
          `${orgApiBase}/agents/${agentId}/agent-storage-size`,
          { agentStorageSizeId },
          { schema: AgentSchema },
        )
      ).data,
    onSuccess: (agent) => {
      queryClient.setQueryData(agentsKey.detail(agent.id), agent);
      void queryClient.invalidateQueries({ queryKey: agentsKey.lists() });
    },
  });
}
