import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { organizationApiBase } from "@/features/organizations/api-base";
import { useOrganizationContext } from "@/features/organizations/providers/organization-provider";
import { api } from "@/shared/api";

import { NetworkAccessSchema, type NetworkAccess, type NetworkAccessMode } from "../schemas";
import { networkAccessKey } from "../utils";

/** The active Organization's network access mode, and the Agents that need a restart to follow it. */
export function useNetworkAccess() {
  const { selectedOrganization } = useOrganizationContext();
  const organizationId = selectedOrganization?.id ?? "";

  const query = useQuery({
    queryKey: networkAccessKey.settings(organizationId),
    queryFn: async () => {
      const response = await api.get<NetworkAccess>(`${organizationApiBase(organizationId)}/network-access`, {
        schema: NetworkAccessSchema,
      });
      return response.data;
    },
    enabled: Boolean(organizationId),
  });

  return {
    networkAccess: query.data,
    isLoading: query.isPending,
    error: query.error,
    refetch: query.refetch,
  };
}

export function useUpdateNetworkAccess() {
  const { selectedOrganization } = useOrganizationContext();
  const queryClient = useQueryClient();
  const organizationId = selectedOrganization?.id ?? "";

  return useMutation({
    mutationFn: async (mode: NetworkAccessMode) => {
      const response = await api.put<NetworkAccess>(
        `${organizationApiBase(organizationId)}/network-access`,
        { mode },
        { schema: NetworkAccessSchema },
      );
      return response.data;
    },
    onSuccess: (networkAccess) => {
      queryClient.setQueryData(networkAccessKey.settings(organizationId), networkAccess);
    },
  });
}
