import { useQuery } from "@tanstack/react-query";

import { api } from "@/shared/api";

import { MonthlyUsageSchema, type MonthlyUsage } from "../schemas";
import { platformUsageKey } from "./use-platform-usage";

/** The last 12 months of spend, stacked by the Organizations that spent most. */
export function useMonthlyUsage() {
  const query = useQuery({
    queryKey: platformUsageKey.list({ scope: { view: "monthly" } }),
    queryFn: async () =>
      (await api.get<MonthlyUsage>("/api/v1/platform/usage/monthly", { schema: MonthlyUsageSchema })).data,
  });
  return { monthly: query.data, isLoading: query.isPending, error: query.error, refetch: query.refetch };
}
