"use client";

import { useState } from "react";
import { Pencil } from "lucide-react";

import { AppErrorState } from "@/components/app-error-state";
import { getErrorDisplay } from "@/shared/api/error/get-error-display";

import { useTrialSettings } from "../hooks/use-trial-settings";
import type { SignupDomainMode } from "../schemas";

type Draft = { mode: SignupDomainMode; blocked: string; allowed: string; maySubscribe: boolean };

const MODES: { value: SignupDomainMode; label: string; description: string }[] = [
  { value: "any", label: "Any email domain", description: "Anyone with a Google account can start a trial." },
  {
    value: "blocklist",
    label: "Block listed domains",
    description: "Every domain except the ones you list. Starts with common free email providers.",
  },
  { value: "allowlist", label: "Allow only listed domains", description: "Only the domains you list can start a trial." },
];

const MODE_LABELS: Record<SignupDomainMode, string> = {
  any: "Any email domain",
  blocklist: "Listed domains blocked",
  allowlist: "Only listed domains allowed",
};

/** One domain per line; commas and spaces separate too. */
function parseDomains(raw: string): string[] {
  return raw
    .split(/[\s,]+/)
    .map((domain) => domain.trim())
    .filter(Boolean);
}

function domainsLabel(count: number) {
  return `${count} ${count === 1 ? "domain" : "domains"}`;
}

function same(left: string[], right: string[]) {
  return left.length === right.length && left.every((domain, index) => domain === right[index]);
}

/** Which email domains may start a trial, on the Signup & trials section of platform settings. */
export function PlatformSignupDomains() {
  const { trialSettings, isLoadingTrialSettings, trialSettingsError, reloadTrialSettings, saveSettings, isSaving, saveError, resetSave } =
    useTrialSettings();
  const [draft, setDraft] = useState<Draft | null>(null);
  const [saved, setSaved] = useState(false);

  if (isLoadingTrialSettings) return <p className="m-0">Loading sign-up domains…</p>;
  if (trialSettingsError || !trialSettings)
    return (
      <AppErrorState error={trialSettingsError} title="Could not load sign-up domains" onRetry={() => void reloadTrialSettings()} />
    );

  const savedMode = trialSettings.signupDomainMode ?? "any";
  const savedBlocked = trialSettings.blockedDomains ?? [];
  const savedAllowed = trialSettings.allowedDomains ?? [];
  const savedMaySubscribe = trialSettings.refusedDomainsMaySubscribe ?? false;
  const blocked = draft === null ? savedBlocked : parseDomains(draft.blocked);
  const allowed = draft === null ? savedAllowed : parseDomains(draft.allowed);
  const allowlistEmpty = draft?.mode === "allowlist" && allowed.length === 0;
  const unchanged =
    draft !== null &&
    draft.mode === savedMode &&
    draft.maySubscribe === savedMaySubscribe &&
    same([...blocked].sort(), [...savedBlocked].sort()) &&
    same([...allowed].sort(), [...savedAllowed].sort());

  function change(next: Partial<Draft>) {
    setDraft((current) => (current ? { ...current, ...next } : current));
    setSaved(false);
    resetSave();
  }

  async function submit() {
    if (draft === null || allowlistEmpty) return;
    try {
      await saveSettings({
        signupDomainMode: draft.mode,
        blockedDomains: blocked,
        allowedDomains: allowed,
        refusedDomainsMaySubscribe: draft.maySubscribe,
      });
      setDraft(null);
      setSaved(true);
    } catch {
      /* The error stays beside the fields. */
    }
  }

  return (
    <section className="af-card overflow-hidden" aria-label="Sign-up domains">
      <header className="border-b px-5 py-3" style={{ borderColor: "var(--line)" }}>
        <h2 className="m-0 text-sm font-semibold">Sign-up domains</h2>
        <p className="m-0 mt-1 text-[0.84rem]" style={{ color: "var(--ink-3)" }}>
          Choose which email domains can start a trial. People who already have an account can always sign in.
        </p>
      </header>
      <div className="p-5">
        {draft !== null ? (
          <div className="flex flex-col gap-5">
            <fieldset className="m-0 border-0 p-0">
              <legend className="mb-2 text-sm font-medium">Who can start a trial</legend>
              <div className="flex flex-col gap-3">
                {MODES.map((mode) => (
                  <label key={mode.value} className="flex cursor-pointer items-start gap-3">
                    <input
                      type="radio"
                      name="signup-domain-mode"
                      className="mt-1"
                      value={mode.value}
                      checked={draft.mode === mode.value}
                      disabled={isSaving}
                      onChange={() => change({ mode: mode.value })}
                    />
                    <span>
                      <span className="block text-sm">{mode.label}</span>
                      <span className="block text-sm" style={{ color: "var(--ink-3)" }}>
                        {mode.description}
                      </span>
                    </span>
                  </label>
                ))}
              </div>
            </fieldset>
            {draft.mode === "blocklist" && (
              <div>
                <label className="mb-2 block text-sm font-medium" htmlFor="blocked-domains">
                  Blocked domains
                </label>
                <textarea
                  id="blocked-domains"
                  className="af-input min-h-[10rem] max-w-[24rem] font-mono text-[0.82rem]"
                  value={draft.blocked}
                  onChange={(event) => change({ blocked: event.target.value })}
                />
                <p className="mb-0 mt-2 text-sm" style={{ color: "var(--ink-3)" }}>
                  One domain per line. A listed domain also blocks its subdomains.
                </p>
              </div>
            )}
            {draft.mode === "allowlist" && (
              <div>
                <label className="mb-2 block text-sm font-medium" htmlFor="allowed-domains">
                  Allowed domains
                </label>
                <textarea
                  id="allowed-domains"
                  className="af-input min-h-[10rem] max-w-[24rem] font-mono text-[0.82rem]"
                  placeholder="example.com"
                  value={draft.allowed}
                  aria-invalid={allowlistEmpty}
                  onChange={(event) => change({ allowed: event.target.value })}
                />
                {allowlistEmpty && (
                  <p role="alert" className="mt-2 text-sm" style={{ color: "var(--err)" }}>
                    Add at least one allowed domain.
                  </p>
                )}
                <p className="mb-0 mt-2 text-sm" style={{ color: "var(--ink-3)" }}>
                  One domain per line. A listed domain also allows its subdomains.
                </p>
              </div>
            )}
            <div>
              <div className="flex items-center justify-between gap-4">
                <label htmlFor="refused-may-subscribe" className="text-sm font-medium">
                  Still allow paid sign-up
                </label>
                <button
                  id="refused-may-subscribe"
                  type="button"
                  role="switch"
                  aria-checked={draft.maySubscribe}
                  aria-describedby="refused-may-subscribe-description"
                  disabled={isSaving}
                  onClick={() => change({ maySubscribe: !draft.maySubscribe })}
                  className="relative h-6 w-11 shrink-0 rounded-full transition-colors disabled:opacity-50"
                  style={{ backgroundColor: draft.maySubscribe ? "var(--ink)" : "var(--line)" }}
                >
                  <span
                    aria-hidden
                    className={`absolute left-1 top-1 h-4 w-4 rounded-full bg-white transition-transform ${draft.maySubscribe ? "translate-x-5" : ""}`}
                  />
                </button>
              </div>
              <p id="refused-may-subscribe-description" className="mb-0 mt-2 text-sm" style={{ color: "var(--ink-3)" }}>
                When on, people whose domain can&apos;t start a trial can still sign up and subscribe to a paid tier.
                When off, they&apos;re turned away.
              </p>
            </div>
          </div>
        ) : (
          <dl className="m-0 grid gap-x-8 gap-y-5 sm:grid-cols-2">
            <div>
              <dt className="mb-2 text-[0.7rem] font-semibold uppercase tracking-[0.08em]" style={{ color: "var(--ink-4)" }}>
                Who can start a trial
              </dt>
              <dd className="m-0 text-[0.9rem]" data-testid="saved-signup-domain-mode">
                {MODE_LABELS[savedMode]}
              </dd>
              {savedMode !== "any" && (
                <dd className="mb-0 ml-0 mt-1 text-xs" style={{ color: "var(--ink-3)" }} data-testid="saved-signup-domains">
                  {domainsLabel(savedMode === "blocklist" ? savedBlocked.length : savedAllowed.length)}{" "}
                  {savedMode === "blocklist" ? "blocked" : "allowed"}
                </dd>
              )}
            </div>
            <div>
              <dt className="mb-2 text-[0.7rem] font-semibold uppercase tracking-[0.08em]" style={{ color: "var(--ink-4)" }}>
                Paid sign-up for other domains
              </dt>
              <dd className="m-0 text-[0.9rem]" data-testid="saved-refused-may-subscribe">
                {savedMaySubscribe ? "Allowed" : "Turned away"}
              </dd>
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
            Sign-up domains saved.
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
              disabled={allowlistEmpty || isSaving || unchanged}
              onClick={() => void submit()}
            >
              {isSaving ? "Saving…" : "Save"}
            </button>
          </>
        ) : (
          <button
            className="af-btn"
            aria-label="Edit sign-up domains"
            onClick={() => {
              setDraft({
                mode: savedMode,
                blocked: savedBlocked.join("\n"),
                allowed: savedAllowed.join("\n"),
                maySubscribe: savedMaySubscribe,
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
