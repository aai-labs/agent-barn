import { useCallback, useEffect, useRef } from "react";
import { queryOptions, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "@/shared/api";
import { WARM_STALE_MS } from "@/shared/query-client";
import { mcpServersKey } from "@/features/mcp-servers/utils";
import { useOrganizationApiBase, useOrganizationId } from "@/features/organizations/hooks/use-organization-api-base";

import { Agent, AgentSchema } from "../schemas";
import { agentsKey } from "../utils";

/**
 * While a managed update or a storage move runs, the detail query polls faster: the
 * server's own `updateInProgress` and `storageMove.inProgress` flags say when it has
 * ended, and its status, `lastManagedUpdate` and `storageMove.outcome` say how. The
 * server drops either flag by itself if the process running it dies, so this never
 * polls fast forever.
 */
const UPDATE_POLL_INTERVAL_MS = 5_000;

/**
 * Otherwise an open Agent is re-read at the pace its health is, and on returning
 * to the window: a start, stop or failure that came from somewhere else, such as
 * another tab, another Member or the API itself, would otherwise show only after
 * a reload. A failed read stops polling until something refetches.
 */
const STATUS_POLL_INTERVAL_MS = 10_000;

export function agentQuery(organizationId: string, agentId: string) {
  const agentApiBase = `/api/v1/organizations/${organizationId}/agents/${agentId}`;
  return queryOptions({
    queryKey: agentsKey.agent(organizationId, agentId),
    staleTime: WARM_STALE_MS,
    queryFn: async () => {
      const response = await api.get<Agent>(`${agentApiBase}`, {
        schema: AgentSchema,
      });
      return response.data;
    },
  });
}

export function useAgent(agentId: string) {
  const organizationId = useOrganizationId();
  const queryClient = useQueryClient();
  const query = useQuery({
    ...agentQuery(organizationId, agentId),
    enabled: !!agentId,
    refetchInterval: (query) => {
      if (query.state.status === "error") return false;
      return query.state.data?.updateInProgress ||
        query.state.data?.storageMove?.inProgress ||
        (query.state.data?.status === "RUNNING" &&
          query.state.data.secrets?.some(
            (secret) => secret.isolation?.generation != null && secret.isolation.applied == null,
          ))
        ? UPDATE_POLL_INTERVAL_MS
        : STATUS_POLL_INTERVAL_MS;
    },
    refetchOnWindowFocus: true,
  });

  // A status that changed under the page also dates its health and the list card.
  const status = query.data?.status;
  const previousStatusRef = useRef(status);
  useEffect(() => {
    if (previousStatusRef.current !== undefined && status !== undefined && previousStatusRef.current !== status) {
      void queryClient.invalidateQueries({ queryKey: agentsKey.health(agentId) });
      void queryClient.invalidateQueries({ queryKey: agentsKey.lists() });
    }
    previousStatusRef.current = status;
  }, [agentId, queryClient, status]);

  // When an update or a storage move ends, the restore points, the list card and
  // the health read it touched are stale too.
  const updateInProgress = (query.data?.updateInProgress || query.data?.storageMove?.inProgress) ?? false;
  const wasInProgressRef = useRef(updateInProgress);
  useEffect(() => {
    if (wasInProgressRef.current && !updateInProgress) {
      void queryClient.invalidateQueries({ queryKey: agentsKey.restorePoints(agentId) });
      void queryClient.invalidateQueries({ queryKey: mcpServersKey.all });
      void queryClient.invalidateQueries({ queryKey: agentsKey.health(agentId) });
      void queryClient.invalidateQueries({ queryKey: agentsKey.lists() });
    }
    wasInProgressRef.current = updateInProgress;
  }, [agentId, queryClient, updateInProgress]);

  return {
    agent: query.data,
    isLoading: query.isPending,
    error: query.error,
    refetch: query.refetch,
  };
}

/**
 * Reads the Agent now rather than from cache. The detail query polls managed updates and unverified
 * integration generations, so anything sending the Agent's own state back to the server
 * must build that request from a current read or be rejected as stale.
 */
export function useFetchAgent() {
  const queryClient = useQueryClient();
  const orgApiBase = useOrganizationApiBase();

  return useCallback(
    async (agentId: string) => {
      const response = await api.get<Agent>(`${orgApiBase}/agents/${agentId}`, {
        schema: AgentSchema,
      });
      queryClient.setQueryData(agentsKey.agent(response.data.organizationId, agentId), response.data);
      return response.data;
    },
    [orgApiBase, queryClient],
  );
}
