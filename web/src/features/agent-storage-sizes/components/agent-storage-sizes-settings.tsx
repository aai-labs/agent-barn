import { useState } from "react";
import { MoreHorizontal, Plus } from "lucide-react";

import { AppErrorState } from "@/components/app-error-state";
import { ConfirmationDialog } from "@/components/confirmation-dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { toastError } from "@/shared/toast";

import { agentCountLabel } from "@/features/agent-sizes/utils";

import {
  useAgentStorageEnforcement,
  useAgentStorageSizeActions,
  useAgentStorageSizes,
} from "../hooks/use-agent-storage-sizes";
import type { AgentStorageSize } from "../schemas";
import { formatStorage } from "../utils";
import { AgentStorageSizeDialog } from "./agent-storage-size-dialog";
import { StorageNotEnforcedNotice } from "./storage-not-enforced-notice";

/**
 * Platform → Settings → Agent storage: the catalog of how much Agents can store.
 *
 * Every Agent gets the default size unless it was given another. The default can be neither
 * disabled nor deleted; making another size the default is how it changes. Switching the default
 * and disabling a size Agents are on both ask first, saying which Agents move and which stay.
 */
export function AgentStorageSizesSettings() {
  const { sizes, isLoadingSizes, sizesError, reloadSizes } = useAgentStorageSizes();
  const { update, remove } = useAgentStorageSizeActions();
  const { sizesEnforced } = useAgentStorageEnforcement();
  // Each opening gets a fresh form, keyed on this count.
  const [editing, setEditing] = useState<{ size: AgentStorageSize | null; opening: number } | null>(null);
  const [deleting, setDeleting] = useState<AgentStorageSize | null>(null);
  const [confirming, setConfirming] = useState<{ size: AgentStorageSize; change: "default" | "disable" } | null>(null);

  if (isLoadingSizes) return <p className="m-0">Loading storage sizes…</p>;
  if (sizesError) {
    return <AppErrorState error={sizesError} title="Could not load storage sizes" onRetry={() => void reloadSizes()} />;
  }

  const open = (size: AgentStorageSize | null) =>
    setEditing((current) => ({ size, opening: (current?.opening ?? 0) + 1 }));
  const currentDefault = sizes.find((size) => size.isDefault);
  const toggleEnabled = (size: AgentStorageSize) => {
    if (size.enabled && size.agentCount > 0) {
      setConfirming({ size, change: "disable" });
      return;
    }
    update.mutate({ id: size.id, data: { enabled: !size.enabled } }, { onError: (error) => toastError(error) });
  };
  const confirm = () => {
    if (!confirming) return;
    const data = confirming.change === "default" ? { isDefault: true as const } : { enabled: false };
    update.mutate(
      { id: confirming.size.id, data },
      { onSuccess: () => setConfirming(null), onError: (error) => toastError(error) },
    );
  };

  return (
    <>
      {sizesEnforced === false && <StorageNotEnforcedNotice className="mb-4" />}
      <div className="mb-3 flex flex-wrap items-end justify-between gap-2">
        <p className="m-0 min-w-0 flex-1 basis-[24rem] text-[0.84rem]" style={{ color: "var(--ink-3)" }}>
          Agents get a size the next time they start. An agent that already has more keeps it.
        </p>
        <button type="button" className="af-btn af-btn-sm" onClick={() => open(null)}>
          <Plus size={14} /> Add size
        </button>
      </div>

      <div className="af-card overflow-x-auto p-0">
        <table className="w-full min-w-[32rem] border-collapse text-[0.84rem]" aria-label="Agent storage sizes">
          <thead>
            <tr style={{ color: "var(--ink-4)" }} className="text-left text-[0.75rem]">
              <th className="px-4 py-2.5 font-medium">Name</th>
              <th className="px-4 py-2.5 font-medium">Storage</th>
              <th className="px-4 py-2.5 font-medium">Agents</th>
              <th className="px-4 py-2.5 font-medium">Enabled</th>
              <th className="px-4 py-2.5" aria-label="Actions" />
            </tr>
          </thead>
          <tbody>
            {sizes.map((size) => (
              <tr
                key={size.id}
                data-testid={`agent-storage-size-row-${size.name}`}
                style={{ borderTop: "1px solid var(--line)" }}
              >
                <td className="px-4 py-3 font-medium" style={{ color: "var(--ink)" }}>
                  {size.name}
                  {size.isDefault && (
                    <span
                      className="ml-2 rounded-full px-2 py-0.5 text-[0.7rem] font-medium"
                      style={{ background: "var(--bg-soft)", color: "var(--ink-3)" }}
                    >
                      Default
                    </span>
                  )}
                </td>
                <td className="px-4 py-3" style={{ color: "var(--ink)" }}>
                  {formatStorage(size.storageBytes)}
                </td>
                <td className="px-4 py-3" style={{ color: "var(--ink-3)" }}>
                  {agentCountLabel(agentsOn(size))}
                </td>
                <td className="px-4 py-3">
                  <button
                    type="button"
                    role="switch"
                    aria-checked={size.enabled}
                    aria-label={`${size.name} enabled`}
                    title={size.isDefault ? "The default size is always enabled" : undefined}
                    disabled={size.isDefault || update.isPending}
                    onClick={() => toggleEnabled(size)}
                    className="relative h-5 w-9 shrink-0 rounded-full transition-colors disabled:cursor-not-allowed disabled:opacity-50"
                    style={{ backgroundColor: size.enabled ? "var(--ink)" : "var(--line)" }}
                  >
                    <span
                      className={`absolute top-0.5 left-0.5 h-4 w-4 rounded-full bg-white transition-transform ${size.enabled ? "translate-x-4" : ""}`}
                    />
                  </button>
                </td>
                <td className="px-4 py-3 text-right">
                  <DropdownMenu modal={false}>
                    <DropdownMenuTrigger asChild>
                      <button
                        type="button"
                        className="af-btn af-btn-ghost af-btn-icon"
                        aria-label={`${size.name} actions`}
                      >
                        <MoreHorizontal size={16} />
                      </button>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end">
                      <DropdownMenuItem onSelect={() => open(size)}>Edit</DropdownMenuItem>
                      {!size.isDefault && (
                        <DropdownMenuItem
                          disabled={!size.enabled}
                          onSelect={() => setConfirming({ size, change: "default" })}
                        >
                          Make default
                        </DropdownMenuItem>
                      )}
                      {!size.isDefault && (
                        <DropdownMenuItem
                          variant="destructive"
                          disabled={size.agentCount > 0}
                          onSelect={() => setDeleting(size)}
                        >
                          Delete
                        </DropdownMenuItem>
                      )}
                      {!size.isDefault && size.agentCount > 0 && (
                        <p
                          className="m-0 max-w-56 px-1.5 pt-0.5 pb-1 text-[0.72rem]"
                          style={{ color: "var(--ink-4)" }}
                          data-testid="agent-storage-size-action-note"
                        >
                          Agents are on {size.name}. Disable it instead.
                        </p>
                      )}
                    </DropdownMenuContent>
                  </DropdownMenu>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {editing && (
        <AgentStorageSizeDialog
          key={editing.opening}
          size={editing.size}
          open
          onOpenChange={(isOpen) => !isOpen && setEditing(null)}
        />
      )}

      <ConfirmationDialog
        open={confirming !== null}
        onOpenChange={(isOpen) => !isOpen && setConfirming(null)}
        title={
          confirming?.change === "default"
            ? `Make ${confirming.size.name} the default?`
            : `Disable ${confirming?.size.name ?? "this size"}?`
        }
        description={confirming ? confirmationText(confirming.size, confirming.change, currentDefault) : ""}
        confirmLabel={confirming?.change === "default" ? "Make default" : "Disable size"}
        pendingLabel="Saving…"
        isPending={update.isPending}
        onConfirm={confirm}
      />

      <ConfirmationDialog
        open={deleting !== null}
        onOpenChange={(isOpen) => !isOpen && setDeleting(null)}
        variant="destructive"
        title={`Delete ${deleting?.name ?? "this storage size"}?`}
        description="It is removed from the catalog. To keep it out of use but restore it later, disable it instead."
        confirmLabel="Delete size"
        pendingLabel="Deleting…"
        isPending={remove.isPending}
        onConfirm={() => {
          if (!deleting) return;
          remove.mutate(deleting.id, {
            onSuccess: () => setDeleting(null),
            onError: (error) => toastError(error),
          });
        }}
      />
    </>
  );
}

/** Agents on a size: those given it, and for the default, those that follow it too. */
function agentsOn(size: AgentStorageSize): number {
  return size.agentCount + (size.isDefault ? size.followingAgentCount : 0);
}

function confirmationText(
  size: AgentStorageSize,
  change: "default" | "disable",
  currentDefault?: AgentStorageSize,
): string {
  if (change === "disable") {
    return `${agentCountLabel(size.agentCount)} on ${size.name} keep it until someone changes their storage. Disabling only stops it being chosen again.`;
  }
  const following = currentDefault?.followingAgentCount ?? 0;
  const moves =
    following > 0
      ? `${agentCountLabel(following)} that follow ${currentDefault?.name ?? "the default"}, in every organization, get ${size.name} the next time each starts, if they don't already have more. `
      : `New agents get ${size.name}. `;
  return `${moves}Agents given a size keep it, and organizations that can choose are allowed ${currentDefault?.name ?? "the old default"}, so none loses a size it could choose.`;
}
