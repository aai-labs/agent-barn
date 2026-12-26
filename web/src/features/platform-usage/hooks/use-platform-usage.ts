import { useQuery } from "@tanstack/react-query";

import { api } from "@/shared/api";
import { createQueryKeyStructure } from "@/shared/query-keys";

import { PlatformUsageSchema, type PlatformUsage, type UsagePeriod } from "../schemas";
import { usageWindowParams } from "../utils";

export const platformUsageKey = createQueryKeyStructure("platform-usage");

/** Spend, credit and balance per Organization and per owner, across the platform. */
export function usePlatformUsage(period: UsagePeriod, from: string | undefined, to: string | undefined) {
  const query = useQuery({
    queryKey: platformUsageKey.list({ filters: { period, from: from ?? null, to: to ?? null } }),
    queryFn: async () => {
      const params = usageWindowParams(period, from, to, new Date());
      return (await api.get<PlatformUsage>(`/api/v1/platform/usage?${params}`, { schema: PlatformUsageSchema })).data;
    },
  });
  return {
    usage: query.data,
    isLoading: query.isPending,
    isFetching: query.isFetching,
    error: query.error,
    refetch: query.refetch,
  };
}
