"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";

import { api } from "@/shared/api";

import { PlatformAgentSchema, type PlatformAgent } from "../schemas";
import { platformAgentsKey } from "../utils";

/**
 * Override one Agent's storage size, locking it for its Organization, or null to clear the
 * override. Never restarts the Agent: its volume grows at its next start.
 */
export function useSetPlatformAgentStorageSize() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: async ({ agentId, agentStorageSizeId }: { agentId: string; agentStorageSizeId: string | null }) =>
      (
        await api.put<PlatformAgent>(
          `/api/v1/platform/agents/${agentId}/agent-storage-size`,
          { agentStorageSizeId },
          { schema: PlatformAgentSchema },
        )
      ).data,
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: platformAgentsKey.all }),
  });
}
