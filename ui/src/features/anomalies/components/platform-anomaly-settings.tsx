"use client";

import { useState } from "react";
import { ShieldAlert } from "lucide-react";

import { AppErrorState } from "@/components/app-error-state";
import { ConfirmationDialog } from "@/components/confirmation-dialog";
import { SettingsErrorText } from "@/components/settings/settings-error-text";

import { usePlatformAnomalyDetection } from "../hooks/use-platform-anomaly-detection";
import { BASELINE_DAYS } from "../utils";
import { Switch } from "./unusual-activity-panel";

const LABEL_ID = "platform-unusual-activity-toggle-label";
const WHAT_IT_DOES = `Each Agent's activity is compared with what is normal for that Agent over the last ${BASELINE_DAYS} days. Organizations whose tier includes the checks get them unless they turn them off.`;
const COST =
  "Checks may use an AI model provider, and any cost is billed to each Agent's spend. An Agent with critical unusual activity is stopped until an Owner or Admin releases it.";

/** The Unusual activity section of the platform settings page: the checks, on or off for every Organization. */
export function PlatformAnomalySettings() {
  const { settings, isLoading, error, refetch, setEnabled, isSaving, pendingEnabled, saveError } =
    usePlatformAnomalyDetection();
  // The value being confirmed; null while no confirmation is open.
  const [confirming, setConfirming] = useState<boolean | null>(null);

  if (isLoading) return <p className="m-0">Loading unusual activity settings…</p>;
  if (error || !settings)
    return (
      <AppErrorState
        error={error}
        title="Could not load unusual activity settings"
        onRetry={() => void refetch()}
      />
    );

  return (
    <section className="af-card flex flex-col gap-4 p-5" aria-label="Unusual activity settings">
      <p className="m-0 max-w-2xl text-[0.86rem]" style={{ color: "var(--ink-2)" }}>
        {WHAT_IT_DOES} {COST}
      </p>
      <Switch
        labelId={LABEL_ID}
        label="Check Agents for unusual activity"
        checked={pendingEnabled ?? settings.enabled}
        disabled={isSaving}
        onChange={setConfirming}
      />
      <p className="m-0 max-w-2xl text-[0.84rem]" style={{ color: "var(--ink-3)" }}>
        A change reaches every organization at the next check, within 15 minutes.
      </p>
      {saveError && (
        <SettingsErrorText>
          {saveError instanceof Error ? saveError.message : "Changing unusual activity checks failed."}
        </SettingsErrorText>
      )}
      <ConfirmationDialog
        open={confirming !== null}
        onOpenChange={(open) => {
          if (!open) setConfirming(null);
        }}
        title={confirming ? "Turn unusual activity checks on?" : "Turn unusual activity checks off?"}
        description={
          confirming
            ? "Every organization whose tier includes the checks starts being checked, and pays for what the checks spend, unless it turned them off."
            : "Checks stop for every organization and unusual activity disappears from their pages. What was flagged is kept, and Agents already stopped stay stopped until released."
        }
        confirmLabel={confirming ? "Turn on" : "Turn off"}
        icon={<ShieldAlert size={18} />}
        isPending={isSaving}
        onConfirm={() => {
          if (confirming !== null) setEnabled(confirming);
          setConfirming(null);
        }}
      />
    </section>
  );
}
