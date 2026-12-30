import { useQuery } from "@tanstack/react-query";

import { organizationApiBase } from "@/features/organizations/api-base";
import { useOrganizationContext } from "@/features/organizations/providers/organization-provider";
import { api } from "@/shared/api";

import { NetworkDestinationsSchema, type NetworkDestinations } from "../schemas";
import { networkAccessKey } from "../utils";

/** Where the active Organization's Agents connected, most recent first. */
export function useNetworkDestinations() {
  const { selectedOrganization } = useOrganizationContext();
  const organizationId = selectedOrganization?.id ?? "";

  const query = useQuery({
    queryKey: networkAccessKey.destinations(organizationId),
    queryFn: async () => {
      const response = await api.get<NetworkDestinations>(
        `${organizationApiBase(organizationId)}/network-access/destinations`,
        { schema: NetworkDestinationsSchema },
      );
      return response.data;
    },
    enabled: Boolean(organizationId),
  });

  return {
    destinations: query.data,
    isLoading: query.isPending,
    error: query.error,
    refetch: query.refetch,
  };
}
