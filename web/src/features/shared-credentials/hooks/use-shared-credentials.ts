import { useQuery } from "@tanstack/react-query";

import { api } from "@/shared/api";

import { PaginatedSharedCredentialsSchema, type PaginatedSharedCredentials } from "../schemas";
import { SHARED_CREDENTIALS_PAGE_SIZE, sharedCredentialsKey } from "../utils";
import { organizationApiBase } from "@/features/organizations/api-base";
import { useActiveOrganizationId } from "@/features/organizations/hooks/use-active-organization-id";

export type SharedCredentialsFilters = {
  search?: string;
  provider?: string;
  page?: number;
  pageSize?: number;
};

export function useSharedCredentials(filters: SharedCredentialsFilters = {}) {
  const organizationId = useActiveOrganizationId();
  const { search, provider, page = 1, pageSize = SHARED_CREDENTIALS_PAGE_SIZE } = filters;

  const query = useQuery({
    queryKey: sharedCredentialsKey.list({ organizationId, filters: { search, provider, page, pageSize } }),
    queryFn: async () => {
      const params = new URLSearchParams();
      params.set("page", String(page));
      params.set("page_size", String(pageSize));
      if (search) params.set("search", search);
      if (provider) params.set("provider", provider);
      const response = await api.get<PaginatedSharedCredentials>(
        `${organizationApiBase(organizationId)}/shared-credentials?${params.toString()}`,
        { schema: PaginatedSharedCredentialsSchema },
      );
      return response.data;
    },
  });

  return {
    credentials: query.data?.items ?? [],
    total: query.data?.total ?? 0,
    page: query.data?.page ?? page,
    pageSize: query.data?.pageSize ?? pageSize,
    isLoading: query.isPending,
    error: query.error,
    refetch: query.refetch,
  };
}
