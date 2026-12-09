"use client";

import { HardDrive, Loader2 } from "lucide-react";

import { toastError } from "@/shared/toast";

import { useFinishStorageMove } from "../hooks/use-set-agent-storage-size";
import type { Agent } from "../schemas";
import { canAgent } from "../utils";

/**
 * A move of the Agent's files to smaller storage, told on every section of its page, since it
 * keeps the Agent stopped: running, interrupted (with the action that finishes it, for whoever
 * may change its storage), or done with the Agent not started again. How a move that did not
 * happen ended is told on the storage tile instead.
 */
export function AgentStorageMoveNotice({ agent }: { agent: Agent }) {
  const finish = useFinishStorageMove();
  const move = agent.storageMove;
  if (!move) return null;
  const target = move.targetStorageSize?.name ?? "its new size";

  let message: React.ReactNode = null;
  let action: React.ReactNode = null;
  if (move.inProgress) {
    message = `${agent.name}'s files are moving to ${target}. It stays stopped until they have moved, which can take a few minutes.`;
  } else if (move.interrupted) {
    const canFinish = canAgent(agent, "agent.size.manage");
    message = `Moving ${agent.name}'s files to ${target} was interrupted. It can't be started or changed until the move finishes.${canFinish ? "" : " Ask an owner or admin to finish it."}`;
    if (canFinish) {
      action = (
        <button
          className="af-btn af-btn-primary af-btn-sm flex-shrink-0"
          data-testid="agent-storage-move-finish"
          disabled={finish.isPending}
          onClick={() => void finish.mutateAsync(agent.id).catch(toastError)}
        >
          {finish.isPending && <Loader2 size={14} className="animate-spin" />} Finish moving
        </button>
      );
    }
  } else if (move.outcome === "SUCCEEDED" && move.failureReason && agent.status !== "RUNNING") {
    message = (
      <>
        {agent.name}&apos;s files moved to its new storage, but it didn&apos;t start again. Start it to keep using it.
        A backup from before the move is kept in its restore points.
      </>
    );
  }
  if (!message) return null;

  return (
    <div
      data-testid="agent-storage-move-notice"
      data-state={move.inProgress ? "moving" : move.interrupted ? "interrupted" : "not-started"}
      className="mb-6 flex items-center justify-between gap-3 rounded-2xl px-4 py-3.5"
      style={{ background: "var(--bg-soft)", border: "1px solid var(--line)" }}
    >
      <div className="flex items-center gap-3">
        <span
          className="grid h-8 w-8 flex-shrink-0 place-items-center rounded-lg"
          style={{ background: "var(--accent-soft)", color: "var(--accent-ink)" }}
        >
          {move.inProgress ? <Loader2 size={16} className="animate-spin" aria-hidden /> : <HardDrive size={16} />}
        </span>
        <p className="m-0 text-[0.844rem] leading-relaxed" style={{ color: "var(--ink-2)" }}>
          {message}
        </p>
      </div>
      {action}
    </div>
  );
}
