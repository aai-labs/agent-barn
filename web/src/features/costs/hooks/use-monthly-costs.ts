import { useQuery } from "@tanstack/react-query";

import { api } from "@/shared/api";

import { MonthlyCostListSchema, type MonthlyCost } from "../schemas";
import { costKey, costsPollingOptions, monthlyCostParams, type CostFilters } from "../utils";
import { organizationApiBase } from "@/features/organizations/api-base";
import { useActiveOrganizationId } from "@/features/organizations/hooks/use-active-organization-id";

/** Calendar-month totals for the Organization, under the page's filters.
 *
 *  Keyed on the params actually sent rather than the whole filter object, so
 *  moving the date range — which this read ignores — does not refetch it. */
export function useMonthlyCosts(filters: CostFilters) {
  const organizationId = useActiveOrganizationId();
  const params = monthlyCostParams(filters);
  const query = useQuery({
    queryKey: costKey.list({
      scope: { organizationId, view: "monthly" },
      filters: { params: params.toString() },
    }),
    queryFn: async () => {
      const response = await api.get<MonthlyCost[]>(
        `${organizationApiBase(organizationId)}/costs/monthly?${params.toString()}`,
        {
          schema: MonthlyCostListSchema,
        },
      );
      return response.data;
    },
    ...costsPollingOptions,
  });

  return {
    months: query.data ?? null,
    isLoading: query.isPending,
    error: query.error,
    refetch: query.refetch,
  };
}
