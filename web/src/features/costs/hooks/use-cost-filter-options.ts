import { useQuery } from "@tanstack/react-query";

import { api } from "@/shared/api";

import { CostFilterOptionSchema, type CostFilterOption } from "../schemas";
import { costFilterParams, costKey, type CostFilters } from "../utils";

import { z } from "zod";
import { organizationApiBase } from "@/features/organizations/api-base";
import { useActiveOrganizationId } from "@/features/organizations/hooks/use-active-organization-id";

const OptionsSchema = z.array(CostFilterOptionSchema);

/**
 * Agent and model options for the filter bar.
 *
 * The options are sent the same filters as everything else, so choosing a model
 * narrows the agent list to agents that used it. The dimension being chosen is
 * excluded from its own request — otherwise picking one agent would leave that
 * agent as the only option and the filter could never be changed, only cleared.
 */
export function useCostFilterOptions(filters: CostFilters) {
  const organizationId = useActiveOrganizationId();

  const agentFilters = { ...filters, agentId: undefined };
  const modelFilters = { ...filters, model: undefined };

  const agents = useQuery({
    queryKey: costKey.list({
      scope: { organizationId, view: "filter-options", dimension: "agents" },
      filters: agentFilters,
    }),
    queryFn: async () => {
      const response = await api.get<CostFilterOption[]>(
        `${organizationApiBase(organizationId)}/costs/filters/agents?${costFilterParams(agentFilters).toString()}`,
        { schema: OptionsSchema },
      );
      return response.data;
    },
  });

  const models = useQuery({
    queryKey: costKey.list({
      scope: { organizationId, view: "filter-options", dimension: "models" },
      filters: modelFilters,
    }),
    queryFn: async () => {
      const response = await api.get<CostFilterOption[]>(
        `${organizationApiBase(organizationId)}/costs/filters/models?${costFilterParams(modelFilters).toString()}`,
        { schema: OptionsSchema },
      );
      return response.data;
    },
  });

  return {
    agentOptions: agents.data ?? [],
    modelOptions: models.data ?? [],
    isLoading: agents.isPending || models.isPending,
  };
}
