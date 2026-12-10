"use client";

import { useState } from "react";
import { Loader2 } from "lucide-react";

import { SettingsErrorText } from "@/components/settings/settings-error-text";
import { SettingsSection } from "@/components/settings/settings-section";
import { Checkbox } from "@/components/ui/checkbox";
import { Fact } from "@/features/spend-limits/components/fact";

import { useAgentSettings } from "../hooks/use-agent-settings";
import { useUpdateAgentSettings } from "../hooks/use-update-agent-settings";

const TITLE = "Storage emails";
const DESCRIPTION = "Whether owners and admins are emailed when an Agent's storage is close to full.";
const LABEL = "Email owners and admins when an Agent's storage is close to full";

/** Settings → Agents → Storage emails: one card, so it owns its own editing state. */
export function AgentStorageEmailsPanel({ canEdit }: { canEdit: boolean }) {
  const [editing, setEditing] = useState(false);
  const { settings, isLoading } = useAgentSettings();
  const updateSettings = useUpdateAgentSettings({ toastOnError: false });
  const [draft, setDraft] = useState<boolean | null>(null);

  const stored = settings?.effectiveVolumeAlertsEnabled ?? true;
  const enabled = draft ?? stored;
  const isDirty = draft !== null && draft !== stored;

  function reset() {
    setDraft(null);
    updateSettings.reset();
  }

  return (
    <SettingsSection
      title={TITLE}
      description={DESCRIPTION}
      canEdit={canEdit}
      editing={editing}
      onEdit={() => setEditing((current) => !current)}
      onApply={async () => {
        await updateSettings.mutateAsync({ volumeAlertsEnabled: draft });
        reset();
      }}
      onCancel={() => {
        reset();
        setEditing(false);
      }}
      onApplied={() => setEditing(false)}
      applyDisabled={!isDirty || updateSettings.isPending}
      errorsShownInline
      applyLabel="Save"
      applyPendingLabel="Saving…"
      confirm={{
        title: enabled ? "Email owners and admins about storage?" : "Stop storage emails?",
        description: enabled
          ? "Owners and admins are emailed when an Agent's storage is three-quarters full, and again when it is 90% full."
          : "Owners and admins are no longer emailed when an Agent's storage is close to full. The Agent's page still says so.",
      }}
    >
      {isLoading || !settings ? (
        <div className="flex items-center gap-2 text-[0.84rem]" style={{ color: "var(--ink-3)" }}>
          <Loader2 size={15} className="animate-spin" /> Loading storage emails…
        </div>
      ) : editing && canEdit ? (
        <div className="flex max-w-xl flex-col gap-4">
          <label className="flex items-center gap-2 text-[0.84rem] font-medium" style={{ color: "var(--ink)" }}>
            <Checkbox checked={enabled} onCheckedChange={(checked) => setDraft(checked === true)} />
            {LABEL}
          </label>
          <p className="m-0 text-[0.8rem]" style={{ color: "var(--ink-3)" }}>
            One email when an Agent&apos;s storage is three-quarters full, and another when it is 90% full. The
            Agent&apos;s page says so either way.
          </p>
          {updateSettings.error && (
            <SettingsErrorText>
              {updateSettings.error instanceof Error ? updateSettings.error.message : "Save failed"}
            </SettingsErrorText>
          )}
        </div>
      ) : (
        <dl className="grid gap-x-8 gap-y-4 sm:grid-cols-2">
          <Fact label="Storage emails">{settings.effectiveVolumeAlertsEnabled ? "On" : "Off"}</Fact>
        </dl>
      )}
    </SettingsSection>
  );
}
