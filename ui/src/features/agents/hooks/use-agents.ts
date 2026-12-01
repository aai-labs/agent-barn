"use client";

import { useQuery } from "@tanstack/react-query";

import { api } from "@/shared/api";
import { useOrganizationApiBase } from "@/features/organizations/hooks/use-organization-api-base";

import {
  PaginatedAgentSummaries,
  PaginatedAgentSummariesSchema,
  PaginatedAgents,
  PaginatedAgentsSchema,
} from "../schemas";
import { AGENTS_PAGE_SIZE, agentsKey } from "../utils";

function firstPageQuery() {
  const params = new URLSearchParams();
  params.set("page", "1");
  params.set("page_size", String(AGENTS_PAGE_SIZE));
  return params.toString();
}

/**
 * The first page of the team's Agents as summaries: what a list shows, not each Agent's
 * secrets, skills or size. `enabled: false` reads what the cache already holds without
 * asking, for a list that is only needed once someone opens it.
 */
export function useAgents({ enabled = true }: { enabled?: boolean } = {}) {
  const orgApiBase = useOrganizationApiBase();
  const query = useQuery({
    queryKey: agentsKey.list(),
    enabled,
    queryFn: async () => {
      const response = await api.get<PaginatedAgentSummaries>(
        `${orgApiBase}/agents/summaries?${firstPageQuery()}`,
        { schema: PaginatedAgentSummariesSchema },
      );
      return response.data;
    },
  });

  return {
    agents: query.data?.items ?? [],
    total: query.data?.total ?? 0,
    isLoading: query.isPending,
    error: query.error,
    refetch: query.refetch,
  };
}

/**
 * The first page of the team's Agents with every field, for a screen that needs more than
 * a summary of many Agents at once (installing a Playbook reads each one's skills).
 */
export function useFullAgents({ enabled = true }: { enabled?: boolean } = {}) {
  const orgApiBase = useOrganizationApiBase();
  const query = useQuery({
    queryKey: [...agentsKey.all, "full-list", orgApiBase],
    enabled,
    queryFn: async () => {
      const response = await api.get<PaginatedAgents>(`${orgApiBase}/agents?${firstPageQuery()}`, {
        schema: PaginatedAgentsSchema,
      });
      return response.data;
    },
  });

  return {
    agents: query.data?.items ?? [],
    total: query.data?.total ?? 0,
    isLoading: query.isPending,
    error: query.error,
    refetch: query.refetch,
  };
}
