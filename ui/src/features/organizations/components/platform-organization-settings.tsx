"use client";

import { useState } from "react";
import { Pencil } from "lucide-react";

import { AppErrorState } from "@/components/app-error-state";
import { MAX_BOT_LIMIT } from "@/features/agents/utils";
import { getErrorDisplay } from "@/shared/api/error/get-error-display";

import { useOrganizationSettings } from "../hooks/use-organization-settings";

// The API's bounds. The agent bound only stops a typo; a Bot's slot names its ports, so
// no more than ten fit in an agent.
const MAX_DEFAULT_AGENT_LIMIT = 1000;

function agentsLabel(count: number) {
  return `${count} ${count === 1 ? "agent" : "agents"}`;
}

function botsLabel(count: number) {
  return `${count} ${count === 1 ? "bot" : "bots"} per agent`;
}

function parseWhole(raw: string, min: number, max: number): number | null {
  const parsed = Number(raw.trim());
  return raw.trim() !== "" && Number.isInteger(parsed) && parsed >= min && parsed <= max ? parsed : null;
}

type Draft = { agents: string; bots: string };

/** The Organizations section of the platform settings page: what every organization gets. */
export function PlatformOrganizationSettings() {
  const { organizationSettings, isLoading, error, reload, saveSettings, isSaving, saveError, resetSave } =
    useOrganizationSettings();
  const [draft, setDraft] = useState<Draft | null>(null);
  const [saved, setSaved] = useState(false);

  if (isLoading) return <p className="m-0">Loading organization settings…</p>;
  if (error || !organizationSettings)
    return <AppErrorState error={error} title="Could not load organization settings" onRetry={() => void reload()} />;

  const agentLimit = draft === null ? null : parseWhole(draft.agents, 1, MAX_DEFAULT_AGENT_LIMIT);
  const botLimit = draft === null ? null : parseWhole(draft.bots, 0, MAX_BOT_LIMIT);
  const agentsInvalid = draft !== null && agentLimit === null;
  const botsInvalid = draft !== null && botLimit === null;

  function change(next: Partial<Draft>) {
    setDraft((current) => (current === null ? current : { ...current, ...next }));
    setSaved(false);
    resetSave();
  }

  async function submit() {
    if (agentLimit === null || botLimit === null || !organizationSettings) return;
    // Only what changed, so each save audits what the Platform Administrator meant to change.
    const changes: { defaultAgentLimit?: number; defaultBotLimit?: number } = {};
    if (agentLimit !== organizationSettings.defaultAgentLimit) changes.defaultAgentLimit = agentLimit;
    if (botLimit !== organizationSettings.defaultBotLimit) changes.defaultBotLimit = botLimit;
    try {
      if (Object.keys(changes).length > 0) await saveSettings(changes);
      setDraft(null);
      setSaved(true);
    } catch {
      /* The error stays beside the field. */
    }
  }

  return (
    <section className="af-card overflow-hidden" aria-label="Organization settings">
      <div className="p-5">
        {draft !== null ? (
          <div className="flex flex-col gap-5">
            <div>
              <label className="mb-2 block text-sm font-medium" htmlFor="default-agent-limit">
                Default agent limit
              </label>
              <input
                id="default-agent-limit"
                inputMode="numeric"
                className="af-input max-w-[8rem]"
                value={draft.agents}
                aria-invalid={agentsInvalid}
                onChange={(event) => change({ agents: event.target.value })}
              />
              {agentsInvalid && (
                <p className="mt-2 text-sm" style={{ color: "var(--err)" }}>
                  Enter a whole number from 1 to 1,000.
                </p>
              )}
              <p className="mb-0 mt-2 text-sm" style={{ color: "var(--ink-3)" }}>
                How many agents an organization may run, unless you&apos;ve set its own limit. Trials follow the
                trial setting instead. An organization already over a lower limit keeps its agents but can&apos;t
                hire more. Bots don&apos;t count toward it.
              </p>
            </div>
            <div>
              <label className="mb-2 block text-sm font-medium" htmlFor="default-bot-limit">
                Default bot limit
              </label>
              <input
                id="default-bot-limit"
                inputMode="numeric"
                className="af-input max-w-[8rem]"
                value={draft.bots}
                aria-invalid={botsInvalid}
                onChange={(event) => change({ bots: event.target.value })}
              />
              {botsInvalid && (
                <p className="mt-2 text-sm" style={{ color: "var(--err)" }}>
                  Enter a whole number from 0 to {MAX_BOT_LIMIT}.
                </p>
              )}
              <p className="mb-0 mt-2 text-sm" style={{ color: "var(--ink-3)" }}>
                How many bots each agent may hold, unless its organization or tier sets its own. Bots share their
                agent&apos;s memory. An agent already over a lower limit keeps its bots but can&apos;t add more.
              </p>
            </div>
          </div>
        ) : (
          <dl className="m-0 grid gap-4 sm:grid-cols-2">
            <div>
              <dt
                className="mb-2 text-[0.7rem] font-semibold uppercase tracking-[0.08em]"
                style={{ color: "var(--ink-4)" }}
              >
                Default agent limit
              </dt>
              <dd className="m-0 text-[0.9rem]">{agentsLabel(organizationSettings.defaultAgentLimit)}</dd>
            </div>
            <div>
              <dt
                className="mb-2 text-[0.7rem] font-semibold uppercase tracking-[0.08em]"
                style={{ color: "var(--ink-4)" }}
              >
                Default bot limit
              </dt>
              <dd className="m-0 text-[0.9rem]">{botsLabel(organizationSettings.defaultBotLimit)}</dd>
            </div>
          </dl>
        )}
        {saveError && (
          <p className="mt-3 text-sm" role="alert" style={{ color: "var(--err)" }}>
            {getErrorDisplay(saveError).description}
          </p>
        )}
        {saved && (
          <p className="mb-0 mt-3 text-sm" role="status">
            Organization settings saved.
          </p>
        )}
      </div>
      <footer className="flex flex-wrap justify-end gap-2 border-t px-5 py-3" style={{ borderColor: "var(--line)" }}>
        {draft !== null ? (
          <>
            <button
              className="af-btn"
              disabled={isSaving}
              onClick={() => {
                setDraft(null);
                resetSave();
              }}
            >
              Cancel
            </button>
            <button
              className="af-btn af-btn-primary"
              disabled={agentsInvalid || botsInvalid || isSaving}
              onClick={() => void submit()}
            >
              {isSaving ? "Saving…" : "Save"}
            </button>
          </>
        ) : (
          <button
            className="af-btn"
            onClick={() => {
              setDraft({
                agents: String(organizationSettings.defaultAgentLimit),
                bots: String(organizationSettings.defaultBotLimit),
              });
              setSaved(false);
            }}
          >
            <Pencil size={14} /> Edit
          </button>
        )}
      </footer>
    </section>
  );
}
