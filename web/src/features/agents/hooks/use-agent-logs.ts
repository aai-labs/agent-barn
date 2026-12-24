import { useQuery } from "@tanstack/react-query";

import { api } from "@/shared/api";
import { useOrganizationApiBase } from "@/features/organizations/hooks/use-organization-api-base";

import { AgentLogsRead, AgentLogsReadSchema } from "../schemas";
import { agentsKey } from "../utils";

export function useAgentLogs(agentId: string, enabled: boolean = true) {
  const orgApiBase = useOrganizationApiBase();
  const agentApiBase = `${orgApiBase}/agents/${agentId}`;
  const query = useQuery({
    queryKey: agentsKey.logs(agentId),
    queryFn: async () => {
      const response = await api.get<AgentLogsRead>(`${agentApiBase}/logs`, {
        schema: AgentLogsReadSchema,
      });
      return response.data;
    },
    enabled: !!agentId && enabled,
    refetchOnWindowFocus: false,
  });

  return {
    logs: query.data ?? null,
    isLoading: query.isPending,
    error: query.error,
    refetch: query.refetch,
  };
}
