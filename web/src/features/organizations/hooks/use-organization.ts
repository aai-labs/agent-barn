import { queryOptions, useQuery } from "@tanstack/react-query";

import { api } from "@/shared/api";
import { WARM_STALE_MS } from "@/shared/query-client";

import { type Organization, OrganizationSchema } from "../schemas";
import { organizationsKey } from "../utils";

export function organizationQuery(organizationId: string) {
  return queryOptions({
    queryKey: organizationsKey.detail(organizationId),
    staleTime: WARM_STALE_MS,
    queryFn: async () => {
      const response = await api.get<Organization>(`/api/v1/organizations/${organizationId}`, {
        schema: OrganizationSchema,
      });
      return response.data;
    },
  });
}

export function useOrganization(organizationId: string) {
  const query = useQuery({ ...organizationQuery(organizationId), enabled: !!organizationId });

  return {
    organization: query.data ?? null,
    isLoading: query.isPending,
    isFetching: query.isFetching,
    error: query.error,
    refetch: query.refetch,
  };
}
