import { useQuery } from "@tanstack/react-query";

import { api } from "@/shared/api";

import { AgentSpendListSchema, type AgentSpend } from "../schemas";
import { costFilterParams, costKey, costsPollingOptions, type CostFilters } from "../utils";
import { organizationApiBase } from "@/features/organizations/api-base";
import { useActiveOrganizationId } from "@/features/organizations/hooks/use-active-organization-id";

/**
 * Every agent that spent anything in the window, ranked by spend.
 *
 * Returned whole rather than paginated — an organization has tens of agents, not
 * thousands — which is why the table sorts client-side instead of refetching.
 */
export function useAgentSpend(filters: CostFilters) {
  const organizationId = useActiveOrganizationId();
  const query = useQuery({
    queryKey: costKey.list({ scope: { organizationId, view: "agent-spend" }, filters }),
    queryFn: async () => {
      const response = await api.get<AgentSpend[]>(
        `${organizationApiBase(organizationId)}/costs/agents?${costFilterParams(filters).toString()}`,
        { schema: AgentSpendListSchema },
      );
      return response.data;
    },
    ...costsPollingOptions,
  });

  return {
    agents: query.data ?? [],
    isLoadingAgents: query.isPending,
    error: query.error,
  };
}
