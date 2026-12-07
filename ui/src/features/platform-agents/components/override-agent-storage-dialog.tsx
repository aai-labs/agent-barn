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
import { useAgentStorageSizes } from "@/features/agent-storage-sizes/hooks/use-agent-storage-sizes";
import { describeStorageSize } from "@/features/agent-storage-sizes/utils";

import { useSetPlatformAgentStorageSize } from "../hooks/use-set-platform-agent-storage-size";
import type { PlatformAgent } from "../schemas";

/**
 * Give one Agent a storage size from the catalog, or clear an override it has.
 *
 * Any enabled size can be set, whether or not the Agent's Organization may choose it, except
 * one smaller than the Agent already has: storage only grows. Setting one locks it for the
 * Organization; clearing puts the Agent back on the default. Neither restarts the Agent.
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
  const has = agent.provisionedStorageBytes;
  const [selected, setSelected] = useState<string>(current?.id ?? "");
  const failure = setStorage.error instanceof Error ? setStorage.error.message : null;
  const unchanged = agent.agentStorageSizeSetByPlatform && agent.agentStorageSizeId === selected;

  const apply = (agentStorageSizeId: string | null) =>
    setStorage.mutate(
      { agentId: agent.id, agentStorageSizeId },
      {
        onSuccess: (updated) => {
          toast.success(
            agentStorageSizeId === null
              ? `${updated.name} is back on the default storage`
              : `${updated.name} gets ${updated.agentStorageSize?.name ?? "it"} when it next starts`,
          );
          onOpenChange(false);
        },
      },
    );

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[28rem]" data-testid="override-agent-storage-dialog">
        <DialogHeader>
          <DialogTitle>Storage for {agent.name}</DialogTitle>
          <DialogDescription>
            {agent.organizationName}{" "}can&apos;t change storage set here until you clear it. The Agent keeps running; its
            storage grows the next time it starts, and never shrinks.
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
              disabled={isLoadingSizes || !!sizesError || setStorage.isPending}
            >
              <SelectTrigger id="override-storage" aria-label="Storage" className="w-full">
                <SelectValue placeholder={isLoadingSizes ? "Loading sizes…" : "Choose a size"} />
              </SelectTrigger>
              <SelectContent>
                <SelectGroup>
                  {enabled.map((size) => {
                    const tooSmall = has !== null && size.storageBytes < has && size.id !== current?.id;
                    return (
                      <SelectItem key={size.id} value={size.id} disabled={tooSmall}>
                        {describeStorageSize(size)}
                        {size.isDefault ? " (default)" : ""}
                        {tooSmall ? " (smaller than it has)" : ""}
                      </SelectItem>
                    );
                  })}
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
              <button type="button" className="af-btn" disabled={setStorage.isPending} onClick={() => apply(null)}>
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
                disabled={setStorage.isPending || unchanged || !selected || !!sizesError}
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
