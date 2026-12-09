"use client";

import { useState } from "react";
import { Loader2 } from "lucide-react";

import { AppErrorState } from "@/components/app-error-state";
import { SettingsErrorText } from "@/components/settings/settings-error-text";
import { SettingsSection } from "@/components/settings/settings-section";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Fact } from "@/features/spend-limits/components/fact";

import { usePlatformIdleAutostop } from "../hooks/use-platform-idle-autostop";
import { formatIdleWindow, IDLE_AUTOSTOP_MAX_DAYS, IDLE_AUTOSTOP_MIN_DAYS, idleDaysError } from "../idle-autostop";

/** Platform settings → Idle Agents: idle autostop for every organization, and the longest window allowed. */
export function PlatformIdleAutostopSettings() {
  const { settings, isLoading, error, refetch, save, isSaving, saveError, resetSave } = usePlatformIdleAutostop();
  const [editing, setEditing] = useState(false);
  const [enabledDraft, setEnabledDraft] = useState<boolean | null>(null);
  const [daysDraft, setDaysDraft] = useState<string | null>(null);

  if (isLoading)
    return (
      <div className="flex items-center gap-2 text-[0.84rem]" style={{ color: "var(--ink-3)" }}>
        <Loader2 size={15} className="animate-spin" /> Loading idle Agent settings…
      </div>
    );
  if (error || !settings)
    return <AppErrorState error={error} title="Could not load idle Agent settings" onRetry={() => void refetch()} />;

  const enabled = enabledDraft ?? settings.enabled;
  const daysValue = daysDraft ?? String(settings.maxIdleDays);
  const daysMissing = daysValue.trim() === "";
  const fieldError = daysMissing ? "Enter how many days." : idleDaysError(daysValue);
  const days = Number(daysValue);
  const isDirty = !fieldError && (enabled !== settings.enabled || days !== settings.maxIdleDays);

  function reset() {
    setEnabledDraft(null);
    setDaysDraft(null);
    resetSave();
  }

  return (
    <SettingsSection
      title="Idle Agents"
      description="Whether running Agents nobody is using are stopped in every organization, and after how long at most."
      canEdit
      editing={editing}
      onEdit={() => setEditing((current) => !current)}
      onApply={async () => {
        await save({ enabled, maxIdleDays: days });
        reset();
      }}
      onCancel={() => {
        reset();
        setEditing(false);
      }}
      onApplied={() => setEditing(false)}
      applyDisabled={!isDirty || isSaving}
      errorsShownInline
      applyLabel="Save"
      applyPendingLabel="Saving…"
      confirm={{
        title: enabled ? "Stop idle Agents in every organization?" : "Let organizations keep idle Agents running?",
        description: enabled
          ? `In every organization, a running Agent that has had no messages and made no model calls for ${formatIdleWindow(days)} is stopped. Organizations may choose a shorter time but not turn this off. One that chose longer is held to ${formatIdleWindow(days)}.`
          : `Idle Agents are stopped only in organizations that turn it on. Those that do and choose no time of their own use ${formatIdleWindow(days)}.`,
      }}
    >
      {editing ? (
        <div className="flex max-w-xl flex-col gap-4">
          <label className="flex items-center gap-2 text-[0.84rem] font-medium" style={{ color: "var(--ink)" }}>
            <Checkbox checked={enabled} onCheckedChange={(checked) => setEnabledDraft(checked === true)} />
            Stop Agents nobody is using, in every organization
          </label>
          <label className="flex flex-col gap-1.5 text-[0.84rem] font-medium" style={{ color: "var(--ink)" }}>
            {enabled ? "Stop after at most (days)" : "Stop after (days), where an organization turns it on"}
            <Input
              type="number"
              inputMode="numeric"
              min={IDLE_AUTOSTOP_MIN_DAYS}
              max={IDLE_AUTOSTOP_MAX_DAYS}
              step={1}
              className="max-w-40"
              value={daysValue}
              onChange={(event) => setDaysDraft(event.target.value)}
              aria-invalid={fieldError ? true : undefined}
            />
          </label>
          <p className="m-0 text-[0.8rem]" style={{ color: "var(--ink-3)" }}>
            {enabled
              ? "Organizations may choose fewer days, not more. Those that choose none use this."
              : "Organizations that turn it on and choose no time of their own use this."}{" "}
            The change is applied by the next daily check.
          </p>
          {fieldError && <SettingsErrorText>{fieldError}</SettingsErrorText>}
          {saveError && (
            <SettingsErrorText>{saveError instanceof Error ? saveError.message : "Save failed"}</SettingsErrorText>
          )}
        </div>
      ) : (
        <dl className="grid gap-x-8 gap-y-4 sm:grid-cols-2">
          <Fact label="Idle Agents">
            {settings.enabled
              ? `Stopped after ${formatIdleWindow(settings.maxIdleDays)} unused, at most`
              : "Stopped only where an organization turns it on"}
          </Fact>
          <Fact label="Organizations may">
            {settings.enabled
              ? `Choose up to ${formatIdleWindow(settings.maxIdleDays)}, not turn it off`
              : "Turn it on, with any time up to 90 days"}
          </Fact>
          <Fact label="Set by">{settings.updatedAt ? "A Platform Administrator" : "This deployment"}</Fact>
        </dl>
      )}
    </SettingsSection>
  );
}
