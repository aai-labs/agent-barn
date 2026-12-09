"use client";

import { useState } from "react";
import { Loader2 } from "lucide-react";
import { toast } from "sonner";

import { AppErrorState } from "@/components/app-error-state";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { ConfirmStorageMoveDialog } from "@/features/agent-storage-sizes/components/confirm-storage-move-dialog";
import { useAgentStorageSizes } from "@/features/agent-storage-sizes/hooks/use-agent-storage-sizes";
import {
  describeStorageSize,
  storageMoveRequired,
  type StorageMoveRequired,
} from "@/features/agent-storage-sizes/utils";
import { getErrorDisplay } from "@/shared/api/error/get-error-display";

import { useSetPlatformAgentStorageSize } from "../hooks/use-set-platform-agent-storage-size";
import type { PlatformAgent } from "../schemas";

/**
 * Give one Agent a storage size from the catalog, or clear an override it has.
 *
 * Any enabled size can be set, whether or not the Agent's Organization may choose it. Setting
 * one locks it for the Organization; clearing puts the Agent back on the default. A size the
 * Agent has room for changes at once and applies at its next start. One smaller than it has
 * moves its files to new storage, stopping it while they move, so the API refuses it until that
 * is confirmed: the dialog then gives way to ConfirmStorageMoveDialog.
 */
export function OverrideAgentStorageDialog({
  agent,
  open,
  onOpenChange,
}: {
  agent: PlatformAgent;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const { sizes, isLoadingSizes, sizesError, reloadSizes } = useAgentStorageSizes();
  const setStorage = useSetPlatformAgentStorageSize();
  const enabled = sizes.filter((size) => size.enabled);
  const current = agent.agentStorageSize;
  const [selected, setSelected] = useState<string>(current?.id ?? "");
  const [confirming, setConfirming] = useState<{ agentStorageSizeId: string | null; required: StorageMoveRequired } | null>(
    null,
  );
  const failure = setStorage.error instanceof Error && !confirming ? setStorage.error.message : null;
  const unchanged = agent.agentStorageSizeSetByPlatform && agent.agentStorageSizeId === selected;
  const moving = Boolean(agent.storageMove?.inProgress || agent.storageMove?.interrupted);

  const apply = (agentStorageSizeId: string | null, moveData = false) =>
    setStorage.mutate(
      { agentId: agent.id, agentStorageSizeId, moveData },
      {
        onSuccess: (updated) => {
          toast.success(
            moveData
              ? `${updated.name}'s files are moving to ${updated.storageMove?.targetStorageSize?.name ?? "its new size"}`
              : agentStorageSizeId === null
                ? `${updated.name} is back on the default storage`
                : `${updated.name} gets ${updated.agentStorageSize?.name ?? "it"} when it next starts`,
          );
          onOpenChange(false);
        },
        onError: (error) => {
          const required = storageMoveRequired(error);
          if (required) {
            setStorage.reset();
            setConfirming({ agentStorageSizeId, required });
          }
        },
      },
    );

  if (confirming) {
    const target =
      confirming.agentStorageSizeId === null
        ? sizes.find((size) => size.isDefault)
        : sizes.find((size) => size.id === confirming.agentStorageSizeId);
    if (target) {
      return (
        <ConfirmStorageMoveDialog
          agentName={agent.name}
          running={agent.status === "RUNNING"}
          size={target}
          required={confirming.required}
          isPending={setStorage.isPending}
          error={setStorage.isError ? getErrorDisplay(setStorage.error).description : null}
          onConfirm={() => apply(confirming.agentStorageSizeId, true)}
          onCancel={() => onOpenChange(false)}
        />
      );
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[28rem]" data-testid="override-agent-storage-dialog">
        <DialogHeader>
          <DialogTitle>Storage for {agent.name}</DialogTitle>
          <DialogDescription>
            {agent.organizationName}{" "}can&apos;t change storage set here until you clear it. More storage applies the
            next time the Agent starts. Less moves its files, which stops it while they move; you confirm that first.
          </DialogDescription>
        </DialogHeader>

        {sizesError && (
          <AppErrorState
            error={sizesError}
            title="Could not load storage sizes"
            onRetry={() => void reloadSizes()}
          />
        )}
        <form
          className="flex flex-col gap-4"
          onSubmit={(event) => {
            event.preventDefault();
            apply(selected);
          }}
        >
          <div className="flex flex-col gap-1.5">
            <label className="text-[0.8rem] font-medium" style={{ color: "var(--ink-2)" }} htmlFor="override-storage">
              Storage
            </label>
            <Select
              value={selected}
              onValueChange={setSelected}
              disabled={isLoadingSizes || !!sizesError || setStorage.isPending || moving}
            >
              <SelectTrigger id="override-storage" aria-label="Storage" className="w-full">
                <SelectValue placeholder={isLoadingSizes ? "Loading sizes…" : "Choose a size"} />
              </SelectTrigger>
              <SelectContent>
                <SelectGroup>
                  {enabled.map((size) => (
                    <SelectItem key={size.id} value={size.id}>
                      {describeStorageSize(size)}
                      {size.isDefault ? " (default)" : ""}
                    </SelectItem>
                  ))}
                  {current && !enabled.some((size) => size.id === current.id) && (
                    <SelectItem value={current.id} disabled>
                      {describeStorageSize(current)} (disabled)
                    </SelectItem>
                  )}
                </SelectGroup>
              </SelectContent>
            </Select>
          </div>

          {failure && (
            <p className="m-0 text-[0.8rem]" style={{ color: "var(--err)" }} role="alert">
              {failure}
            </p>
          )}

          <DialogFooter className="gap-2 sm:justify-between">
            {agent.agentStorageSizeSetByPlatform ? (
              <button
                type="button"
                className="af-btn"
                disabled={setStorage.isPending || moving}
                onClick={() => apply(null)}
              >
                Clear override
              </button>
            ) : (
              <span />
            )}
            <div className="flex gap-2">
              <button type="button" className="af-btn" onClick={() => onOpenChange(false)}>
                Cancel
              </button>
              <button
                type="submit"
                className="af-btn af-btn-primary"
                disabled={setStorage.isPending || unchanged || !selected || !!sizesError || moving}
              >
                {setStorage.isPending && <Loader2 size={14} className="animate-spin" />} Set storage
              </button>
            </div>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
