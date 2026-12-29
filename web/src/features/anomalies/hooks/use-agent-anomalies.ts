import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "@/shared/api";
import { useOrganizationApiBase } from "@/features/organizations/hooks/use-organization-api-base";
import { useOrganizationContext } from "@/features/organizations/providers/organization-provider";

import {
  AnomalyActivityDetailSchema,
  type AnomalyActivityDetail,
  AnomalyOverrideSchema,
  AnomalyPageSchema,
  AnomalySchema,
  NormalBehaviourSchema,
  type Anomaly,
  type AnomalyOverride,
  type AnomalyPage,
  type NormalBehaviour,
  OrganizationAnomalyPageSchema,
  type AnomalySeverity,
  type OrganizationAnomalyPage,
  type ResolutionOutcome,
  type ReviewStatus,
} from "../schemas";
import { agentsKey } from "@/features/agents/utils";

import { anomaliesKey } from "../utils";
import { organizationApiBase } from "@/features/organizations/api-base";

export const ANOMALY_PAGE_SIZE = 50;

/** The Agent's Anomalies, most recent first, a page at a time; any of `statuses`, or every item when empty. */
export function useAgentAnomalies(agentId: string, statuses: readonly ReviewStatus[] = []) {
  const { selectedOrganization } = useOrganizationContext();
  const organizationId = selectedOrganization?.id ?? "";

  const query = useInfiniteQuery({
    queryKey: anomaliesKey.list(organizationId, agentId, statuses),
    initialPageParam: 1,
    queryFn: async ({ pageParam }) => {
      const params = new URLSearchParams({ page: String(pageParam), page_size: String(ANOMALY_PAGE_SIZE) });
      for (const status of statuses) params.append("status", status);
      const response = await api.get<AnomalyPage>(
        `${organizationApiBase(organizationId)}/agents/${agentId}/anomalies?${params}`,
        {
          schema: AnomalyPageSchema,
        },
      );
      return response.data;
    },
    getNextPageParam: (lastPage) =>
      lastPage.page * lastPage.pageSize < lastPage.total ? lastPage.page + 1 : undefined,
    enabled: Boolean(organizationId && agentId),
  });

  return {
    anomalies: query.data?.pages.flatMap((page) => page.items),
    isLoading: query.isPending,
    error: query.error,
    refetch: query.refetch,
    hasMore: query.hasNextPage,
    loadMore: query.fetchNextPage,
    isLoadingMore: query.isFetchingNextPage,
  };
}

/** What counts as normal for the Agent, and the Owner's or Admin's adjustments to it. */
export function useAgentNormalBehaviour(agentId: string) {
  const { selectedOrganization } = useOrganizationContext();
  const organizationId = selectedOrganization?.id ?? "";

  const query = useQuery({
    queryKey: anomaliesKey.normal(organizationId, agentId),
    queryFn: async () => {
      const response = await api.get<NormalBehaviour>(
        `${organizationApiBase(organizationId)}/agents/${agentId}/normal-behaviour`,
        {
          schema: NormalBehaviourSchema,
        },
      );
      return response.data;
    },
    enabled: Boolean(organizationId && agentId),
  });

  return { normal: query.data, isLoading: query.isPending, error: query.error, refetch: query.refetch };
}

/** The tool call or message a flagged item was, in full, read only once it is opened. */
export function useAnomalyActivityDetail(agentId: string, anomalyId: string, enabled: boolean) {
  const { selectedOrganization } = useOrganizationContext();
  const organizationId = selectedOrganization?.id ?? "";

  const query = useQuery({
    queryKey: anomaliesKey.activity(organizationId, agentId, anomalyId),
    queryFn: async () => {
      const response = await api.get<AnomalyActivityDetail>(
        `${organizationApiBase(organizationId)}/agents/${agentId}/anomalies/${anomalyId}/activity`,
        { schema: AnomalyActivityDetailSchema },
      );
      return response.data;
    },
    enabled: enabled && Boolean(organizationId && agentId),
  });

  return { detail: query.data, isLoading: query.isPending, error: query.error, refetch: query.refetch };
}

export function useUpdateAnomalyOverride(agentId: string) {
  const orgApiBase = useOrganizationApiBase();
  const { selectedOrganization } = useOrganizationContext();
  const queryClient = useQueryClient();
  const organizationId = selectedOrganization?.id ?? "";

  return useMutation({
    mutationFn: async (override: AnomalyOverride) => {
      const response = await api.put<AnomalyOverride>(`${orgApiBase}/agents/${agentId}/anomaly-override`, override, {
        schema: AnomalyOverrideSchema,
      });
      return response.data;
    },
    onSuccess: () => {
      // Sensitivity moves every threshold the Normal behaviour section shows.
      void queryClient.invalidateQueries({ queryKey: anomaliesKey.agent(organizationId, agentId) });
    },
  });
}

export type AnomalyReview =
  | { action: "acknowledge"; note: string | null }
  | { action: "resolve"; outcome: ResolutionOutcome; note: string | null };

/** Acknowledge or resolve one of an Agent's flagged items. */
export function useReviewAnomaly(agentId: string, anomalyId: string) {
  const orgApiBase = useOrganizationApiBase();
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: async ({ action, ...body }: AnomalyReview) => {
      const response = await api.post<Anomaly>(
        `${orgApiBase}/agents/${agentId}/anomalies/${anomalyId}/${action}`,
        body,
        { schema: AnomalySchema },
      );
      return response.data;
    },
    onSuccess: () => {
      // The item shows in the Agent's tab and in the Organization's list.
      void queryClient.invalidateQueries({ queryKey: anomaliesKey.all });
    },
  });
}

export interface OrganizationAnomalyFilters {
  agentId: string | null;
  /** Any of these; every item when empty. */
  statuses: readonly ReviewStatus[];
  severity: AnomalySeverity | null;
}

/** Every Agent's flagged activity in the active Organization, most recent first. */
export function useOrganizationAnomalies(filters: OrganizationAnomalyFilters) {
  const { selectedOrganization } = useOrganizationContext();
  const organizationId = selectedOrganization?.id ?? "";

  const query = useInfiniteQuery({
    queryKey: anomaliesKey.organization(organizationId, filters),
    initialPageParam: 1,
    queryFn: async ({ pageParam }) => {
      const params = new URLSearchParams({ page: String(pageParam), page_size: String(ANOMALY_PAGE_SIZE) });
      if (filters.agentId) params.set("agent_id", filters.agentId);
      if (filters.severity) params.set("severity", filters.severity);
      for (const status of filters.statuses) params.append("status", status);
      const response = await api.get<OrganizationAnomalyPage>(
        `${organizationApiBase(organizationId)}/anomalies?${params}`,
        {
          schema: OrganizationAnomalyPageSchema,
        },
      );
      return response.data;
    },
    getNextPageParam: (lastPage) =>
      lastPage.page * lastPage.pageSize < lastPage.total ? lastPage.page + 1 : undefined,
    enabled: Boolean(organizationId),
  });

  return {
    anomalies: query.data?.pages.flatMap((page) => page.items),
    isLoading: query.isPending,
    error: query.error,
    refetch: query.refetch,
    hasMore: query.hasNextPage,
    loadMore: query.fetchNextPage,
    isLoadingMore: query.isFetchingNextPage,
  };
}

/** Let a quarantined Agent start again; the API refuses while its critical activity is unresolved. */
export function useReleaseQuarantine(agentId: string) {
  const orgApiBase = useOrganizationApiBase();
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: async () => {
      await api.post(`${orgApiBase}/agents/${agentId}/quarantine/release`, {});
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: agentsKey.detail(agentId) });
      void queryClient.invalidateQueries({ queryKey: agentsKey.lists() });
    },
  });
}
