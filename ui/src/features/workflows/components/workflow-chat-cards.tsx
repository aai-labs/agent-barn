"use client";

import { useMemo, useState, type ReactNode } from "react";
import Link from "next/link";
import { useAssistantDataUI, type DataMessagePartProps } from "@assistant-ui/react";
import { ListChecks, Workflow as WorkflowIcon } from "lucide-react";

import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog";

import type { WorkflowChatLink } from "../chat-links";
import { useWorkflowRun } from "../hooks/use-workflow-runs";
import { useWorkflowProposal } from "../hooks/use-workflow-proposals";
import { useWorkflow } from "../hooks/use-workflows";
import { runTitle, waitingStepApproval, type WorkflowRun } from "../run-schemas";
import { RunStatusBadge, StatusBadge } from "./workflow-run-parts";
import {
  ProposalDecision,
  ProposalDetails,
  ProposalStatusBadge,
  proposalTitle,
} from "./workflow-proposal";
import { WorkflowRunDetail } from "./workflow-runs";

/** The message part a chat message carries for each workflow or run page it links to. */
export const WORKFLOW_LINK_DATA_PART = "workflow-link";

/** Shows each workflow or run a chat message links to as a card with its live state. */
export function WorkflowChatCardRenderer({ organizationId }: { organizationId: string }) {
  const dataUI = useMemo(() => {
    function WorkflowLinkCard({ data }: DataMessagePartProps<WorkflowChatLink>) {
      if (data.kind === "proposal")
        return <ProposalChatCard organizationId={organizationId} proposalId={data.id} />;
      return data.kind === "run" ? (
        <RunChatCard organizationId={organizationId} runId={data.id} />
      ) : (
        <WorkflowChatCard organizationId={organizationId} workflowId={data.id} />
      );
    }
    return { name: WORKFLOW_LINK_DATA_PART, render: WorkflowLinkCard };
  }, [organizationId]);

  useAssistantDataUI(dataUI);

  return null;
}

function ChatCard({
  label,
  icon,
  title,
  status,
  action,
}: {
  label: string;
  icon: ReactNode;
  title: string;
  status: ReactNode;
  action: ReactNode;
}) {
  return (
    <section
      aria-label={label}
      className="mt-2 flex max-w-xl items-center gap-3 rounded-xl border border-[var(--line)] bg-[var(--bg-elev)] px-4 py-3"
    >
      <span
        aria-hidden
        className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-[var(--bg-soft)] text-[var(--ink-3)]"
      >
        {icon}
      </span>
      <div className="min-w-0 flex-1">
        <p className="truncate text-sm font-semibold text-[var(--ink)]">{title}</p>
        <div className="mt-1 flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-xs text-[var(--ink-3)]">
          {status}
        </div>
      </div>
      <div className="shrink-0">{action}</div>
    </section>
  );
}

function ChatCardLoading({ label }: { label: string }) {
  return (
    <div
      role="status"
      aria-label={`Loading ${label}`}
      className="mt-2 h-[62px] max-w-xl animate-pulse rounded-xl border border-[var(--line)] bg-[var(--bg-soft)]"
    />
  );
}

/** Where the run is, in a few words: its step, or why it ended. */
export function runProgress(run: WorkflowRun): string {
  const total = run.steps.length;
  const step = (index: number) => `Step ${index + 1} of ${total}: ${run.steps[index]?.name ?? ""}`;
  const waiting = waitingStepApproval(run);
  if (waiting) return step(waiting.stepIndex);
  const current = run.steps.findIndex((candidate) => candidate.state === "RUNNING");
  if (current >= 0) return step(current);
  if (run.state === "SUCCEEDED") return `All ${total} ${total === 1 ? "step" : "steps"} done`;
  if (run.reason && ["FAILED", "REJECTED", "CANCELLED", "BLOCKED"].includes(run.state)) return run.reason;
  return run.state === "QUEUED" ? "Starting" : "";
}

function RunChatCard({ organizationId, runId }: { organizationId: string; runId: string }) {
  const [shownRunId, setShownRunId] = useState<string | null>(null);
  const run = useWorkflowRun(runId, { followUntilSettled: true });
  // A run the viewer cannot read keeps the plain link in the message.
  if (run.error) return null;
  if (!run.data) return <ChatCardLoading label="workflow run" />;
  const data = run.data;
  const title = runTitle(data);
  const pendingCommand =
    data.approval && ["LIVE", "PARKED"].includes(data.approval.state) ? data.approval : null;
  return (
    <>
      <ChatCard
        label={`Workflow run: ${title}`}
        icon={<WorkflowIcon size={17} />}
        title={title}
        status={
          <>
            {waitingStepApproval(data) ? (
              <span role="status">
                <StatusBadge tone="warn">Waiting for a decision</StatusBadge>
              </span>
            ) : (
              <RunStatusBadge state={data.state} approval={pendingCommand} />
            )}
            <span className="min-w-0 truncate">{runProgress(data)}</span>
          </>
        }
        action={
          <button type="button" className="af-btn af-btn-sm" onClick={() => setShownRunId(runId)}>
            Open
          </button>
        }
      />
      <Dialog open={shownRunId !== null} onOpenChange={(open) => !open && setShownRunId(null)}>
        <DialogContent className="flex max-h-[92vh] w-[calc(100vw-2rem)] max-w-5xl flex-col gap-0 overflow-hidden p-0 sm:max-w-5xl sm:rounded-3xl">
          <DialogTitle className="sr-only">{title}</DialogTitle>
          <DialogDescription className="sr-only">Workflow run</DialogDescription>
          <div className="min-h-0 flex-1 overflow-y-auto px-6 pt-12 pb-8">
            {shownRunId && (
              <WorkflowRunDetail
                organizationId={organizationId}
                runId={shownRunId}
                onOpenRun={setShownRunId}
              />
            )}
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}

function WorkflowChatCard({
  organizationId,
  workflowId,
}: {
  organizationId: string;
  workflowId: string;
}) {
  const workflow = useWorkflow(workflowId);
  if (workflow.error) return null;
  if (!workflow.data) return <ChatCardLoading label="workflow" />;
  const { draft, number } = workflow.data.version;
  const steps = draft.steps.length;
  return (
    <ChatCard
      label={`Workflow: ${draft.name}`}
      icon={<ListChecks size={17} />}
      title={draft.name}
      status={
        <>
          <StatusBadge tone={workflow.data.archivedAt ? "muted" : "accent"}>
            {workflow.data.archivedAt ? "Archived" : "Workflow"}
          </StatusBadge>
          <span>
            Version {number} · {steps} {steps === 1 ? "step" : "steps"}
          </span>
        </>
      }
      action={
        <Link
          className="af-btn af-btn-sm"
          href={`/dashboard/${organizationId}/workflows?workflow=${workflowId}`}
        >
          Open
        </Link>
      }
    />
  );
}

/**
 * A proposal an Agent made for the viewer, with what it would do and the buttons to confirm or
 * cancel it. Once confirmed it becomes the new run's or workflow's own card.
 */
function ProposalChatCard({
  organizationId,
  proposalId,
}: {
  organizationId: string;
  proposalId: string;
}) {
  const proposal = useWorkflowProposal(proposalId);
  // Someone else's proposal is not found, and keeps the plain link in the message.
  if (proposal.error) return null;
  if (!proposal.data) return <ChatCardLoading label="proposal" />;
  const data = proposal.data;
  if (data.state === "CONFIRMED" && data.runId)
    return <RunChatCard organizationId={organizationId} runId={data.runId} />;
  if (data.state === "CONFIRMED" && data.kind === "create_workflow" && data.workflowId)
    return <WorkflowChatCard organizationId={organizationId} workflowId={data.workflowId} />;
  const title = proposalTitle(data);
  return (
    <section
      aria-label={`Proposal: ${title}`}
      className="mt-2 max-w-xl space-y-3 rounded-xl border border-[var(--line)] bg-[var(--bg-elev)] px-4 py-3"
    >
      <div className="flex items-center gap-3">
        <span
          aria-hidden
          className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-[var(--bg-soft)] text-[var(--ink-3)]"
        >
          {data.kind === "start_run" ? <WorkflowIcon size={17} /> : <ListChecks size={17} />}
        </span>
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-semibold text-[var(--ink)]">{title}</p>
          <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-[var(--ink-3)]">
            <ProposalStatusBadge proposal={data} />
          </div>
        </div>
      </div>
      {data.state === "PENDING" && (
        <>
          <ProposalDetails proposal={data} />
          <ProposalDecision proposal={data} />
        </>
      )}
    </section>
  );
}
