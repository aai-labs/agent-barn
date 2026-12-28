import { keepPreviousData, useQuery } from "@tanstack/react-query";

import { api } from "@/shared/api";
import { createQueryKeyStructure } from "@/shared/query-keys";

import {
  OrganizationDetailSchema,
  type OrganizationDetail,
  PlatformUsageSchema,
  type PlatformUsage,
  type UsagePeriod,
} from "../schemas";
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
    // A new period keeps the figures on screen, and the controls with them, until it lands.
    placeholderData: keepPreviousData,
  });
  return {
    usage: query.data,
    isLoading: query.isPending,
    isFetching: query.isFetching,
    error: query.error,
    refetch: query.refetch,
  };
}

/** One Organization's usage: its figures, spend per month by Agent, per Agent and model, and credit history. */
export function useOrganizationUsage(
  organizationId: string,
  period: UsagePeriod,
  from: string | undefined,
  to: string | undefined,
) {
  const query = useQuery({
    queryKey: platformUsageKey.list({
      scope: { organizationId },
      filters: { period, from: from ?? null, to: to ?? null },
    }),
    queryFn: async () => {
      const params = usageWindowParams(period, from, to, new Date());
      return (
        await api.get<OrganizationDetail>(`/api/v1/platform/usage/organizations/${organizationId}?${params}`, {
          schema: OrganizationDetailSchema,
        })
      ).data;
    },
    // Keep this Organization's figures while another period loads, never another's.
    placeholderData: (previous, previousQuery) => {
      const scope = previousQuery?.queryKey[2] as { organizationId?: string } | undefined;
      return scope?.organizationId === organizationId ? previous : undefined;
    },
  });
  return {
    detail: query.data,
    isLoading: query.isPending,
    isFetching: query.isFetching,
    error: query.error,
    refetch: query.refetch,
  };
}
