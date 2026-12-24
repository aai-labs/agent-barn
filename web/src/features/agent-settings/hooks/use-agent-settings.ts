import { useQuery } from "@tanstack/react-query";

import { api } from "@/shared/api";
import { useOrganizationContext } from "@/features/organizations/providers/organization-provider";

import { AgentSettingsSchema, type AgentSettings } from "../schemas";
import { agentSettingsKey } from "../utils";
import { organizationApiBase } from "@/features/organizations/api-base";

export function useAgentSettings() {
  const { selectedOrganization } = useOrganizationContext();
  const organizationId = selectedOrganization?.id ?? "";

  const query = useQuery({
    queryKey: agentSettingsKey.detail(organizationId),
    queryFn: async () => {
      const response = await api.get<AgentSettings>(`${organizationApiBase(organizationId)}/agent-settings`, {
        schema: AgentSettingsSchema,
      });
      return response.data;
    },
    enabled: Boolean(organizationId),
  });

  return {
    settings: query.data,
    isLoading: query.isPending,
    error: query.error,
    refetch: query.refetch,
  };
}
