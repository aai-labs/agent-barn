"use client";

import { HardDrive } from "lucide-react";

import { ConfirmationDialog } from "@/components/confirmation-dialog";

import type { AgentStorageSizeOption } from "../schemas";
import { formatFileSize, formatStorage, type StorageMoveRequired } from "../utils";

/**
 * How full a smaller size may be once the files are on it; the API's own margin, so the warning
 * here says what the move will find.
 */
const FIT_RATIO = 0.9;

/**
 * Confirm giving an Agent less storage than it has, which moves its files and stops it while they
 * move. Shown when the API refused the size with STORAGE_MOVE_REQUIRED; confirming sends it again
 * with the files moving. Says what the files took at their last measurement, and warns when that
 * leaves too little room, in which case the move ends with nothing changed.
 */
export function ConfirmStorageMoveDialog({
  agentName,
  running,
  size,
  required,
  isPending,
  error,
  onConfirm,
  onCancel,
}: {
  agentName: string;
  running: boolean;
  size: AgentStorageSizeOption;
  required: StorageMoveRequired;
  isPending: boolean;
  error: string | null;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const content = required.contentBytes;
  const tight = content !== null && content > size.storageBytes * FIT_RATIO;

  return (
    <ConfirmationDialog
      open
      onOpenChange={(open) => !open && onCancel()}
      icon={<HardDrive size={18} />}
      title={`Move ${agentName} to ${size.name}?`}
      description={
        <>
          {size.name} ({formatStorage(size.storageBytes)}) is less than the {formatStorage(required.provisionedStorageBytes)}{" "}
          {agentName} has, so its files move to new, smaller storage. {agentName} is stopped while they move
          {running ? " and starts again once they have" : ""}. A backup is taken first, and if the files don&apos;t
          fit, nothing changes.
        </>
      }
      confirmLabel="Move files"
      pendingLabel="Starting…"
      isPending={isPending}
      onConfirm={onConfirm}
    >
      <div className="flex flex-col gap-2 text-[13px]" style={{ color: "var(--ink-2)" }}>
        <p className="m-0" data-testid="storage-move-content">
          {content === null
            ? "How much space its files take is measured before anything changes."
            : `Its files took ${formatFileSize(content)} when last measured.`}
        </p>
        {tight && (
          <p className="m-0" data-testid="storage-move-tight" style={{ color: "var(--warn)" }}>
            That leaves {size.name} too little room to keep working, so the move is likely to stop with nothing
            changed. Free some space first, or pick a larger size.
          </p>
        )}
        {error && (
          <p className="m-0" role="alert" style={{ color: "var(--err)" }}>
            {error}
          </p>
        )}
      </div>
    </ConfirmationDialog>
  );
}
