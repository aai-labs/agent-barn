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
import {
  formatIdleWindow as formatWindow,
  IDLE_AUTOSTOP_MAX_DAYS,
  IDLE_AUTOSTOP_MIN_DAYS as MIN_DAYS,
  idleDaysError,
} from "../idle-autostop";

const TITLE = "Idle Agents";
const DESCRIPTION = "Whether running Agents nobody is using are stopped, and after how long.";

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
  // While the platform has it on, it is on here, for at most the platform's days.
  const required = settings?.platformIdleAutostopEnabled ?? false;
  const maxDays = required ? (settings?.platformIdleAutostopDays ?? IDLE_AUTOSTOP_MAX_DAYS) : IDLE_AUTOSTOP_MAX_DAYS;
  const enabled = required || (enabledDraft ?? settings?.effectiveIdleAutostopEnabled ?? true);
  const daysValue = daysDraft ?? (storedDays == null ? "" : String(storedDays));
  const error = idleDaysError(daysValue, maxDays);
  const parsedDays = daysValue.trim() === "" ? null : Number(daysValue);
  const enabledChanged = enabledDraft !== null && enabledDraft !== settings?.effectiveIdleAutostopEnabled;
  const daysChanged = daysDraft !== null && parsedDays !== storedDays;
  const isDirty = !error && (enabledChanged || daysChanged);
  // While required, only a window within the platform's is this organization's doing.
  const setByOrganization = required
    ? storedDays != null && storedDays <= maxDays
    : storedEnabled != null || storedDays != null;
  // An empty field follows the platform, so that is the window a save leaves in effect.
  const resultingDays = parsedDays ?? settings?.platformIdleAutostopDays ?? 7;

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
              <Checkbox
                checked={enabled}
                disabled={required}
                onCheckedChange={(checked) => setEnabledDraft(checked === true)}
              />
              Stop Agents nobody is using
            </label>
            {required && (
              <p className="m-0 text-[0.8rem]" style={{ color: "var(--ink-3)" }}>
                The platform stops idle Agents in every organization after {formatWindow(maxDays)} at most. You can
                choose fewer days.
              </p>
            )}
            <label
              className="flex flex-col gap-1.5 text-[0.84rem] font-medium"
              style={{ color: "var(--ink)" }}
            >
              Stop after (days)
              <Input
                type="number"
                inputMode="numeric"
                min={MIN_DAYS}
                max={maxDays}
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
            <Fact label="Set by">{setByOrganization ? "This organization" : "The platform"}</Fact>
          </dl>
        )}
      </div>
    </SettingsSection>
  );
}
