"use client";

import { useState } from "react";
import { ShieldAlert } from "lucide-react";

import { ConfirmationDialog } from "@/components/confirmation-dialog";
import type { Agent } from "@/features/agents/schemas";
import { formatDate } from "@/shared/date";

import { useReleaseQuarantine } from "../hooks/use-agent-anomalies";
import { AnomalyAlert, errorMessage } from "./anomaly-alert";

const TITLE = "Stopped for unusual activity";

/** Why a quarantined Agent is stopped, and its release for Owners and Admins. */
export function QuarantineBanner({ agent, canRelease }: { agent: Agent; canRelease: boolean }) {
  const release = useReleaseQuarantine(agent.id);
  const [open, setOpen] = useState(false);
  if (!agent.quarantinedAt) return null;

  return (
    <section
      aria-label={TITLE}
      className="af-card flex flex-wrap items-start justify-between gap-3 px-5 py-4"
      style={{ borderColor: "var(--err)" }}
    >
      <div className="flex min-w-0 items-start gap-3">
        <ShieldAlert size={18} style={{ color: "var(--err)" }} className="mt-0.5 shrink-0" />
        <div>
          <h3 className="m-0 text-[0.98rem] font-semibold" style={{ color: "var(--ink)" }}>
            {TITLE}
          </h3>
          <p className="m-0 text-[0.86rem]" style={{ color: "var(--ink-2)" }}>
            {agent.name} was stopped on {formatDate(agent.quarantinedAt)} because of critical unusual activity, and
            can&apos;t start until it&apos;s released. Resolve the critical items below first.
          </p>
        </div>
      </div>
      {canRelease && (
        <button
          type="button"
          className="af-btn af-btn-sm"
          onClick={() => {
            release.reset();
            setOpen(true);
          }}
        >
          Release
        </button>
      )}
      <ConfirmationDialog
        open={open}
        onOpenChange={setOpen}
        title={`Release ${agent.name}?`}
        description="It stays stopped until someone starts it."
        confirmLabel="Release"
        icon={<ShieldAlert size={18} />}
        isPending={release.isPending}
        onConfirm={async () => {
          try {
            await release.mutateAsync();
            setOpen(false);
          } catch {
            // Shown below from release.error.
          }
        }}
      >
        {release.error && (
          <div className="mt-4">
            <AnomalyAlert title={`${agent.name} wasn't released`}>
              {errorMessage(release.error, "The release failed. Try again.")}
            </AnomalyAlert>
          </div>
        )}
      </ConfirmationDialog>
    </section>
  );
}
