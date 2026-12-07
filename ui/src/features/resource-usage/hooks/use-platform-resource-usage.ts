"use client";

import { useQuery } from "@tanstack/react-query";

import { api } from "@/shared/api";

import { PlatformResourceUsageSchema, type PlatformResourceUsage, type ResourceUsageRange } from "../schemas";
import { RESOURCE_USAGE_REFETCH_MS, resourceUsageKey } from "../utils";

/**
 * CPU and memory of every Agent's container across all Organizations, or one
 * Organization's when it is given. Platform Administrators only.
 *
 * A range change keeps the last answer for the same Organization on screen while the new
 * range loads, so the table stays mounted and its opened rows stay open. A different
 * Organization starts from a skeleton rather than briefly showing another's Agents.
 */
export function usePlatformResourceUsage(range: ResourceUsageRange, organizationId: string | null) {
  const query = useQuery({
    queryKey: resourceUsageKey.platform(range, organizationId),
    queryFn: async () => {
      const params = new URLSearchParams({ range });
      if (organizationId) params.set("organization_id", organizationId);
      const response = await api.get<PlatformResourceUsage>(
        `/api/v1/platform/resource-usage?${params.toString()}`,
        { schema: PlatformResourceUsageSchema },
      );
      return response.data;
    },
    refetchInterval: RESOURCE_USAGE_REFETCH_MS,
    placeholderData: (previous, previousQuery) =>
      previousQuery?.queryKey[3] === organizationId ? previous : undefined,
  });

  return {
    usage: query.data ?? null,
    isLoadingUsage: query.isPending,
    // The previous range's answer, on screen while this one loads.
    isShowingPrevious: query.isPlaceholderData,
    isFetching: query.isFetching,
    // When the answer on screen arrived; a failed refresh keeps it, so this says how old it is.
    updatedAt: query.dataUpdatedAt,
    error: query.error,
    refetch: query.refetch,
  };
}
