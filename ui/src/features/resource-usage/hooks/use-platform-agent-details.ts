"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";

import { api } from "@/shared/api";

import { useCatchUpWhenPolling } from "./use-catch-up-when-polling";

import { PlatformAgentDetailsSchema, type PlatformAgentDetails, type ResourceUsageRange } from "../schemas";
import { RESOURCE_USAGE_REFETCH_MS, resourceUsageKey } from "../utils";

/**
 * Status and usage over `range` for one Agent, for a Heaviest agents row that is open.
 *
 * Platform Administrators only. It is mounted with the opened row and unmounts with it, so
 * a closed row costs no request, and an open one refreshes on the same minute as the page
 * while `poll` holds (the row is on screen). Status rides on the same request, so a range
 * change keeps the last answer on screen instead of blanking both panels while the new
 * range loads.
 */
export function usePlatformAgentDetails(
  agentId: string,
  range: ResourceUsageRange,
  { poll = true }: { poll?: boolean } = {},
) {
  const query = useQuery({
    queryKey: resourceUsageKey.platformAgent(agentId, range),
    queryFn: async () => {
      const response = await api.get<PlatformAgentDetails>(
        `/api/v1/platform/resource-usage/agents/${agentId}?range=${range}`,
        { schema: PlatformAgentDetailsSchema },
      );
      return response.data;
    },
    refetchInterval: poll ? RESOURCE_USAGE_REFETCH_MS : false,
    placeholderData: keepPreviousData,
  });
  useCatchUpWhenPolling(query, poll, RESOURCE_USAGE_REFETCH_MS);

  return {
    details: query.data ?? null,
    isLoadingDetails: query.isPending,
    error: query.error,
  };
}
