"use client";

import { useState } from "react";
import { Loader2 } from "lucide-react";

import { SettingsErrorText } from "@/components/settings/settings-error-text";
import { SettingsSection } from "@/components/settings/settings-section";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Fact } from "@/features/spend-limits/components/fact";

import { useAgentSettings } from "../hooks/use-agent-settings";
import { useUpdateAgentSettings } from "../hooks/use-update-agent-settings";

// Whole days: the sweep runs once a day, so a shorter window could not be kept.
const MIN_DAYS = 1;
const MAX_DAYS = 90;
const TITLE = "Idle Agents";
const DESCRIPTION = "Whether running Agents nobody is using are stopped, and after how long.";

function formatWindow(days: number) {
  return days === 1 ? "1 day" : `${days} days`;
}

function daysError(value: string): string | null {
  if (value.trim() === "") return null;
  const days = Number(value);
  if (!Number.isInteger(days) || days < MIN_DAYS || days > MAX_DAYS) {
    return `Enter a whole number of days from ${MIN_DAYS} to ${MAX_DAYS}.`;
  }
  return null;
}

/** Settings → Idle Agents: one card, so it owns its own editing state. */
export function AgentIdleAutostopPanel({ canEdit }: { canEdit: boolean }) {
  const [editing, setEditing] = useState(false);
  return (
    <AgentIdleAutostopSection canEdit={canEdit} editing={editing} onEdit={() => setEditing((current) => !current)} />
  );
}

function AgentIdleAutostopSection({
  canEdit,
  editing,
  onEdit,
}: {
  canEdit: boolean;
  editing: boolean;
  onEdit: () => void;
}) {
  const { settings, isLoading } = useAgentSettings();
  const updateSettings = useUpdateAgentSettings({ toastOnError: false });
  const [enabledDraft, setEnabledDraft] = useState<boolean | null>(null);
  const [daysDraft, setDaysDraft] = useState<string | null>(null);

  const storedEnabled = settings?.idleAutostopEnabled ?? null;
  const storedDays = settings?.idleAutostopDays ?? null;
  const enabled = enabledDraft ?? settings?.effectiveIdleAutostopEnabled ?? true;
  const daysValue = daysDraft ?? (storedDays == null ? "" : String(storedDays));
  const error = daysError(daysValue);
  const parsedDays = daysValue.trim() === "" ? null : Number(daysValue);
  const enabledChanged = enabledDraft !== null && enabledDraft !== settings?.effectiveIdleAutostopEnabled;
  const daysChanged = daysDraft !== null && parsedDays !== storedDays;
  const isDirty = !error && (enabledChanged || daysChanged);
  const resultingDays = parsedDays ?? settings?.effectiveIdleAutostopDays ?? 7;

  function reset() {
    setEnabledDraft(null);
    setDaysDraft(null);
    updateSettings.reset();
  }

  return (
    <SettingsSection
      title={TITLE}
      description={DESCRIPTION}
      canEdit={canEdit}
      editing={editing}
      onEdit={onEdit}
      onApply={async () => {
        await updateSettings.mutateAsync({
          ...(enabledChanged ? { idleAutostopEnabled: enabledDraft } : {}),
          ...(daysChanged ? { idleAutostopDays: parsedDays } : {}),
        });
        reset();
      }}
      onCancel={() => {
        reset();
        onEdit();
      }}
      onApplied={onEdit}
      applyDisabled={!isDirty || updateSettings.isPending}
      errorsShownInline
      applyLabel="Save"
      applyPendingLabel="Saving…"
      confirm={{
        title: enabled ? "Stop idle Agents?" : "Keep idle Agents running?",
        description: enabled
          ? `A running Agent that has had no messages and made no model calls for ${formatWindow(resultingDays)} is stopped. It does not start again by itself: messages sent to it go unanswered until someone starts it.`
          : "Running Agents are no longer stopped when nobody uses them.",
      }}
    >
      <div className="flex flex-col gap-4">
        {isLoading || !settings ? (
          <div className="flex items-center gap-2 text-[0.84rem]" style={{ color: "var(--ink-3)" }}>
            <Loader2 size={15} className="animate-spin" /> Loading Agent defaults…
          </div>
        ) : editing && canEdit ? (
          <div className="flex max-w-xl flex-col gap-4">
            <label className="flex items-center gap-2 text-[0.84rem] font-medium" style={{ color: "var(--ink)" }}>
              <Checkbox checked={enabled} onCheckedChange={(checked) => setEnabledDraft(checked === true)} />
              Stop Agents nobody is using
            </label>
            <label
              className="flex flex-col gap-1.5 text-[0.84rem] font-medium"
              style={{ color: "var(--ink)" }}
            >
              Stop after (days)
              <Input
                type="number"
                inputMode="numeric"
                min={MIN_DAYS}
                max={MAX_DAYS}
                step={1}
                className="max-w-40"
                value={daysValue}
                onChange={(event) => setDaysDraft(event.target.value)}
                placeholder={String(settings.effectiveIdleAutostopDays)}
                disabled={!enabled}
                aria-invalid={error ? true : undefined}
              />
            </label>
            <p className="m-0 text-[0.8rem]" style={{ color: "var(--ink-3)" }}>
              Messages either way and model calls, scheduled ones included, count as use. Clear the field to use the
              platform default.
            </p>
            {error && <SettingsErrorText>{error}</SettingsErrorText>}
            {updateSettings.error && (
              <SettingsErrorText>
                {updateSettings.error instanceof Error ? updateSettings.error.message : "Save failed"}
              </SettingsErrorText>
            )}
          </div>
        ) : (
          <dl className="grid gap-x-8 gap-y-4 sm:grid-cols-2">
            <Fact label="Idle Agents">
              {settings.effectiveIdleAutostopEnabled
                ? `Stopped after ${formatWindow(settings.effectiveIdleAutostopDays)} unused`
                : "Kept running"}
            </Fact>
            <Fact label="Set by">
              {storedEnabled == null && storedDays == null ? "The platform" : "This organization"}
            </Fact>
          </dl>
        )}
      </div>
    </SettingsSection>
  );
}
