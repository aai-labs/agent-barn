import { skipToken, useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";

import { api } from "@/shared/api";
import { useOrganizationApiBase } from "@/features/organizations/hooks/use-organization-api-base";

import { AgentHealthSchema, type AgentHealth } from "../schemas";
import { agentsKey } from "../utils";

/** The most `agent_ids` the API's health route takes in one request. */
const HEALTH_BATCH_LIMIT = 100;

const AgentHealthItemsSchema = z.array(AgentHealthSchema.extend({ agentId: z.string().uuid() }));

/**
 * The health of every Agent a list page shows, in one request per poll instead of one
 * per Agent. Each answer lands in that Agent's own health cache, which the list's cards
 * and rows read with `useListedAgentHealth` (and the path bar with its cached read).
 * Pass only the Agents whose health the viewer may read: running, with `activity.read`.
 */
export function useAgentsHealth(agentIds: string[], refetchIntervalMs: number) {
  const orgApiBase = useOrganizationApiBase();
  const queryClient = useQueryClient();
  const ids = [...agentIds].sort();

  useQuery({
    queryKey: [...agentsKey.all, "health-batch", orgApiBase, ids],
    queryFn: async () => {
      // One agent_ids parameter per Agent, as the API reads a list, and at most as many
      // per request as it accepts; a larger team, Bots included, takes a request per chunk.
      const chunks: string[][] = [];
      for (let start = 0; start < ids.length; start += HEALTH_BATCH_LIMIT)
        chunks.push(ids.slice(start, start + HEALTH_BATCH_LIMIT));
      let items: z.infer<typeof AgentHealthItemsSchema>;
      try {
        const responses = await Promise.all(
          chunks.map((chunk) =>
            api.get<z.infer<typeof AgentHealthItemsSchema>>(
              `${orgApiBase}/agents/health?${new URLSearchParams(chunk.map((id) => ["agent_ids", id])).toString()}`,
              { schema: AgentHealthItemsSchema },
            ),
          ),
        );
        items = responses.flatMap((response) => response.data);
      } catch (error) {
        // Unknown now, rather than the last answer: each Agent reads as an error, as a
        // failed request of its own used to.
        for (const id of ids) queryClient.setQueryData<AgentHealth>(agentsKey.health(id), { status: "error" });
        throw error;
      }
      for (const { agentId, ...health } of items) {
        queryClient.setQueryData<AgentHealth>(agentsKey.health(agentId), health);
      }
      return items;
    },
    enabled: ids.length > 0,
    refetchInterval: refetchIntervalMs,
    retry: false,
  });
}

/** An Agent's health as its list's `useAgentsHealth` batch last read it; it never fetches. */
export function useListedAgentHealth(agentId: string, enabled: boolean): AgentHealth | null {
  const query = useQuery<AgentHealth>({ queryKey: agentsKey.health(agentId), queryFn: skipToken });
  return enabled ? (query.data ?? null) : null;
}

/**
 * {@link useListedAgentHealth} for a whole list at once, keyed by Agent id, for a page that
 * filters on what its cards show. An Agent whose health the viewer may not read maps to null.
 */
export function useListedAgentsHealth(agents: { id: string; enabled: boolean }[]): Map<string, AgentHealth | null> {
  return useQueries({
    queries: agents.map(({ id }) => ({ queryKey: agentsKey.health(id), queryFn: skipToken })),
    combine: (results) =>
      new Map(
        agents.map(({ id, enabled }, index) => [
          id,
          enabled ? ((results[index]?.data as AgentHealth | undefined) ?? null) : null,
        ]),
      ),
  });
}
