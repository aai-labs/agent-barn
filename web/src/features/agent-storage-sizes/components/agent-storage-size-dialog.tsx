import { useState } from "react";
import { Loader2 } from "lucide-react";

import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";

import { useAgentStorageSizeActions } from "../hooks/use-agent-storage-sizes";
import type { AgentStorageSize, AgentStorageSizeValues } from "../schemas";
import { GIB, MAX_STORAGE_GIB } from "../utils";

const WHOLE = /^\d+$/;

type Text = { name: string; storage: string };

function textOf(size: AgentStorageSize | null): Text {
  return size ? { name: size.name, storage: String(Math.round(size.storageBytes / GIB)) } : { name: "", storage: "" };
}

/** The values the text describes, or why they can't be used, per field. */
function parse(text: Text): { values: AgentStorageSizeValues | null; errors: Partial<Record<keyof Text, string>> } {
  const errors: Partial<Record<keyof Text, string>> = {};
  const name = text.name.trim();
  if (!name) errors.name = "Give the size a name.";
  const value = text.storage.trim();
  const gibibytes = WHOLE.test(value) ? Number(value) : Number.NaN;
  if (!(gibibytes > 0) || gibibytes > MAX_STORAGE_GIB) {
    errors.storage = `Enter whole GiB above 0 and up to ${MAX_STORAGE_GIB}.`;
  }
  const valid = Object.keys(errors).length === 0;
  return { values: valid ? { name, storageBytes: gibibytes * GIB } : null, errors };
}

/**
 * Add a storage size to the catalog, or edit one. A new Agent's volume is created at its size;
 * an Agent's existing volume grows to it at its next start where the storage allows. An Agent
 * with more keeps it: only giving that one Agent a smaller size moves its files.
 */
export function AgentStorageSizeDialog({
  size,
  open,
  onOpenChange,
}: {
  /** The size to edit, or null to add one. */
  size: AgentStorageSize | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  // Keyed on each opening by the parent, so the form starts from what is saved.
  const [text, setText] = useState(() => textOf(size));
  const [showErrors, setShowErrors] = useState(false);
  const { create, update } = useAgentStorageSizeActions();
  const mutation = size ? update : create;
  const { values, errors } = parse(text);

  function save() {
    setShowErrors(true);
    if (!values) return;
    const done = { onSuccess: () => onOpenChange(false) };
    if (size) update.mutate({ id: size.id, data: values }, done);
    else create.mutate(values, done);
  }

  const failure = mutation.error instanceof Error ? mutation.error.message : null;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md" data-testid="agent-storage-size-dialog">
        <DialogHeader>
          <DialogTitle>{size ? `Edit ${size.name}` : "Add a storage size"}</DialogTitle>
          <DialogDescription>
            How much an Agent can store. Agents on this size get it the next time they start. An Agent that already has
            more keeps what it has.
          </DialogDescription>
        </DialogHeader>

        <form
          className="flex flex-col gap-4"
          onSubmit={(event) => {
            event.preventDefault();
            save();
          }}
        >
          <Field id="agent-storage-size-name" label="Name" error={showErrors ? errors.name : undefined}>
            <input
              id="agent-storage-size-name"
              type="text"
              className="af-input w-full"
              value={text.name}
              maxLength={64}
              onChange={(event) => setText((current) => ({ ...current, name: event.target.value }))}
              placeholder="e.g. Large"
              autoComplete="off"
              aria-invalid={showErrors && !!errors.name}
            />
          </Field>
          <Field id="agent-storage-size-storage" label="Storage (GiB)" error={showErrors ? errors.storage : undefined}>
            <input
              id="agent-storage-size-storage"
              type="text"
              inputMode="numeric"
              className="af-input w-full"
              value={text.storage}
              onChange={(event) => setText((current) => ({ ...current, storage: event.target.value }))}
              placeholder="e.g. 20"
              autoComplete="off"
              aria-invalid={showErrors && !!errors.storage}
            />
          </Field>

          {failure && (
            <p
              className="m-0 text-[0.8rem]"
              style={{ color: "var(--err)" }}
              role="alert"
              data-testid="agent-storage-size-error"
            >
              {failure}
            </p>
          )}

          <DialogFooter>
            <button type="button" className="af-btn" onClick={() => onOpenChange(false)}>
              Cancel
            </button>
            <button type="submit" className="af-btn af-btn-primary" disabled={mutation.isPending}>
              {mutation.isPending && <Loader2 size={14} className="animate-spin" />} {size ? "Save" : "Add size"}
            </button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function Field({
  id,
  label,
  error,
  children,
}: {
  id: string;
  label: string;
  error?: string;
  children: React.ReactNode;
}) {
  return (
    <div className="flex flex-col gap-1.5">
      <label className="text-[0.8rem] font-medium" style={{ color: "var(--ink-2)" }} htmlFor={id}>
        {label}
      </label>
      {children}
      {error && (
        <p className="m-0 text-[0.78rem]" style={{ color: "var(--err)" }} role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
