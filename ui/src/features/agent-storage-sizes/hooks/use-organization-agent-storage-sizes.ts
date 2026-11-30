"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { useOrganizationContext } from "@/features/organizations/providers/organization-provider";
import { PlatformOrganizationSchema, type PlatformOrganization } from "@/features/organizations/schemas";
import { platformOrganizationsKey } from "@/features/organizations/utils";
import { api } from "@/shared/api";

import { OrganizationAgentStorageSizesSchema, type OrganizationAgentStorageSizes } from "../schemas";
import { agentStorageSizesKey } from "../utils";

/** The storage sizes the active Organization's Agents may be given, the default first. Any member may read it. */
export function useOrganizationAgentStorageSizes() {
  const { selectedOrganization } = useOrganizationContext();
  const organizationId = selectedOrganization?.id ?? "";
  const query = useQuery({
    queryKey: agentStorageSizesKey.organization(organizationId),
    queryFn: async () =>
      (
        await api.get<OrganizationAgentStorageSizes>(
          `/api/v1/organizations/${organizationId}/agent-storage-sizes`,
          { schema: OrganizationAgentStorageSizesSchema },
        )
      ).data,
    // Changes only when a Platform Administrator changes the catalog or the allowed set.
    staleTime: 60_000,
    enabled: !!organizationId,
  });
  return {
    storageSizes: query.data ?? null,
    isLoadingStorageSizes: query.isPending,
    storageSizesError: query.error,
  };
}

/**
 * Set the storage sizes an Organization may choose beyond the default; empty means it cannot
 * choose. Platform Administrators only. Failures are left to the caller to show inline.
 */
export function useSetOrganizationAgentStorageSizes(organizationId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (agentStorageSizeIds: string[]) =>
      (
        await api.put<PlatformOrganization>(
          `/api/v1/platform/organizations/${organizationId}/agent-storage-sizes`,
          { agentStorageSizeIds },
          { schema: PlatformOrganizationSchema },
        )
      ).data,
    onSuccess: (organization) => {
      queryClient.setQueryData(platformOrganizationsKey.detail(organizationId), organization);
      void queryClient.invalidateQueries({ queryKey: platformOrganizationsKey.lists() });
      void queryClient.invalidateQueries({ queryKey: agentStorageSizesKey.organization(organizationId) });
    },
  });
}
