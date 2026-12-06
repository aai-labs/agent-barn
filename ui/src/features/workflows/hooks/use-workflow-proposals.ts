"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { useOrganizationContext } from "@/features/organizations/providers/organization-provider";
import { api } from "@/shared/api";

import {
  WorkflowProposalSchema,
  type WorkflowProposal,
} from "../proposal-schemas";
import { workflowsKey } from "./use-workflows";

// A pending proposal can be confirmed in Slack, replaced or lapse meanwhile, so it is read again.
const PENDING_INTERVAL = 10_000;

function useProposalScope(proposalId: string) {
  const organizationId =
    useOrganizationContext().selectedOrganization?.id ?? "";
  return {
    path: `/api/v1/organizations/${organizationId}/workflow-proposals/${proposalId}`,
    key: [
      ...workflowsKey.all,
      "proposals",
      { organizationId },
      proposalId,
    ] as const,
    enabled: Boolean(organizationId && proposalId),
  };
}

/** One of the viewer's own proposals; anyone else's is not found. */
export function useWorkflowProposal(proposalId: string) {
  const scope = useProposalScope(proposalId);
  return useQuery({
    queryKey: scope.key,
    enabled: scope.enabled,
    refetchOnWindowFocus: true,
    refetchInterval: (query) =>
      !query.state.error && query.state.data?.state === "PENDING"
        ? PENDING_INTERVAL
        : false,
    queryFn: async () =>
      (
        await api.get<WorkflowProposal>(scope.path, {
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
