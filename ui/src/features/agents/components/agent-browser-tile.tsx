"use client";

import { RotateCcw } from "lucide-react";
import { toast } from "sonner";

import { toastError } from "@/shared/toast";

import { useRestartAgent } from "../hooks/use-restart-agent";
import { useSetAgentBrowser } from "../hooks/use-set-agent-browser";
import type { Agent } from "../schemas";
import { canAgent, volumeHeld } from "../utils";

/**
 * The Agent's Browser setting in the Profile's "Runtime & deployment" block.
 *
 * Owners and Admins turn it on or off here; it is saved at once and never restarts the Agent.
 * At its next start an OpenClaw Agent with at least 2 GiB of memory and 2 GiB of storage
 * installs agent-browser and Chrome onto its volume and is told how to use them. The API
 * refuses less of either, and says which size or storage size to choose.
 */
export function AgentBrowserTile({ agent }: { agent: Agent }) {
  const setBrowser = useSetAgentBrowser();
  const restartAgent = useRestartAgent();
  const canRestart = canAgent(agent, "agent.lifecycle.manage");
  const supported = agent.agentType !== "hermes";
  const canManage = supported && canAgent(agent, "agent.browser.manage");
  const enabled = agent.browserEnabled;

  const toggle = () =>
    setBrowser.mutate(
      { agentId: agent.id, enabled: !enabled },
      {
        onSuccess: (updated) =>
          toast.success(
            updated.pendingBrowser || updated.status !== "RUNNING"
              ? `${updated.name} ${updated.browserEnabled ? "gets a browser" : "loses its browser"} when it ${updated.status === "RUNNING" ? "restarts" : "starts"}`
              : `Browser ${updated.browserEnabled ? "on" : "off"} for ${updated.name}`,
          ),
        onError: (error) => toastError(error),
      },
    );

  return (
    <div
      className="rounded-xl px-3.5 py-3"
      data-testid="agent-browser-tile"
      style={{ border: "1px solid var(--line)", background: "var(--bg-soft)" }}
    >
      <div className="flex items-center justify-between gap-3">
        <div
          className="text-[0.72rem] font-semibold uppercase tracking-[0.08em]"
          style={{ color: "var(--ink-4)" }}
        >
          Browser
        </div>
        {canManage && (
          <button
            type="button"
            role="switch"
            aria-checked={enabled}
            aria-label="Browser"
            data-testid="agent-browser-switch"
            disabled={setBrowser.isPending}
            onClick={toggle}
            className="relative h-5 w-9 shrink-0 rounded-full transition-colors disabled:cursor-not-allowed disabled:opacity-50"
            style={{ backgroundColor: enabled ? "var(--ink)" : "var(--line)" }}
          >
            <span
              className={`absolute top-0.5 left-0.5 h-4 w-4 rounded-full bg-white shadow-sm transition-transform ${enabled ? "translate-x-4" : ""}`}
            />
          </button>
        )}
      </div>
      <div className="mt-1 text-[0.9rem]" style={{ color: "var(--ink-2)" }}>
        {supported ? (enabled ? "On" : "Off") : "OpenClaw agents only"}
      </div>
      {supported && (
        <p
          className="mb-0 mt-1 text-[0.72rem]"
          style={{ color: "var(--ink-4)" }}
        >
          A headless Chrome the agent drives with agent-browser, installed onto
          its storage at start. Needs at least 2 GiB of memory and 2 GiB of
          storage.
        </p>
      )}
      {agent.browserSizeTooSmall && (
        <p
          className="mb-0 mt-1 text-[0.72rem]"
          data-testid="agent-browser-size-too-small"
          style={{ color: "var(--warn)" }}
        >
          This agent&apos;s size has less than 2 GiB of memory, so it starts
          without a browser.
        </p>
      )}
      {agent.browserStorageTooSmall && (
        <p
          className="mb-0 mt-1 text-[0.72rem]"
          data-testid="agent-browser-storage-too-small"
          style={{ color: "var(--warn)" }}
        >
          This agent&apos;s storage is under 2 GiB, so it starts without a
          browser.
        </p>
      )}
      {agent.pendingBrowser && (
        <div className="mt-1.5 flex flex-wrap items-center gap-2">
          <span
            className="text-[0.72rem]"
            data-testid="agent-pending-browser-note"
            style={{ color: "var(--ink-4)" }}
          >
            Pending: applies on restart
          </span>
          {canRestart && (
            <button
              type="button"
              className="af-btn af-btn-sm"
              data-testid="agent-pending-browser-restart"
              disabled={restartAgent.isPending || volumeHeld(agent)}
              onClick={() =>
                void restartAgent.restart(agent.id).catch(toastError)
              }
            >
              <RotateCcw size={13} />{" "}
              {restartAgent.isPending ? "Restarting…" : "Restart to apply"}
            </button>
          )}
        </div>
      )}
    </div>
  );
}
