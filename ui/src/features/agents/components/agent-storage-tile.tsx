"use client";

import { Lock } from "lucide-react";
import { toast } from "sonner";

import { AgentStorageSizeSelect } from "@/features/agent-storage-sizes/components/agent-storage-size-select";
import { useOrganizationAgentStorageSizes } from "@/features/agent-storage-sizes/hooks/use-organization-agent-storage-sizes";
import { describeStorageSize, formatStorage } from "@/features/agent-storage-sizes/utils";
import { toastError } from "@/shared/toast";

import { useSetAgentStorageSize } from "../hooks/use-set-agent-storage-size";
import type { Agent } from "../schemas";
import { canAgent } from "../utils";

/**
 * The Agent's storage in the Profile's "Runtime & deployment" block.
 *
 * Owners and Admins of an Organization the platform lets choose change it here. The change is
 * saved at once and applies at the Agent's next start; sizes smaller than what it already has
 * can't be picked, since storage only grows. When the Agent has less than its size, because the
 * storage could not grow it, the tile says how much it really has.
 */
export function AgentStorageTile({ agent }: { agent: Agent }) {
  const { storageSizes } = useOrganizationAgentStorageSizes();
  const setStorage = useSetAgentStorageSize();
  const choices =
    !agent.agentStorageSizeSetByPlatform && canAgent(agent, "agent.size.manage") && storageSizes?.canChoose
      ? storageSizes.sizes
      : null;
  const size = agent.agentStorageSize;
  const has = agent.provisionedStorageBytes;
  const defaultId = choices?.find((choice) => choice.isDefault)?.id ?? "";
  const unavailable = size && choices && !choices.some((choice) => choice.id === size.id) ? size : null;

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
            minimumBytes={has}
            disabled={setStorage.isPending}
            onChange={(choice) =>
              setStorage.mutate(
                { agentId: agent.id, agentStorageSizeId: choice.isDefault ? null : choice.id },
                {
                  onSuccess: (updated) => toast.success(`${updated.name} gets ${choice.name} when it next starts`),
                  onError: (error) => toastError(error),
                },
              )
            }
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
      {size && has !== null && has !== size.storageBytes && (
        <div className="mt-1.5 text-[0.72rem]" data-testid="agent-storage-has-note" style={{ color: "var(--ink-4)" }}>
          {has < size.storageBytes
            ? `Has ${formatStorage(has)} now. It gets ${formatStorage(size.storageBytes)} at its next start if its storage can grow.`
            : `Has ${formatStorage(has)}, more than its size, and keeps it.`}
        </div>
      )}
    </div>
  );
}
