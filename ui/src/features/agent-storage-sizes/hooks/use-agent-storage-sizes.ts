"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import { api } from "@/shared/api";

import {
  AgentStorageEnforcementSchema,
  AgentStorageSizeListSchema,
  AgentStorageSizeSchema,
  type AgentStorageEnforcement,
  type AgentStorageSize,
  type AgentStorageSizeCreate,
  type AgentStorageSizeUpdate,
} from "../schemas";
import { agentStorageSizesKey } from "../utils";

const BASE = "/api/v1/platform/agent-storage-sizes";

/**
 * The Agent Storage Size catalog. Platform Administrators only. With an Organization, each
 * size's Agent counts are that Organization's.
 */
export function useAgentStorageSizes(organizationId?: string) {
  const query = useQuery({
    queryKey: organizationId
      ? agentStorageSizesKey.platformForOrganization(organizationId)
      : agentStorageSizesKey.platform,
    queryFn: async () =>
      (
        await api.get<AgentStorageSize[]>(BASE, {
          schema: AgentStorageSizeListSchema,
          params: organizationId ? { organization_id: organizationId } : undefined,
        })
      ).data,
  });
  return {
    sizes: query.data ?? [],
    isLoadingSizes: query.isPending,
    sizesError: query.error,
    reloadSizes: query.refetch,
  };
}

/** Create, edit and delete storage sizes. Each refreshes the catalog; failures are shown by the caller. */
export function useAgentStorageSizeActions() {
  const queryClient = useQueryClient();
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: agentStorageSizesKey.platform });
    // What each Organization can choose comes from the catalog, so a disabled size stops being offered.
    void queryClient.invalidateQueries({ queryKey: agentStorageSizesKey.organizations });
  };

  const create = useMutation({
    mutationFn: async (data: AgentStorageSizeCreate) =>
      (await api.post<AgentStorageSize>(BASE, data, { schema: AgentStorageSizeSchema })).data,
    onSuccess: (size) => {
      refresh();
      toast.success(`${size.name} added`);
    },
  });

  const update = useMutation({
    mutationFn: async ({ id, data }: { id: string; data: AgentStorageSizeUpdate }) =>
      (await api.patch<AgentStorageSize>(`${BASE}/${id}`, data, { schema: AgentStorageSizeSchema })).data,
    onSuccess: refresh,
  });

  const remove = useMutation({
    mutationFn: async (id: string) => {
      await api.delete(`${BASE}/${id}`);
    },
    onSuccess: refresh,
  });

  return { create, update, remove };
}

/** Whether the platform's storage holds each Agent to its size. Platform Administrators only. */
export function useAgentStorageEnforcement() {
  const query = useQuery({
    queryKey: agentStorageSizesKey.enforcement,
    queryFn: async () =>
      (
        await api.get<AgentStorageEnforcement>(`${BASE}/enforcement`, { schema: AgentStorageEnforcementSchema })
      ).data,
    // A deploy setting: it only changes with a deploy.
    staleTime: Infinity,
  });
  return { sizesEnforced: query.data?.sizesEnforced ?? null };
}
