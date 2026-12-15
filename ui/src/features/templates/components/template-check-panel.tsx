"use client";

import { useState, type ReactNode } from "react";
import { CircleCheck, CircleDashed, Loader2, TriangleAlert } from "lucide-react";

import { useTemplateCheck } from "../hooks/use-template-check";
import type { TemplateCheck, TemplateConflict } from "../schemas";
import type { TemplateScopeRef } from "../scope";
import {
  remainingConflicts,
  TEMPLATE_FILES,
  type TemplateCheckSource,
  type TemplateFileKey,
  type TemplateFileValues,
} from "../utils";

const FAILURES: Record<NonNullable<TemplateCheck["errorCode"]>, string> = {
  enqueue_failed: "The check could not be started.",
  spend_limit_reached: "The spending limit for checks has been reached.",
  model_unavailable: "The model that checks Templates is not available right now.",
  model_error: "The model did not give a usable answer.",
  interrupted: "The check was interrupted.",
  internal_error: "Something went wrong during the check.",
};

export function TemplateCheckPanel({
  scope,
  templateKey,
  source,
  unsavedFiles,
  onOpenConflict,
  onUseSuggestion,
}: {
  scope: TemplateScopeRef;
  templateKey: string;
  source: TemplateCheckSource;
  unsavedFiles?: TemplateFileValues;
  onOpenConflict: (file: TemplateFileKey, conflict: TemplateConflict) => void;
  onUseSuggestion?: (file: TemplateFileKey, conflict: TemplateConflict) => void;
}) {
  const {
    check,
    checkError,
    refetchCheck,
    startCheck,
    startError,
    isStartingCheck,
    setDismissed,
    isSavingDismissal,
  } = useTemplateCheck(scope, templateKey, source);
  const [showDismissed, setShowDismissed] = useState(false);

  const found = check?.status === "SUCCEEDED" ? check.conflicts : [];
  const conflicts = unsavedFiles ? remainingConflicts(found, unsavedFiles) : found;
  const open = conflicts.filter((conflict) => !conflict.dismissed);
  const dismissed = conflicts.filter((conflict) => conflict.dismissed);

  if (unsavedFiles && open.length === 0) {
    return (
      <Panel icon={<CircleDashed size={16} />} title="Save the draft to check it">
        Saving checks the text for lines that conflict with the platform rules. It sends the
        Template&apos;s files to the model provider.
      </Panel>
    );
  }
  if (checkError && !unsavedFiles) {
    return (
      <Panel
        icon={<TriangleAlert size={16} />}
        title="Couldn&apos;t load the check"
        action={{ label: "Retry", onClick: () => void refetchCheck() }}
      >
        You can still save and publish.
      </Panel>
    );
  }
  if (startError && !unsavedFiles) {
    return (
      <Panel
        icon={<TriangleAlert size={16} />}
        title="Couldn&apos;t start the check"
        action={{ label: "Retry", onClick: () => startCheck(), pending: isStartingCheck }}
      >
        You can still save and publish.
      </Panel>
    );
  }
  if (!check || check.status === "QUEUED" || check.status === "RUNNING") {
    return (
      <Panel
        icon={<Loader2 size={16} className="animate-spin" />}
        title="Checking for conflicts with the platform rules"
      >
        This usually takes about a minute. You can keep working, or publish without waiting.
      </Panel>
    );
  }
  if (check.status === "UNAVAILABLE") {
    return (
      <Panel icon={<CircleDashed size={16} />} title="Conflict checks are not available">
        There is no model available for checking Templates. You can still save and publish.
      </Panel>
    );
  }
  if (check.status === "NOT_CHECKED") {
    return (
      <Panel
        icon={<CircleDashed size={16} />}
        title="Not checked for conflicts yet"
        action={{ label: "Check now", onClick: () => startCheck(), pending: isStartingCheck }}
      >
        The check looks for lines that conflict with the platform rules. It sends the
        Template&apos;s files to the model provider.
      </Panel>
    );
  }
  if (check.status === "FAILED") {
    return (
      <Panel
        icon={<TriangleAlert size={16} />}
        title="Not checked for conflicts"
        action={{ label: "Try again", onClick: () => startCheck(), pending: isStartingCheck }}
      >
        {check.errorCode && FAILURES[check.errorCode]} You can still publish.
      </Panel>
    );
  }
  if (conflicts.length === 0) {
    return (
      <Panel icon={<CircleCheck size={16} />} title="No conflicts found">
        The check found no lines that conflict with the platform rules. It can miss some.
      </Panel>
    );
  }
  return (
    <Panel
      icon={open.length > 0 ? <TriangleAlert size={16} /> : <CircleCheck size={16} />}
      title={
        open.length === 0
          ? "No open conflicts"
          : open.length === 1
            ? "1 line conflicts with a platform rule"
            : `${open.length} lines conflict with platform rules`
      }
      warning={open.length > 0}
    >
      Agents are told to follow the platform rule where the two differ.
      {unsavedFiles
        ? " From your last save. Save to check again."
        : source === "draft" && open.length > 0 && " Edit the line and save to check again."}
      {open.length > 0 && (
        <ConflictList
          label="Conflicts"
          conflicts={open}
          actionLabel="Dismiss"
          disabled={isSavingDismissal}
          onAction={(conflictId) => setDismissed({ conflictId, dismissed: true })}
          onOpenConflict={onOpenConflict}
          onUseSuggestion={onUseSuggestion}
        />
      )}
      {dismissed.length > 0 && (
        <div className="mt-3 border-t pt-3" style={{ borderColor: "var(--line)" }}>
          <span>{dismissed.length} dismissed</span>{" "}
          <button
            type="button"
            className="font-semibold underline underline-offset-2"
            style={{ color: "var(--ink-2)" }}
            aria-label={`${showDismissed ? "Hide" : "Show"} dismissed`}
            aria-expanded={showDismissed}
            onClick={() => setShowDismissed(!showDismissed)}
          >
            {showDismissed ? "Hide" : "Show"}
          </button>
          {showDismissed && (
            <ConflictList
              label="Dismissed conflicts"
              conflicts={dismissed}
              actionLabel="Undo"
              disabled={isSavingDismissal}
              onAction={(conflictId) => setDismissed({ conflictId, dismissed: false })}
              onOpenConflict={onOpenConflict}
            />
          )}
        </div>
      )}
    </Panel>
  );
}

function ConflictList({
  label,
  conflicts,
  actionLabel,
  disabled,
  onAction,
  onOpenConflict,
  onUseSuggestion,
}: {
  label: string;
  conflicts: TemplateConflict[];
  actionLabel: string;
  disabled: boolean;
  onAction: (conflictId: string) => void;
  onOpenConflict: (file: TemplateFileKey, conflict: TemplateConflict) => void;
  onUseSuggestion?: (file: TemplateFileKey, conflict: TemplateConflict) => void;
}) {
  return (
    <ul className="mt-3 flex flex-col gap-3 list-none p-0 m-0" aria-label={label}>
      {conflicts.map((conflict) => {
        const file = TEMPLATE_FILES.find((candidate) => candidate.label === conflict.file);
        const lines =
          conflict.lastLine > conflict.firstLine
            ? `${conflict.firstLine}–${conflict.lastLine}`
            : `${conflict.firstLine}`;
        const placeId = `conflict-${conflict.id}-${conflict.firstLine}`;
        return (
          <li
            key={`${conflict.id}:${conflict.firstLine}`}
            className="border-t pt-3"
            style={{ borderColor: "var(--line)" }}
          >
            <div className="flex items-start justify-between gap-3">
              <button
                id={placeId}
                type="button"
                className="font-mono text-[12px] font-semibold underline underline-offset-2"
                style={{ color: "var(--ink-2)" }}
                onClick={() => file && onOpenConflict(file.key, conflict)}
              >
                {conflict.file}, line {lines}
              </button>
              <button
                type="button"
                className="af-btn af-btn-sm flex-shrink-0"
                aria-describedby={placeId}
                disabled={disabled}
                onClick={() => onAction(conflict.id)}
              >
                {actionLabel}
              </button>
            </div>
            <blockquote
              className="my-1.5 mx-0 whitespace-pre-wrap break-words font-mono text-[12px] leading-[1.6]"
              style={{ color: "var(--ink-2)" }}
            >
              {conflict.quote}
            </blockquote>
            <p className="m-0">Platform rule: {conflict.rule}</p>
            {conflict.suggestion !== null && (
              <div className="mt-2 flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <div className="font-semibold">Suggested wording</div>
                  <div
                    className="mt-0.5 whitespace-pre-wrap break-words font-mono text-[12px] leading-[1.6]"
                    style={{ color: "var(--ink-2)" }}
                  >
                    {conflict.suggestion}
                  </div>
                </div>
                {file && onUseSuggestion && (
                  <button
                    type="button"
                    className="af-btn af-btn-sm flex-shrink-0"
                    aria-describedby={placeId}
                    onClick={() => onUseSuggestion(file.key, conflict)}
                  >
                    Use this
                  </button>
                )}
              </div>
            )}
          </li>
        );
      })}
    </ul>
  );
}

function Panel({
  icon,
  title,
  action,
  warning = false,
  children,
}: {
  icon: ReactNode;
  title: string;
  action?: { label: string; onClick: () => void; pending?: boolean };
  warning?: boolean;
  children: ReactNode;
}) {
  return (
    <section
      aria-label="Conflict check"
      className="rounded-xl px-4 py-3"
      style={{
        background: warning ? "var(--warn-soft)" : "var(--bg-soft)",
        border: "1px solid var(--line)",
      }}
    >
      <div className="flex items-start gap-2.5">
        <span
          className="mt-0.5 flex-shrink-0"
          style={{ color: warning ? "var(--warn)" : "var(--ink-3)" }}
        >
          {icon}
        </span>
        <div className="min-w-0 flex-1">
          <div className="text-[13px] font-semibold" style={{ color: "var(--ink)" }} role="status">
            {title}
          </div>
          <div className="mt-0.5 text-[12.5px] leading-[1.5]" style={{ color: "var(--ink-3)" }}>
            {children}
          </div>
        </div>
        {action && (
          <button
            type="button"
            className="af-btn af-btn-sm flex-shrink-0"
            onClick={action.onClick}
            disabled={action.pending}
          >
            {action.pending && <Loader2 size={14} className="animate-spin" />} {action.label}
          </button>
        )}
      </div>
    </section>
  );
}
