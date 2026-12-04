"use client";

import type { ReactNode } from "react";

import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog";
import { getErrorDisplay } from "@/shared/api/error/get-error-display";

import {
  useWorkflowProposal,
  useWorkflowProposalActions,
} from "../hooks/use-workflow-proposals";
import type { WorkflowProposal } from "../proposal-schemas";
import { StatusBadge } from "./workflow-run-parts";

/** What the proposal would do, as a title: "Run Weekly report" or "Create Weekly report". */
export function proposalTitle(proposal: WorkflowProposal): string {
  const named =
    proposal.title && proposal.title !== proposal.name
      ? `${proposal.name}: ${proposal.title}`
      : proposal.name;
  return proposal.kind === "start_run" ? `Run ${named}` : `Create ${named}`;
}

const SHOWN_STATE = {
  PENDING: { tone: "warn", label: "Waiting for you to confirm" },
  CONFIRMED: { tone: "ok", label: "Confirmed" },
  CANCELLED: { tone: "muted", label: "Cancelled" },
  REPLACED: { tone: "muted", label: "Replaced by a newer proposal" },
  LAPSED: { tone: "muted", label: "Lapsed" },
} as const satisfies Record<
  WorkflowProposal["state"],
  { tone: string; label: string }
>;

export function ProposalStatusBadge({
  proposal,
}: {
  proposal: WorkflowProposal;
}) {
  const { tone, label } = SHOWN_STATE[proposal.state];
  return (
    <span role="status">
      <StatusBadge tone={tone}>{label}</StatusBadge>
    </span>
  );
}

function shownValue(value: unknown): string {
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (value !== null && typeof value === "object") return "A file";
  return String(value);
}

function Detail({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid grid-cols-[minmax(0,10rem)_minmax(0,1fr)] gap-3 text-sm">
      <dt className="truncate text-[var(--ink-3)]">{label}</dt>
      <dd className="min-w-0 whitespace-pre-wrap break-words text-[var(--ink)]">
        {children}
      </dd>
    </div>
  );
}

/** Exactly what confirming does: the run's workflow, version and inputs, or the new workflow's steps. */
export function ProposalDetails({ proposal }: { proposal: WorkflowProposal }) {
  if (proposal.kind === "start_run")
    return (
      <dl className="space-y-1.5">
        <Detail label="Workflow">
          {proposal.name}
          {proposal.versionNumber !== null &&
            ` · version ${proposal.versionNumber}`}
        </Detail>
        {proposal.title && <Detail label="Title">{proposal.title}</Detail>}
        <Detail label="Runs as">{proposal.agentName}</Detail>
        {proposal.inputs.map((input) => (
          <Detail key={input.key} label={input.label}>
            {shownValue(input.value)}
          </Detail>
        ))}
      </dl>
    );
  const draft = proposal.draft;
  if (!draft) return null;
  return (
    <div className="space-y-2 text-sm">
      {draft.description && (
        <p className="text-[var(--ink-2)]">{draft.description}</p>
      )}
      <ol className="list-decimal space-y-1 pl-5" aria-label="Steps">
        {draft.steps.map((step) => (
          <li key={step.id}>
            <span className="font-medium text-[var(--ink)]">{step.name}</span>
            {step.type === "approval" && (
              <span className="ml-2">
                <StatusBadge tone="muted">Approval step</StatusBadge>
              </span>
            )}
            {step.goal !== step.name && (
              <span className="block text-[var(--ink-3)]">{step.goal}</span>
            )}
          </li>
        ))}
      </ol>
      {draft.inputs.length > 0 && (
        <p className="text-[var(--ink-3)]">
          Inputs:{" "}
          {draft.inputs
            .map(
              (input) => `${input.label}${input.required ? "" : " (optional)"}`,
            )
            .join(", ")}
        </p>
      )}
      <p className="text-[var(--ink-3)]">Default Agent: {proposal.agentName}</p>
    </div>
  );
}

/** Confirm or cancel, for the viewer the proposal was made for; nothing happens before they confirm. */
export function ProposalDecision({ proposal }: { proposal: WorkflowProposal }) {
  const { confirm, cancel } = useWorkflowProposalActions(proposal.id);
  if (proposal.state !== "PENDING") return null;
  const busy = confirm.isPending || cancel.isPending;
  const failure = confirm.error ?? cancel.error;
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          className="af-btn af-btn-primary af-btn-sm"
          disabled={busy}
          onClick={() => confirm.mutate()}
        >
          {proposal.kind === "start_run"
            ? "Confirm and start"
            : "Confirm and create"}
        </button>
        <button
          type="button"
          className="af-btn af-btn-sm"
          disabled={busy}
          onClick={() => cancel.mutate()}
        >
          Cancel
        </button>
        <span className="text-xs text-[var(--ink-3)]">
          {proposal.agentName} proposed this. Nothing happens until you confirm.
        </span>
      </div>
      {failure && (
        <p role="alert" className="text-sm text-[var(--err)]">
          {
            getErrorDisplay(failure, {
              title: "",
              description: "The proposal could not be decided. Try again.",
            }).description
          }
        </p>
      )}
    </div>
  );
}

/** A proposal opened from its link, such as the button on Agent Barn's Slack message. */
export function WorkflowProposalDialog({
  proposalId,
  onClose,
  onOpenRun,
  onOpenWorkflow,
}: {
  proposalId: string;
  onClose: () => void;
  onOpenRun: (runId: string) => void;
  onOpenWorkflow: (workflowId: string) => void;
}) {
  const proposal = useWorkflowProposal(proposalId);
  const data = proposal.data;
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-lg">
        <DialogTitle>{data ? proposalTitle(data) : "Proposal"}</DialogTitle>
        <DialogDescription>
          {data
            ? `${data.agentName} proposed this in chat for you.`
            : "A workflow or run an Agent proposed in chat."}
        </DialogDescription>
        {proposal.error ? (
          <p role="alert" className="text-sm text-[var(--err)]">
            {
              getErrorDisplay(proposal.error, {
                title: "",
                description:
                  "This proposal could not be found. Only the person it was made for can open it.",
              }).description
            }
          </p>
        ) : !data ? (
          <div
            role="status"
            aria-label="Loading proposal"
            className="h-24 animate-pulse rounded-xl bg-[var(--bg-soft)]"
          />
        ) : (
          <div className="space-y-4">
            <ProposalStatusBadge proposal={data} />
            <ProposalDetails proposal={data} />
            <ProposalDecision proposal={data} />
            {data.state === "CONFIRMED" && data.runId && (
              <button
                type="button"
                className="af-btn af-btn-sm"
                onClick={() => onOpenRun(data.runId as string)}
              >
                Open run
              </button>
            )}
            {data.state === "CONFIRMED" &&
              data.kind === "create_workflow" &&
              data.workflowId && (
                <button
                  type="button"
                  className="af-btn af-btn-sm"
                  onClick={() => onOpenWorkflow(data.workflowId as string)}
                >
                  Open workflow
                </button>
              )}
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
