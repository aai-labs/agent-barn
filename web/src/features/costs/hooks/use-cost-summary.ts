import { useQuery } from "@tanstack/react-query";

import { api } from "@/shared/api";

import { CostSummarySchema, type CostSummary } from "../schemas";
import { costFilterParams, costKey, costsPollingOptions, type CostFilters } from "../utils";
import { organizationApiBase } from "@/features/organizations/api-base";
import { useActiveOrganizationId } from "@/features/organizations/hooks/use-active-organization-id";

export function useCostSummary(filters: CostFilters) {
  const organizationId = useActiveOrganizationId();
  const query = useQuery({
    queryKey: costKey.list({ scope: { organizationId, view: "summary" }, filters }),
    queryFn: async () => {
      const response = await api.get<CostSummary>(
        `${organizationApiBase(organizationId)}/costs/summary?${costFilterParams(filters).toString()}`,
        { schema: CostSummarySchema },
      );
      return response.data;
    },
    ...costsPollingOptions,
  });

  return {
    summary: query.data ?? null,
    isLoading: query.isPending,
    error: query.error,
    refetch: query.refetch,
  };
}
