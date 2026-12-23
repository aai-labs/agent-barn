import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { organizationApiBase } from "@/features/organizations/api-base";
import { useOrganizationContext } from "@/features/organizations/providers/organization-provider";
import { api } from "@/shared/api";

import { WorkflowProposalSchema, type WorkflowProposal } from "../proposal-schemas";
import { workflowsKey } from "./use-workflows";

// A pending proposal can be confirmed in Slack, replaced or lapse meanwhile, so it is read again.
const PENDING_INTERVAL = 10_000;

const proposalPath = (organizationId: string, proposalId: string) =>
  `${organizationApiBase(organizationId)}/workflow-proposals/${proposalId}`;
const proposalKey = (organizationId: string, proposalId: string) =>
  [...workflowsKey.all, "proposals", { organizationId }, proposalId] as const;

function useProposalScope(proposalId: string) {
  const organizationId = useOrganizationContext().selectedOrganization?.id ?? "";
  return {
    organizationId,
    path: proposalPath(organizationId, proposalId),
    key: proposalKey(organizationId, proposalId),
    enabled: Boolean(organizationId && proposalId),
  };
}

/** One of the viewer's own proposals; anyone else's is not found. */
export function useWorkflowProposal(proposalId: string) {
  const scope = useProposalScope(proposalId);
  const { organizationId } = scope;
  return useQuery({
    queryKey: proposalKey(organizationId, proposalId),
    enabled: scope.enabled,
    refetchOnWindowFocus: true,
    refetchInterval: (query) =>
      !query.state.error && query.state.data?.state === "PENDING" ? PENDING_INTERVAL : false,
    queryFn: async () =>
      (
        await api.get<WorkflowProposal>(proposalPath(organizationId, proposalId), {
          schema: WorkflowProposalSchema,
        })
      ).data,
  });
}

/** Confirming creates the workflow or starts the run; cancelling does nothing more. */
export function useWorkflowProposalActions(proposalId: string) {
  const scope = useProposalScope(proposalId);
  const client = useQueryClient();
  const request = async (action: "confirm" | "cancel") =>
    (
      await api.post<WorkflowProposal>(`${scope.path}/${action}`, undefined, {
        schema: WorkflowProposalSchema,
      })
    ).data;
  const handlers = {
    onSuccess: (proposal: WorkflowProposal) => {
      client.setQueryData(scope.key, proposal);
      // A new workflow or run shows in every list and count.
      void client.invalidateQueries({ queryKey: workflowsKey.all });
    },
    // A proposal decided elsewhere meanwhile shows as it is now.
    onError: () => void client.invalidateQueries({ queryKey: scope.key }),
  };
  const confirm = useMutation({
    mutationFn: () => request("confirm"),
    ...handlers,
  });
  const cancel = useMutation({
    mutationFn: () => request("cancel"),
    ...handlers,
  });
  return { confirm, cancel };
}
