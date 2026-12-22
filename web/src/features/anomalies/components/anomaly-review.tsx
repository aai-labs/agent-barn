import { useId, useState } from "react";
import { CheckCircle2, Eye } from "lucide-react";

import { ConfirmationDialog } from "@/components/confirmation-dialog";
import { Textarea } from "@/components/ui/textarea";
import { formatDate } from "@/shared/date";

import { useReviewAnomaly, type AnomalyReview } from "../hooks/use-agent-anomalies";
import type { Anomaly, ResolutionOutcome } from "../schemas";
import { AnomalyAlert, errorMessage } from "./anomaly-alert";

// The API keeps up to this much of a note.
const MAX_NOTE = 2000;

const OUTCOME_LABELS: Record<ResolutionOutcome, string> = {
  EXPECTED: "As expected",
  PROBLEM: "A problem",
};
const OUTCOME_HINTS: Record<ResolutionOutcome, string> = {
  EXPECTED: "Ordinary for this agent after all.",
  PROBLEM: "Something was wrong and has been dealt with.",
};
const RESOLVED_AS: Record<ResolutionOutcome, string> = {
  EXPECTED: "Resolved as expected",
  PROBLEM: "Resolved as a problem",
};

function by(name: string | null): string {
  return name ?? "a former member";
}

function HistoryLine({ label, at, note }: { label: string; at: string; note: string | null }) {
  return (
    <li className="text-[0.8rem]" style={{ color: "var(--ink-2)" }}>
      {label} · {formatDate(at)}
      {note && (
        <span className="block whitespace-pre-wrap" style={{ color: "var(--ink-3)" }}>
          “{note}”
        </span>
      )}
    </li>
  );
}

/** Who acknowledged and resolved an item, when, and their notes. */
export function ReviewHistory({ anomaly }: { anomaly: Anomaly }) {
  const { acknowledgement, resolution } = anomaly;
  if (!acknowledgement && !resolution) return null;
  return (
    <ul className="m-0 mt-2 flex list-none flex-col gap-1 p-0">
      {acknowledgement && (
        <HistoryLine
          label={`Acknowledged by ${by(acknowledgement.by)}`}
          at={acknowledgement.at}
          note={acknowledgement.note}
        />
      )}
      {resolution && (
        <HistoryLine
          label={`${RESOLVED_AS[resolution.outcome]} by ${by(resolution.by)}`}
          at={resolution.at}
          note={resolution.note}
        />
      )}
    </ul>
  );
}

function NoteField({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  const id = useId();
  return (
    <div className="flex flex-col gap-1.5">
      <label htmlFor={id} className="text-[0.84rem] font-medium" style={{ color: "var(--ink)" }}>
        Note
      </label>
      <Textarea
        id={id}
        value={value}
        maxLength={MAX_NOTE}
        placeholder="Optional: what you found or did"
        onChange={(event) => onChange(event.target.value)}
      />
    </div>
  );
}

function OutcomeField({
  value,
  onChange,
}: {
  value: ResolutionOutcome | null;
  onChange: (value: ResolutionOutcome) => void;
}) {
  const name = useId();
  return (
    <fieldset className="m-0 flex flex-col gap-2 border-0 p-0">
      <legend className="mb-1.5 text-[0.84rem] font-medium" style={{ color: "var(--ink)" }}>
        What was it?
      </legend>
      {(Object.keys(OUTCOME_LABELS) as ResolutionOutcome[]).map((outcome) => (
        <label key={outcome} className="flex items-start gap-2 text-[0.86rem]" style={{ color: "var(--ink-2)" }}>
          <input
            type="radio"
            name={name}
            className="mt-1"
            checked={value === outcome}
            onChange={() => onChange(outcome)}
          />
          <span>
            <span className="font-medium" style={{ color: "var(--ink)" }}>
              {OUTCOME_LABELS[outcome]}
            </span>
            <span className="block text-[0.8rem]" style={{ color: "var(--ink-3)" }}>
              {OUTCOME_HINTS[outcome]}
            </span>
          </span>
        </label>
      ))}
    </fieldset>
  );
}

/** Acknowledge and Resolve for an item not resolved yet. Owners and Admins only. */
export function ReviewActions({ anomaly, agentId }: { anomaly: Anomaly; agentId: string }) {
  const review = useReviewAnomaly(agentId, anomaly.id);
  const [open, setOpen] = useState<"acknowledge" | "resolve" | null>(null);
  const [note, setNote] = useState("");
  const [outcome, setOutcome] = useState<ResolutionOutcome | null>(null);

  if (anomaly.resolution) return null;

  const show = (action: "acknowledge" | "resolve") => {
    setNote("");
    setOutcome(null);
    review.reset();
    setOpen(action);
  };
  const trimmed = note.trim() || null;
  // A refused review (someone else got there first) stays open with the reason.
  const submit = async (change: AnomalyReview) => {
    try {
      await review.mutateAsync(change);
      setOpen(null);
    } catch {
      // Shown from review.error.
    }
  };

  return (
    <div className="mt-2 flex flex-wrap gap-2">
      {!anomaly.acknowledgement && (
        <button type="button" className="af-btn af-btn-ghost af-btn-sm" onClick={() => show("acknowledge")}>
          Acknowledge
        </button>
      )}
      <button type="button" className="af-btn af-btn-ghost af-btn-sm" onClick={() => show("resolve")}>
        Resolve
      </button>
      <ConfirmationDialog
        open={open === "acknowledge"}
        onOpenChange={(next) => setOpen(next ? "acknowledge" : null)}
        title="Acknowledge this activity?"
        description="Other owners and admins will see that you're looking into it."
        confirmLabel="Acknowledge"
        icon={<Eye size={18} />}
        isPending={review.isPending}
        onConfirm={() => submit({ action: "acknowledge", note: trimmed })}
      >
        <div className="mt-4 flex flex-col gap-3">
          <NoteField value={note} onChange={setNote} />
          {review.error && (
            <AnomalyAlert title="This activity wasn't acknowledged">
              {errorMessage(review.error, "Try again.")}
            </AnomalyAlert>
          )}
        </div>
      </ConfirmationDialog>
      <ConfirmationDialog
        open={open === "resolve"}
        onOpenChange={(next) => setOpen(next ? "resolve" : null)}
        title="Resolve this activity?"
        description="It stays in the history with what you found."
        confirmLabel="Resolve"
        icon={<CheckCircle2 size={18} />}
        isPending={review.isPending}
        confirmDisabled={outcome === null}
        onConfirm={() => (outcome === null ? undefined : submit({ action: "resolve", outcome, note: trimmed }))}
      >
        <div className="mt-4 flex flex-col gap-4">
          <OutcomeField value={outcome} onChange={setOutcome} />
          <NoteField value={note} onChange={setNote} />
          {review.error && (
            <AnomalyAlert title="This activity wasn't resolved">
              {errorMessage(review.error, "Try again.")}
            </AnomalyAlert>
          )}
        </div>
      </ConfirmationDialog>
    </div>
  );
}
