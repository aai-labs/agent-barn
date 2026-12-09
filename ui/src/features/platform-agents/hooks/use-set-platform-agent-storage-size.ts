"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";

import { api } from "@/shared/api";

import { PlatformAgentSchema, type PlatformAgent } from "../schemas";
import { platformAgentsKey } from "../utils";

/**
 * Override one Agent's storage size, locking it for its Organization, or null to clear the
 * override. A size smaller than it has is refused (STORAGE_MOVE_REQUIRED) unless `moveData`
 * confirms that its files move, stopping it until they have.
 */
export function useSetPlatformAgentStorageSize() {
  const queryClient = useQueryClient();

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
        await api.put<PlatformAgent>(
          `/api/v1/platform/agents/${agentId}/agent-storage-size`,
          moveData ? { agentStorageSizeId, moveData } : { agentStorageSizeId },
          { schema: PlatformAgentSchema },
        )
      ).data,
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: platformAgentsKey.all }),
  });
}

/** Carry on any Agent's interrupted storage move from where it stopped. */
export function useFinishPlatformStorageMove() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: async (agentId: string) =>
      (
        await api.post<PlatformAgent>(`/api/v1/platform/agents/${agentId}/storage-move/finish`, undefined, {
          schema: PlatformAgentSchema,
        })
      ).data,
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: platformAgentsKey.all }),
  });
}
