import { useQuery } from "@tanstack/react-query";

import { api } from "@/shared/api";
import { useOrganizationContext } from "@/features/organizations/providers/organization-provider";

import { AgentFileSyncSchema, type AgentFileSync } from "../schemas";
import { fileSyncStatusKey } from "../utils";
import { organizationApiBase } from "@/features/organizations/api-base";

const STATUS_REFRESH_MS = 30_000;

export function useFileSyncQuery(agentId: string, enabled = true) {
  const { selectedOrganization } = useOrganizationContext();
  const organizationId = selectedOrganization?.id ?? "";

  const query = useQuery({
    queryKey: fileSyncStatusKey(organizationId, agentId),
    queryFn: async () => {
      const response = await api.get<AgentFileSync>(
        `${organizationApiBase(organizationId)}/agents/${agentId}/file-sync`,
        {
          schema: AgentFileSyncSchema,
        },
      );
      return response.data;
    },
    enabled: enabled && Boolean(organizationId) && Boolean(agentId),
    refetchInterval: STATUS_REFRESH_MS,
  });

  return {
    fileSync: query.data,
    isLoadingFileSync: query.isPending,
    error: query.error,
    refetch: query.refetch,
  };
}
