"use client";

import { useQuery } from "@tanstack/react-query";

import { useOrganizationApiBase } from "@/features/organizations/hooks/use-organization-api-base";
import { useOrganizationContext } from "@/features/organizations/providers/organization-provider";
import { api } from "@/shared/api";

import { AgentOverviewSchema, type AgentOverview } from "../schemas";
import {
  RESOURCE_USAGE_REFETCH_MS,
  resourceUsageKey,
  type OverviewPeriod,
} from "../utils";

/**
 * Every Agent the caller can read, with status, spend over the period, and current
 * CPU and memory. Each figure the caller may not see comes back null, per Agent.
 *
 * A period change keeps the last answer on screen while the new period loads, so the
 * table stays mounted and its opened rows stay open. Only an answer for the same
 * Organization is kept: on a switch, the new page's first render can still see the old
 * Organization's answer before the provider evicts it, so the key names the Organization
 * and a different one starts from a skeleton.
 */
export function useAgentsOverview(period: OverviewPeriod) {
  const orgApiBase = useOrganizationApiBase();
  const organizationId = useOrganizationContext().selectedOrganization?.id ?? "";
  const query = useQuery({
    queryKey: resourceUsageKey.overview(organizationId, period),
    queryFn: async () => {
      const response = await api.get<AgentOverview>(
        `${orgApiBase}/agent-overview?period=${period}`,
        { schema: AgentOverviewSchema },
      );
      return response.data;
    },
    refetchInterval: RESOURCE_USAGE_REFETCH_MS,
    placeholderData: (previous, previousQuery) => {
      const filters = previousQuery?.queryKey[3] as { organizationId?: string } | undefined;
      return filters?.organizationId === organizationId ? previous : undefined;
    },
  });

  return {
    overview: query.data ?? null,
    isLoadingOverview: query.isPending,
    // The previous period's answer, on screen while this one loads.
    isShowingPrevious: query.isPlaceholderData,
    isFetching: query.isFetching,
    // When the answer on screen arrived; a failed refresh keeps it, so this says how old it is.
    updatedAt: query.dataUpdatedAt,
    error: query.error,
    refetch: query.refetch,
  };
}
