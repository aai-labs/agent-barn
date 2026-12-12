"use client";

import { useState } from "react";
import { Loader2, Lock } from "lucide-react";
import { toast } from "sonner";

import { AgentStorageSizeSelect } from "@/features/agent-storage-sizes/components/agent-storage-size-select";
import { ConfirmStorageMoveDialog } from "@/features/agent-storage-sizes/components/confirm-storage-move-dialog";
import { useOrganizationAgentStorageSizes } from "@/features/agent-storage-sizes/hooks/use-organization-agent-storage-sizes";
import type { AgentStorageSizeOption } from "@/features/agent-storage-sizes/schemas";
import {
  describeStorageSize,
  formatFileSize,
  formatStorage,
  storageMoveRequired,
  storageUsage,
  type StorageMoveRequired,
} from "@/features/agent-storage-sizes/utils";
import { getErrorDisplay } from "@/shared/api/error/get-error-display";
import { toastError } from "@/shared/toast";

import { useSetAgentStorageSize } from "../hooks/use-set-agent-storage-size";
import type { Agent } from "../schemas";
import { canAgent } from "../utils";

/**
 * The Agent's storage in the Profile's "Runtime & deployment" block.
 *
 * Owners and Admins of an Organization the platform lets choose change it here. A larger size is
 * saved at once and applies at the Agent's next start. A smaller size than it has moves its files
 * to new storage, which stops it while they move, so that is confirmed first. While files move,
 * or a move was interrupted, the size can't change; AgentStorageMoveNotice offers finishing it.
 * When the Agent has less than its size, because the storage could not grow it, the tile says how
 * much it really has. It also says how much of it was used when last measured.
 */
export function AgentStorageTile({ agent }: { agent: Agent }) {
  const { storageSizes } = useOrganizationAgentStorageSizes();
  const setStorage = useSetAgentStorageSize();
  const [confirming, setConfirming] = useState<{
    choice: AgentStorageSizeOption;
    required: StorageMoveRequired;
  } | null>(null);
  const choices =
    !agent.agentStorageSizeSetByPlatform && canAgent(agent, "agent.size.manage") && storageSizes?.canChoose
      ? storageSizes.sizes
      : null;
  const size = agent.agentStorageSize;
  const has = agent.provisionedStorageBytes;
  const move = agent.storageMove;
  const moving = Boolean(move?.inProgress || move?.interrupted);
  const defaultId = choices?.find((choice) => choice.isDefault)?.id ?? "";
  const unavailable = size && choices && !choices.some((choice) => choice.id === size.id) ? size : null;
  const sizeId = (choice: AgentStorageSizeOption) => (choice.isDefault ? null : choice.id);

  const choose = (choice: AgentStorageSizeOption) =>
    setStorage.mutate(
      { agentId: agent.id, agentStorageSizeId: sizeId(choice) },
      {
        onSuccess: (updated) => toast.success(`${updated.name} gets ${choice.name} when it next starts`),
        onError: (error) => {
          const required = storageMoveRequired(error);
          if (required) {
            // The refusal is how the confirmation starts, so the dialog doesn't show it as an error.
            setStorage.reset();
            setConfirming({ choice, required });
          } else toastError(error);
        },
      },
    );

  const moveTo = (choice: AgentStorageSizeOption) =>
    setStorage.mutate(
      { agentId: agent.id, agentStorageSizeId: sizeId(choice), moveData: true },
      {
        onSuccess: (updated) => {
          setConfirming(null);
          toast.success(`${updated.name}'s files are moving to ${choice.name}`);
        },
      },
    );

  return (
    <div
      className="rounded-xl px-3.5 py-3"
      data-testid="agent-storage-tile"
      style={{ border: "1px solid var(--line)", background: "var(--bg-soft)" }}
    >
      <div className="text-[0.72rem] font-semibold uppercase tracking-[0.08em]" style={{ color: "var(--ink-4)" }}>
        Storage
      </div>
      {choices ? (
        <div className="mt-1.5">
          <AgentStorageSizeSelect
            sizes={choices}
            value={agent.agentStorageSizeId ?? defaultId}
            unavailable={unavailable}
            disabled={setStorage.isPending || moving}
            onChange={choose}
          />
        </div>
      ) : (
        <div className="mt-1 text-[0.9rem]" style={{ color: "var(--ink-2)" }}>
          {size ? describeStorageSize(size) : "—"}
          {size && agent.agentStorageSizeId === null && (
            <span className="ml-1.5 text-[0.8rem]" style={{ color: "var(--ink-4)" }}>
              (default)
            </span>
          )}
        </div>
      )}
      {moving && move?.targetStorageSize && (
        <div
          className="mt-1.5 flex items-center gap-1 text-[0.72rem]"
          data-testid="agent-storage-moving"
          style={{ color: "var(--ink-3)" }}
        >
          {move.inProgress ? (
            <>
              <Loader2 size={11} className="animate-spin" aria-hidden /> Moving to {move.targetStorageSize.name}…
            </>
          ) : (
            <>Moving to {move.targetStorageSize.name} was interrupted.</>
          )}
        </div>
      )}
      <StorageUsageLine agent={agent} />
      {!moving && <StorageMoveOutcome agent={agent} />}
      {storageSizes && !storageSizes.sizesEnforced && (
        <div className="mt-1 text-[0.72rem]" data-testid="agent-storage-not-enforced" style={{ color: "var(--ink-4)" }}>
          Not a hard limit on this platform: it can store more.
        </div>
      )}
      {agent.agentStorageSizeSetByPlatform && (
        <div
          className="mt-1 flex items-center gap-1 text-[0.72rem]"
          data-testid="agent-storage-set-by-platform"
          style={{ color: "var(--ink-4)" }}
        >
          <Lock size={11} /> Set by platform
        </div>
      )}
      {!moving && size && has !== null && has !== size.storageBytes && (
        <div className="mt-1.5 text-[0.72rem]" data-testid="agent-storage-has-note" style={{ color: "var(--ink-4)" }}>
          {has < size.storageBytes
            ? `Has ${formatStorage(has)} now. It gets ${formatStorage(size.storageBytes)} at its next start if its storage can grow.`
            : `Has ${formatStorage(has)}, more than its size, and keeps it.`}
        </div>
      )}
      {confirming && (
        <ConfirmStorageMoveDialog
          agentName={agent.name}
          running={agent.status === "RUNNING"}
          size={confirming.choice}
          required={confirming.required}
          isPending={setStorage.isPending}
          error={setStorage.isError ? getErrorDisplay(setStorage.error).description : null}
          onConfirm={() => moveTo(confirming.choice)}
          onCancel={() => {
            setStorage.reset();
            setConfirming(null);
          }}
        />
      )}
    </div>
  );
}

/** How much of its storage was used when last measured. Nothing where it never was, or where the
 *  storage doesn't enforce sizes, which the tile already says. */
function StorageUsageLine({ agent }: { agent: Agent }) {
  const usage = storageUsage(agent);
  let text: string | null = null;
  if (usage) {
    text = `${formatFileSize(usage.usedBytes)} of ${formatFileSize(usage.totalBytes)} used`;
    if (agent.status !== "RUNNING") text += " when it last ran";
  } else if (agent.volumeNotMeasured === "no_reading") {
    text = "Usage not measured right now";
  }
  if (!text) return null;
  const color =
    usage?.level === "critical" ? "var(--err)" : usage?.level === "warning" ? "var(--warn)" : "var(--ink-3)";
  return (
    <div className="mt-1 text-[0.72rem]" data-testid="agent-storage-usage" style={{ color }}>
      {text}
    </div>
  );
}

/** Why the last move to a smaller size did not happen; nothing when it did. */
function StorageMoveOutcome({ agent }: { agent: Agent }) {
  const move = agent.storageMove;
  let message: string | null = null;
  if (move?.outcome === "TOO_LARGE") {
    message = `The last move to a smaller size didn't happen. ${move.failureReason ?? "Its files need more room."}`;
  } else if (move?.outcome === "NOT_STOPPED") {
    message = "The last move to a smaller size didn't happen: the agent couldn't be stopped to move its files. Try again.";
  } else if (move?.outcome === "BACKUP_FAILED") {
    message = "The last move to a smaller size didn't happen: its files could not be backed up first.";
  } else if (move?.outcome === "MOVE_FAILED") {
    message = "The last move to a smaller size didn't finish, so it kept the storage it had.";
  }
  if (!message) return null;
  return (
    <div
      className="mt-1.5 text-[0.72rem]"
      data-testid="agent-storage-move-outcome"
      data-outcome={move?.outcome}
      style={{ color: "var(--ink-3)" }}
    >
      {message}
    </div>
  );
}
