import { useState } from "react";

import { ConfirmationDialog } from "@/components/confirmation-dialog";

import { hasCommandApprovals, useCommandApprovals } from "../hooks/use-command-approvals";
import type { Agent } from "../schemas";
import { canAgent } from "../utils";

/**
 * The Allowed commands section of the Agent's settings: commands someone
 * answered "Always" for, with a way to take each one back. The page gives the heading.
 */
export function AgentCommandApprovals({ agent }: { agent: Agent }) {
  const { patterns, isLoadingPatterns, patternsError, refetchPatterns, revoke } = useCommandApprovals(agent);
  const [pending, setPending] = useState<string | null>(null);
  if (!hasCommandApprovals(agent)) return null;
  const canRevoke = canAgent(agent, "agent.update") && canAgent(agent, "agent.lifecycle.manage");

  async function confirmRevoke() {
    if (pending === null) return;
    try {
      await revoke.mutateAsync(pending);
      setPending(null);
    } catch {
      // The dialog stays open and shows the error.
    }
  }

  return (
    <>
      <section aria-label="Allowed commands">
        {agent.status !== "RUNNING" ? (
          <p className="m-0 text-[0.84rem]" style={{ color: "var(--ink-3)" }}>
            Start the Agent to see the commands it always runs.
          </p>
        ) : isLoadingPatterns ? (
          <p className="m-0 text-[0.84rem]" style={{ color: "var(--ink-3)" }}>
            Loading…
          </p>
        ) : patternsError ? (
          <div className="flex items-center gap-3 text-[0.84rem]" style={{ color: "var(--err)" }}>
            Couldn&rsquo;t load the allowed commands.
            <button type="button" className="af-btn af-btn-sm" onClick={() => void refetchPatterns()}>
              Try again
            </button>
          </div>
        ) : patterns.length === 0 ? (
          <p className="m-0 text-[0.84rem]" style={{ color: "var(--ink-3)" }}>
            No commands are always allowed.
          </p>
        ) : (
          <ul className="m-0 flex list-none flex-col gap-2 p-0">
            {patterns.map((pattern) => (
              <li
                key={pattern}
                className="flex items-center justify-between gap-3 rounded-xl px-3.5 py-2.5"
                style={{ border: "1px solid var(--line)", background: "var(--bg-soft)" }}
              >
                <code className="min-w-0 break-all text-[0.84rem]" style={{ color: "var(--ink-2)" }}>
                  {pattern}
                </code>
                {canRevoke && (
                  <button
                    type="button"
                    className="af-btn af-btn-sm flex-shrink-0"
                    aria-label={`Revoke ${pattern}`}
                    onClick={() => setPending(pattern)}
                  >
                    Revoke
                  </button>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>
      <ConfirmationDialog
        open={pending !== null}
        onOpenChange={(open) => {
          if (!open) {
            setPending(null);
            revoke.reset();
          }
        }}
        title="Stop always allowing this command?"
        description={
          <>
            The Agent will ask for approval the next time it runs <code>{pending}</code>. It restarts to apply this,
            which interrupts any work in progress.
            {revoke.error && (
              <span className="mt-2 block" style={{ color: "var(--err)" }}>
                {revoke.error instanceof Error ? revoke.error.message : "Couldn't revoke the command."}
              </span>
            )}
          </>
        }
        confirmLabel="Revoke and restart"
        pendingLabel="Restarting…"
        isPending={revoke.isPending}
        onConfirm={confirmRevoke}
        variant="destructive"
      />
    </>
  );
}
