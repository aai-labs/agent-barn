import { useMutation, useQueryClient } from "@tanstack/react-query";

import { api } from "@/shared/api";
import { useOrganizationApiBase } from "@/features/organizations/hooks/use-organization-api-base";

import { Agent, AgentSchema } from "../schemas";
import { agentsKey } from "../utils";
import { refreshBotsOf } from "./use-bots";

export function useStopAgent() {
  const queryClient = useQueryClient();
  const orgApiBase = useOrganizationApiBase();

  return useMutation({
    mutationFn: async (agentId: string) => {
      const response = await api.post<Agent>(`${orgApiBase}/agents/${agentId}/stop`, undefined, {
        schema: AgentSchema,
        timeout: 120_000,
      });
      return response.data;
    },
    onSuccess: (data) => {
      queryClient.setQueryData(agentsKey.agent(data.organizationId, data.id), data);
      void queryClient.invalidateQueries({ queryKey: agentsKey.lists() });
      refreshBotsOf(queryClient, data.id);
    },
  });
}
