"use client";

import { useQuery } from "@tanstack/react-query";

import { api } from "@/shared/api";
import { useOrganizationApiBase } from "@/features/organizations/hooks/use-organization-api-base";

import { PaginatedAgentSummaries, PaginatedAgentSummariesSchema, type AgentSummary } from "../schemas";
import { agentsKey } from "../utils";

const PAGE_SIZE = 100;

/**
 * Every Agent the viewer can see, as summaries, read page by page, for views that name or
 * filter by Agents across the whole team rather than show its first page.
 */
export function useAllAgents({ includeBots = false }: { includeBots?: boolean } = {}) {
  const orgApiBase = useOrganizationApiBase();
  const query = useQuery({
    // In the list family, so every mutation that refreshes the Agent lists refreshes this too.
    queryKey: [...agentsKey.lists(), "every-page", "summaries", orgApiBase, includeBots],
    queryFn: async () => {
      const agents: AgentSummary[] = [];
      for (let page = 1; ; page++) {
        const params = new URLSearchParams({ page: String(page), page_size: String(PAGE_SIZE) });
        if (includeBots) params.set("include_bots", "true");
        const { data } = await api.get<PaginatedAgentSummaries>(`${orgApiBase}/agents/summaries?${params.toString()}`, {
          schema: PaginatedAgentSummariesSchema,
        });
        agents.push(...data.items);
        if (data.items.length === 0 || agents.length >= data.total) return agents;
      }
    },
  });
  return { agents: query.data ?? [], isLoading: query.isPending, error: query.error, refetch: query.refetch };
}
