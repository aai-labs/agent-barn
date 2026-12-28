import { useId, useState } from "react";

import { ConfirmationDialog } from "@/components/confirmation-dialog";
import { getErrorDisplay } from "@/shared/api/error/get-error-display";

import { MAX_BOT_LIMIT } from "@/features/agents/utils";

import { useSetBotLimit } from "../hooks/use-set-bot-limit";
import type { PlatformOrganization } from "../schemas";

function describe(limit: number | null | undefined) {
  if (limit == null) return "—";
  return `${limit} ${limit === 1 ? "bot" : "bots"} per agent`;
}

/** Empty for "use the default", NaN for anything that is not a whole number from 0 to MAX_BOT_LIMIT. */
function parseLimit(raw: string): number | null {
  const trimmed = raw.trim();
  if (trimmed === "") return null;
  return /^\d+$/.test(trimmed) && Number(trimmed) <= MAX_BOT_LIMIT ? Number(trimmed) : Number.NaN;
}

/** How many bots each of an organization's agents may hold, and the Platform Administrator's way to change it. */
export function BotLimitCard({ organization }: { organization: PlatformOrganization }) {
  const [editing, setEditing] = useState(false);
  const [value, setValue] = useState("");
  const inputId = useId();
  const hintId = `${inputId}-hint`;
  const errorId = `${inputId}-error`;
  const setLimit = useSetBotLimit(organization.id);

  const parsed = parseLimit(value);
  const invalid = Number.isNaN(parsed);
  const own = organization.botLimit ?? null;

  return (
    <section className="af-card mb-9 p-5" aria-label="Bots">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0 flex-1">
          <h2 className="m-0 text-[15px] font-semibold" style={{ color: "var(--ink)" }}>
            Bots
          </h2>
          <p className="mb-0 mt-1 text-[13.5px] leading-relaxed" style={{ color: "var(--ink-3)" }}>
            {describe(organization.botLimitInForce)} ·{" "}
            {own != null
              ? "Set for this organization"
              : organization.tier
                ? `The ${organization.tier.name} tier's`
                : "The default"}
          </p>
        </div>
        <button
          type="button"
          className="af-btn"
          onClick={() => {
            setValue(own == null ? "" : String(own));
            setLimit.reset();
            setEditing(true);
          }}
        >
          Change
        </button>
      </div>
      <ConfirmationDialog
        open={editing}
        onOpenChange={setEditing}
        title={`How many bots may each of ${organization.name}'s agents hold?`}
        description="Bots its agents already hold are kept; a lower limit only stops new ones. Bots share their agent's memory."
        confirmLabel="Save"
        pendingLabel="Saving…"
        isPending={setLimit.isPending}
        confirmDisabled={invalid}
        onConfirm={async () => {
          if (invalid) return;
          try {
            await setLimit.mutateAsync(parsed);
            setEditing(false);
          } catch {
            /* The error stays in the dialog. */
          }
        }}
      >
        <div className="flex flex-col gap-1.5">
          <label htmlFor={inputId} className="text-[0.84rem] font-medium" style={{ color: "var(--ink)" }}>
            Bots per agent
          </label>
          <div className="flex flex-wrap items-center gap-3">
            <input
              id={inputId}
              className="af-input"
              style={{ width: 120 }}
              inputMode="numeric"
              value={value}
              aria-invalid={invalid ? true : undefined}
              aria-describedby={invalid ? `${hintId} ${errorId}` : hintId}
              onChange={(event) => setValue(event.target.value)}
            />
            {value.trim() !== "" && (
              <button
                type="button"
                className="text-[0.84rem] underline underline-offset-2"
                style={{ color: "var(--ink-2)" }}
                onClick={() => setValue("")}
              >
                Use the default
              </button>
            )}
          </div>
          <p id={hintId} className="m-0 text-[0.8rem]" style={{ color: "var(--ink-3)" }}>
            Leave empty to use {organization.tier ? `the ${organization.tier.name} tier's limit` : "the default"}.
          </p>
          {invalid && (
            <p id={errorId} className="m-0 text-[0.8rem]" role="alert" style={{ color: "var(--err)" }}>
              Enter a whole number from 0 to {MAX_BOT_LIMIT}.
            </p>
          )}
        </div>
        {setLimit.isError && (
          <p className="mb-0 mt-3 text-[13px]" role="alert" style={{ color: "var(--err)" }}>
            {getErrorDisplay(setLimit.error).description}
          </p>
        )}
      </ConfirmationDialog>
    </section>
  );
}
