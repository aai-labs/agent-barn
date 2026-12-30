import { useMutation, useQueryClient } from "@tanstack/react-query";

import { api } from "@/shared/api";
import { mcpServersKey } from "@/features/mcp-servers/utils";
import { useOrganizationApiBase } from "@/features/organizations/hooks/use-organization-api-base";

import { Agent, AgentSchema } from "../schemas";
import { agentsKey } from "../utils";
import { refreshBotsOf } from "./use-bots";

export function useStartAgent() {
  const queryClient = useQueryClient();
  const orgApiBase = useOrganizationApiBase();

  return useMutation({
    mutationFn: async (agentId: string) => {
      const response = await api.post<Agent>(`${orgApiBase}/agents/${agentId}/start`, undefined, {
        schema: AgentSchema,
        timeout: 120_000,
      });
      return response.data;
    },
    onSuccess: (data) => {
      queryClient.setQueryData(agentsKey.agent(data.organizationId, data.id), data);
      void queryClient.invalidateQueries({ queryKey: agentsKey.lists() });
      void queryClient.invalidateQueries({ queryKey: agentsKey.health(data.id) });
      void queryClient.invalidateQueries({ queryKey: mcpServersKey.all });
      refreshBotsOf(queryClient, data.id);
    },
    onError: (_error, agentId) => {
      void queryClient.invalidateQueries({ queryKey: agentsKey.detail(agentId) });
      void queryClient.invalidateQueries({ queryKey: agentsKey.lists() });
      void queryClient.invalidateQueries({ queryKey: agentsKey.health(agentId) });
    },
  });
}
