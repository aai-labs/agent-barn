import { useMutation, useQueryClient } from "@tanstack/react-query";

import { useOrganizationApiBase } from "@/features/organizations/hooks/use-organization-api-base";
import { api } from "@/shared/api";

import { type Agent, AgentSchema } from "../schemas";
import { agentsKey } from "../utils";

/**
 * Choose the storage size an Agent gets; null follows the platform default. A larger size, or one
 * it already has room for, changes at once and applies at its next start. A smaller one than it
 * has is refused (STORAGE_MOVE_REQUIRED, see `storageMoveRequired`) unless `moveData` confirms
 * that its files move, which stops it until they have: `storageMove` on the answer follows that.
 */
export function useSetAgentStorageSize() {
  const queryClient = useQueryClient();
  const orgApiBase = useOrganizationApiBase();

  return useMutation({
    mutationFn: async ({
      agentId,
      agentStorageSizeId,
      moveData = false,
    }: {
      agentId: string;
      agentStorageSizeId: string | null;
      moveData?: boolean;
    }) =>
      (
        await api.put<Agent>(
          `${orgApiBase}/agents/${agentId}/agent-storage-size`,
          moveData ? { agentStorageSizeId, moveData } : { agentStorageSizeId },
          { schema: AgentSchema },
        )
      ).data,
    onSuccess: (agent) => {
      queryClient.setQueryData(agentsKey.agent(agent.organizationId, agent.id), agent);
      void queryClient.invalidateQueries({ queryKey: agentsKey.lists() });
    },
  });
}

/** Carry on a move of an Agent's files that was interrupted, from where it stopped. */
export function useFinishStorageMove() {
  const queryClient = useQueryClient();
  const orgApiBase = useOrganizationApiBase();

  return useMutation({
    mutationFn: async (agentId: string) =>
      (await api.post<Agent>(`${orgApiBase}/agents/${agentId}/storage-move/finish`, undefined, { schema: AgentSchema }))
        .data,
    onSuccess: (agent) => {
      queryClient.setQueryData(agentsKey.agent(agent.organizationId, agent.id), agent);
      void queryClient.invalidateQueries({ queryKey: agentsKey.lists() });
    },
  });
}
