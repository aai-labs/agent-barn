import { useQuery } from "@tanstack/react-query";
import { z } from "zod";

import { api } from "@/shared/api";
import { useOrganizationContext } from "@/features/organizations/providers/organization-provider";

import { SyncProviderSchema, type SyncProvider } from "../schemas";
import { syncProviderKey } from "../utils";
import { organizationApiBase } from "@/features/organizations/api-base";

export function useSyncProvidersQuery() {
  const { selectedOrganization } = useOrganizationContext();
  const organizationId = selectedOrganization?.id ?? "";

  const query = useQuery({
    queryKey: syncProviderKey.detail(organizationId),
    queryFn: async () => {
      const response = await api.get<SyncProvider[]>(`${organizationApiBase(organizationId)}/sync-providers`, {
        schema: z.array(SyncProviderSchema),
      });
      return response.data;
    },
    enabled: Boolean(organizationId),
  });

  return {
    providers: query.data,
    isLoading: query.isPending,
    error: query.error,
    refetch: query.refetch,
  };
}
