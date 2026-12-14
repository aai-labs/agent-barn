"use client";

import { useId, useState } from "react";
import { ChevronDown, ChevronRight, Loader2 } from "lucide-react";

import { AppErrorState } from "@/components/app-error-state";
import { formatDate } from "@/shared/date";

import { useAnomalyActivityDetail } from "../hooks/use-agent-anomalies";
import type { AnomalyActivityDetail } from "../schemas";

const STATUS_LABELS: Record<NonNullable<AnomalyActivityDetail["status"]>, string> = {
  PENDING: "Still running",
  SUCCESS: "Succeeded",
  ERROR: "Failed",
};

function Code({ testId, children }: { testId?: string; children: string }) {
  return (
    <pre
      data-testid={testId}
      className="m-0 max-h-80 overflow-auto rounded-md px-3 py-2 font-mono text-[0.8rem] break-words whitespace-pre-wrap"
      style={{ background: "var(--bg-soft)", color: "var(--ink-2)" }}
    >
      {children}
    </pre>
  );
}

function Label({ children }: { children: string }) {
  return (
    <div className="mb-1 text-[0.78rem] font-medium" style={{ color: "var(--ink-3)" }}>
      {children}
    </div>
  );
}

function Detail({ detail }: { detail: AnomalyActivityDetail }) {
  const toolCall = detail.kind === "TOOL_CALL";
  if (!detail.available) {
    return (
      <p className="m-0 text-[0.84rem]" style={{ color: "var(--ink-3)" }}>
        {detail.excerpt === null
          ? "The tool call that first used it is no longer available."
          : toolCall
            ? "The full tool call is no longer available. Only the excerpt above was kept."
            : "The full message is no longer available. Only the excerpt above was kept."}
      </p>
    );
  }
  return (
    <div className="flex flex-col gap-3">
      {toolCall ? (
        <>
          <div className="flex flex-wrap gap-x-4 gap-y-1 text-[0.84rem]" style={{ color: "var(--ink-2)" }}>
            <span>
              Tool <span className="font-mono">{detail.toolName}</span>
            </span>
            {detail.status && <span>{STATUS_LABELS[detail.status]}</span>}
            {detail.occurredAt && <span>{formatDate(detail.occurredAt)}</span>}
          </div>
          <div>
            <Label>Arguments</Label>
            <Code testId="activity-arguments">{detail.arguments ?? "{}"}</Code>
          </div>
          <div>
            <Label>Result</Label>
            {detail.result ? (
              <Code testId="activity-result">{detail.result}</Code>
            ) : (
              <p className="m-0 text-[0.84rem]" style={{ color: "var(--ink-3)" }}>
                No result was recorded.
              </p>
            )}
          </div>
        </>
      ) : (
        <div>
          <Label>Full message</Label>
          <Code testId="activity-text">{detail.text ?? ""}</Code>
        </div>
      )}
      <div>
        <Label>Messages in the hour before</Label>
        {detail.earlierMessages.length === 0 ? (
          <p className="m-0 text-[0.84rem]" style={{ color: "var(--ink-3)" }}>
            No messages in the hour before.
          </p>
        ) : (
          <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
            {detail.earlierMessages.map((message, index) => (
              <li key={index} data-testid="earlier-message" className="text-[0.84rem]" style={{ color: "var(--ink-2)" }}>
                <span className="font-medium">{message.direction === "INBOUND" ? "Received" : "Sent"}</span>
                <span style={{ color: "var(--ink-3)" }}> · {formatDate(message.occurredAt)}</span>
                <div className="break-words whitespace-pre-wrap">{message.text}</div>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}

/** A flagged tool call or message in full, or the tool call behind a first use, with what
 * came before it, read when opened. */
export function ActivityDetails({ agentId, anomalyId }: { agentId: string; anomalyId: string }) {
  const [open, setOpen] = useState(false);
  const regionId = useId();
  const { detail, isLoading, error, refetch } = useAnomalyActivityDetail(agentId, anomalyId, open);
  const Chevron = open ? ChevronDown : ChevronRight;
  return (
    <div className="mt-1.5">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={regionId}
        onClick={() => setOpen(!open)}
        className="flex items-center gap-1 text-[0.82rem] font-medium"
        style={{ color: "var(--ink-2)" }}
      >
        <Chevron size={14} />
        {open ? "Hide details" : "Show details"}
      </button>
      {open && (
        <section id={regionId} aria-label="Details" className="mt-2">
          {isLoading ? (
            <div className="flex items-center gap-2 text-[0.84rem]" style={{ color: "var(--ink-3)" }}>
              <Loader2 size={15} className="animate-spin" /> Loading details…
            </div>
          ) : error || !detail ? (
            <AppErrorState error={error} title="We couldn't load the details" onRetry={() => void refetch()} />
          ) : (
            <Detail detail={detail} />
          )}
        </section>
      )}
    </div>
  );
}
