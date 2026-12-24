import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "@/shared/api";
import { useOrganizationApiBase } from "@/features/organizations/hooks/use-organization-api-base";

import { type Agent, type AgentCommandApprovals, AgentCommandApprovalsSchema } from "../schemas";
import { agentsKey, canAgent } from "../utils";

/** Whether an Agent can have commands always allowed: a Hermes Agent that is not a Bot. */
export function hasCommandApprovals(agent: Pick<Agent, "agentType" | "parentAgentId">): boolean {
  return agent.agentType === "hermes" && !agent.parentAgentId;
}

/** The commands a running Hermes Agent may always run, and revoking one. */
export function useCommandApprovals(agent: Agent) {
  const orgApiBase = useOrganizationApiBase();
  const queryClient = useQueryClient();
  const agentApiBase = `${orgApiBase}/agents/${agent.id}`;

  const query = useQuery({
    queryKey: agentsKey.commandApprovals(agent.id),
    queryFn: async () =>
      (
        await api.get<AgentCommandApprovals>(`${agentApiBase}/command-approvals`, {
          schema: AgentCommandApprovalsSchema,
        })
      ).data,
    enabled: hasCommandApprovals(agent) && agent.status === "RUNNING" && canAgent(agent, "agent.read"),
  });

  const revoke = useMutation({
    // Revoking restarts the Agent, so it can take as long as a start.
    mutationFn: async (pattern: string) => {
      await api.post(`${agentApiBase}/command-approvals/revoke`, { pattern }, { timeout: 120_000 });
    },
    // The Agent is restarting and can't be read yet, so drop the pattern here instead of
    // asking it again; only a failed revoke reads the list back.
    onSuccess: (_, pattern) => {
      queryClient.setQueryData<AgentCommandApprovals>(agentsKey.commandApprovals(agent.id), (current) =>
        current ? { patterns: current.patterns.filter((held) => held !== pattern) } : current,
      );
    },
    onError: () => queryClient.invalidateQueries({ queryKey: agentsKey.commandApprovals(agent.id) }),
    onSettled: async () => {
      await Promise.all([
        // The list sits under the Agent's key; it was settled above.
        queryClient.invalidateQueries({
          queryKey: agentsKey.detail(agent.id),
          predicate: (query) => query.queryKey.at(-1) !== "command-approvals",
        }),
        queryClient.invalidateQueries({ queryKey: agentsKey.lists() }),
      ]);
    },
  });

  return {
    patterns: query.data?.patterns ?? [],
    isLoadingPatterns: query.isLoading,
    patternsError: query.error,
    refetchPatterns: query.refetch,
    revoke,
  };
}
