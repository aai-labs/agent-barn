import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { organizationApiBase } from "@/features/organizations/api-base";
import { useOrganizationContext } from "@/features/organizations/providers/organization-provider";
import { api } from "@/shared/api";
import {
  WorkflowRunHistorySchema,
  WorkflowRunListSchema,
  WorkflowRunSchema,
  isRunProgressing,
  type WorkflowRun,
  type WorkflowRunHistory,
  type WorkflowRunList,
  type WorkflowInputValue,
} from "../run-schemas";
import { workflowKeys, workflowsKey } from "./use-workflows";

const HISTORY_PAGE = 100;
/** The most the API returns at once; the badge counts within this page. */
const AWAITING_PAGE = 100;

/** Runs are addressed by their own id; the Agent that runs one is a filter or a field, never the path. */
const runsBase = (organizationId: string) => `${organizationApiBase(organizationId)}/workflow-runs`;
const runsKey = (organizationId: string) => [...workflowsKey.all, "runs", { organizationId }] as const;

function useRunScope() {
  // The navigation badge also runs with no Organization, where every read stays off.
  const organizationId = useOrganizationContext().selectedOrganization?.id ?? "";
  return {
    organizationId,
    base: runsBase(organizationId),
    key: runsKey(organizationId),
    /** Workflow cards carry a run count, so a new run makes them stale too. */
    workflowLists: workflowKeys.lists({ organizationId }),
    enabled: Boolean(organizationId),
  };
}

export type WorkflowRunFilters = {
  /** Only this Agent's runs. */
  agentId?: string;
  /** Only runs of this workflow. */
  workflowId?: string;
  /** `active` runs are still in flight; `settled` ones have ended. */
  status?: "active" | "settled";
  pageSize?: number;
};

const runQuery = (filters: WorkflowRunFilters, extra: Record<string, string>) => {
  const params = new URLSearchParams(extra);
  if (filters.agentId) params.set("agent_id", filters.agentId);
  if (filters.workflowId) params.set("workflow_id", filters.workflowId);
  if (filters.status) params.set("status", filters.status);
  if (filters.pageSize) params.set("page_size", String(filters.pageSize));
  return params.toString();
};

/** Runs on every Agent the viewer can read, newest first, narrowed by the filters. */
export function useWorkflowRuns(filters: WorkflowRunFilters, page: number, enabled = true) {
  const scope = useRunScope();
  const { organizationId } = scope;
  return useQuery({
    queryKey: [...runsKey(organizationId), "list", filters, page],
    enabled: scope.enabled && enabled,
    refetchOnWindowFocus: true,
    refetchInterval: (query) =>
      // Parked runs (paused, blocked, awaiting approval) change only on a person's action.
      !query.state.error && query.state.data?.items.some((run) => isRunProgressing(run.state)) ? 3000 : false,
    queryFn: async () =>
      (
        await api.get<WorkflowRunList>(`${runsBase(organizationId)}?${runQuery(filters, { page: String(page) })}`, {
          schema: WorkflowRunListSchema,
        })
      ).data,
  });
}

/** Reads the newest run of a workflow the viewer can see, on demand. */
export function useLatestWorkflowRun() {
  const scope = useRunScope();
  const { organizationId } = scope;
  const client = useQueryClient();
  return async (workflowId: string) =>
    (
      await client.fetchQuery({
        queryKey: [...runsKey(organizationId), "latest", workflowId],
        staleTime: 0,
        queryFn: async () =>
          (
            await api.get<WorkflowRunList>(`${runsBase(organizationId)}?${runQuery({ workflowId, pageSize: 1 }, {})}`, {
              schema: WorkflowRunListSchema,
            })
          ).data,
      })
    ).items[0] ?? null;
}

/**
 * Runs with a request awaiting a decision: the approvals inbox and its badge. With an
 * Agent, only that Agent's runs; without one, every Agent the viewer can read.
 */
export function useAwaitingApprovals(
  agentId?: string,
  enabled = true,
  /** How often to check; a badge away from the inbox can check less often. */
  interval = 10_000,
) {
  const scope = useRunScope();
  const { organizationId } = scope;
  return useQuery({
    queryKey: [...runsKey(organizationId), "awaiting-decision", agentId ?? "all"],
    enabled: scope.enabled && enabled,
    refetchOnWindowFocus: true,
    // A live request closes within minutes, so the inbox checks often.
    refetchInterval: (query) => (query.state.error ? false : interval),
    queryFn: async () =>
      (
        await api.get<WorkflowRunList>(
          `${runsBase(organizationId)}?${runQuery({ agentId, pageSize: AWAITING_PAGE }, { awaiting_decision: "true" })}`,
          { schema: WorkflowRunListSchema },
        )
      ).data,
  });
}

/** How often a run that waits for a person is read again when followed until it settles. */
const WAITING_RUN_INTERVAL = 10_000;
// A run can wait days for a person; a card follows it this long, then only when the window regains focus.
const FOLLOW_WAITING_RUN_FOR = 10 * 60_000;

export function useWorkflowRun(
  runId: string,
  {
    followUntilSettled = false,
  }: {
    /** Also read it again while it waits for a person, as a chat card that shows its live state does. */
    followUntilSettled?: boolean;
  } = {},
) {
  const scope = useRunScope();
  const { organizationId } = scope;
  const [followingSince] = useState(() => Date.now());
  return useQuery({
    queryKey: [...runsKey(organizationId), runId],
    enabled: scope.enabled && Boolean(runId),
    refetchOnWindowFocus: true,
    refetchInterval: (query) => {
      const run = query.state.data;
      if (query.state.error || !run) return false;
      if (isRunProgressing(run.state)) return 3000;
      const following = followUntilSettled && !run.settledAt;
      return following && Date.now() - followingSince < FOLLOW_WAITING_RUN_FOR ? WAITING_RUN_INTERVAL : false;
    },
    queryFn: async () =>
      (
        await api.get<WorkflowRun>(`${runsBase(organizationId)}/${runId}`, {
          schema: WorkflowRunSchema,
        })
      ).data,
  });
}

export function useWorkflowRunHistory(runId: string, revision: number) {
  const scope = useRunScope();
  const { organizationId } = scope;
  return useQuery({
    // Every history event bumps the run revision, so the key refetches exactly when it changes.
    queryKey: [...runsKey(organizationId), runId, "history", revision],
    enabled: scope.enabled && Boolean(runId),
    placeholderData: keepPreviousData,
    queryFn: async () =>
      (
        await api.get<WorkflowRunHistory>(
          `${runsBase(organizationId)}/${runId}/history?page_size=${HISTORY_PAGE}&newest_first=true`,
          { schema: WorkflowRunHistorySchema },
        )
      ).data,
  });
}

export function useWorkflowRunActions() {
  const scope = useRunScope();
  const client = useQueryClient();
  const invalidate = () => client.invalidateQueries({ queryKey: scope.key });
  const invalidateCounts = () => client.invalidateQueries({ queryKey: scope.workflowLists });
  const start = useMutation({
    mutationFn: async (payload: {
      workflowId: string;
      /** The Agent chosen to run every step of this run. */
      agentId: string;
      versionId: string;
      title?: string;
      clientRequestId: string;
      inputs: Record<string, WorkflowInputValue>;
    }) =>
      (
        await api.post<WorkflowRun>(
          scope.base,
          {
            workflowId: payload.workflowId,
            agentId: payload.agentId,
            versionId: payload.versionId,
            ...(payload.title?.trim() ? { title: payload.title.trim() } : {}),
            clientRequestId: payload.clientRequestId,
            inputs: payload.inputs,
          },
          { schema: WorkflowRunSchema },
        )
      ).data,
    onSuccess: async (run) => {
      client.setQueryData([...scope.key, run.id], run);
      await Promise.all([invalidate(), invalidateCounts()]);
    },
  });
  const cancel = useMutation({
    mutationFn: async (run: WorkflowRun) =>
      (
        await api.post<WorkflowRun>(
          `${scope.base}/${run.id}/cancel`,
          { expectedRevision: run.revision },
          { schema: WorkflowRunSchema },
        )
      ).data,
    onSettled: invalidate,
  });
  // The server copies the version and inputs from the original run.
  const rerun = useMutation({
    mutationFn: async ({ run, clientRequestId }: { run: WorkflowRun; clientRequestId: string }) =>
      (
        await api.post<WorkflowRun>(
          `${scope.base}/${run.id}/re-run`,
          { clientRequestId },
          { schema: WorkflowRunSchema },
        )
      ).data,
    onSuccess: (run) => {
      client.setQueryData([...scope.key, run.id], run);
      void invalidateCounts();
    },
    // A refused re-run may mean access was lost: refetch so errors replace cached content.
    onSettled: invalidate,
  });
  // One verdict on one exact request; a stale or repeated decision is refused by the server.
  const decide = useMutation({
    mutationFn: async ({
      run,
      decision,
      guidance,
    }: {
      run: WorkflowRun;
      decision: "approve" | "decline";
      guidance?: string;
    }) =>
      (
        await api.post<WorkflowRun>(
          `${scope.base}/${run.id}/approvals/${run.approval!.id}/decision`,
          { decision, ...(guidance?.trim() ? { guidance: guidance.trim() } : {}) },
          { schema: WorkflowRunSchema },
        )
      ).data,
    onSuccess: (run) => client.setQueryData([...scope.key, run.id], run),
    onSettled: invalidate,
  });
  // One decision on one Approval step round; a stale or repeated decision is refused by the server.
  const decideStep = useMutation({
    mutationFn: async ({
      run,
      decision,
      note,
    }: {
      run: WorkflowRun;
      decision: "approve" | "request_changes" | "reject";
      note?: string;
    }) =>
      (
        await api.post<WorkflowRun>(
          `${scope.base}/${run.id}/step-approvals/${run.stepApproval!.id}/decision`,
          { decision, ...(note?.trim() ? { note: note.trim() } : {}) },
          { schema: WorkflowRunSchema },
        )
      ).data,
    onSuccess: (run) => client.setQueryData([...scope.key, run.id], run),
    onSettled: invalidate,
  });
  return { start, cancel, rerun, decide, decideStep };
}
