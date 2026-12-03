"use client";

import { useState } from "react";
import { Link2Off, Pencil, Share2 } from "lucide-react";

import { AppErrorState } from "@/components/app-error-state";
import { Badge } from "@/components/badge";
import { ConfirmationDialog } from "@/components/confirmation-dialog";
import { SettingsHint } from "@/components/settings/settings-hint";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Field, FieldDescription, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { Pagination } from "@/features/agents/components/pagination";
import { getErrorDisplay } from "@/shared/api/error/get-error-display";
import { toastError } from "@/shared/toast";

import {
  SHARED_TRANSCRIPTS_PAGE_SIZE,
  useRenameSharedTranscript,
  useRevokeSharedTranscript,
  useSharedTranscripts,
} from "../hooks/use-shared-transcripts";
import type { SharedTranscriptListItem } from "../schemas";
import { formatShareDate, platformLabel } from "../utils";

const STATUS_BADGE = {
  LIVE: { label: "Live", variant: "ok" },
  REVOKED: { label: "Revoked", variant: "neutral" },
  AGENT_DELETED: { label: "Agent deleted", variant: "neutral" },
} as const;

/**
 * Where the list is shown:
 * - Organization settings → Shared chats. Owners and Admins (who hold
 *   `shared_transcript.manage`, `canManage`) see every share in the Organization and can
 *   rename or revoke any of them; a Member sees and manages only their own.
 * - An Agent's Shared chats tab. Its Agent Owners (`agent.conversation.share`) see every
 *   share of that Agent and can rename or revoke any of them.
 */
export type SharedTranscriptsScope = { kind: "organization"; canManage: boolean } | { kind: "agent"; agentId: string };

/** Links are never listed: only their hash is stored. */
export function SharedTranscriptsPanel({ scope }: { scope: SharedTranscriptsScope }) {
  const onAgent = scope.kind === "agent";
  const showSharer = onAgent || scope.canManage;
  const [page, setPage] = useState(1);
  const { data, isLoading, error, refetch } = useSharedTranscripts(page, onAgent ? scope.agentId : undefined);
  const [renaming, setRenaming] = useState<SharedTranscriptListItem | null>(null);
  const [revoking, setRevoking] = useState<SharedTranscriptListItem | null>(null);
  const revoke = useRevokeSharedTranscript();

  const items = data?.items ?? [];
  const totalPages = data ? Math.max(1, Math.ceil(data.total / SHARED_TRANSCRIPTS_PAGE_SIZE)) : 1;

  async function confirmRevoke() {
    if (!revoking) return;
    try {
      await revoke.mutateAsync(revoking.id);
      setRevoking(null);
    } catch (failure) {
      toastError(failure);
    }
  }

  return (
    <>
      <SettingsHint>
        <Share2 size={15} style={{ flexShrink: 0, marginTop: 2 }} />
        <span>
          {onAgent
            ? "Every chat with this Agent that anyone has shared. Anyone with a link can read it without signing in until it is revoked. Links are shown only once, when they are created."
            : scope.canManage
              ? "Every chat shared from this organization. Anyone with a link can read it without signing in until it is revoked. Links are shown only once, when they are created."
              : "The chats you have shared. Anyone with a link can read it without signing in until you revoke it. Links are shown only once, when they are created."}
        </span>
      </SettingsHint>

      {isLoading && (
        <p className="m-0 py-8 text-center text-sm" style={{ color: "var(--ink-3)" }}>
          Loading shared chats…
        </p>
      )}
      {error && (
        <AppErrorState
          error={error}
          title="We couldn't load shared chats"
          description="The list of shared chats is unavailable right now."
          onRetry={() => void refetch()}
          retryLabel="Retry"
        />
      )}
      {!isLoading && !error && items.length === 0 && (
        <div className="af-card p-8 text-center text-sm" style={{ color: "var(--ink-3)" }}>
          <p className="m-0 font-medium" style={{ color: "var(--ink)" }}>
            No shared chats yet
          </p>
          <p className="mt-1 mb-0">
            {onAgent
              ? "Use Share chat in Chat, or the share buttons in Conversations, to publish a read-only copy."
              : "Use Share chat in an Agent's chat to publish a read-only copy."}
          </p>
        </div>
      )}

      {items.length > 0 && (
        <ul className="m-0 flex list-none flex-col gap-2.5 p-0" aria-label="Shared chats">
          {items.map((item) => {
            const live = item.status === "LIVE";
            const badge = STATUS_BADGE[item.status];
            return (
              <li key={item.id} className="af-card flex flex-wrap items-center gap-3 p-4">
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="truncate font-medium text-[var(--ink)]">{item.title}</span>
                    <Badge variant={badge.variant}>{badge.label}</Badge>
                  </div>
                  <div className="mt-1 text-xs text-[var(--ink-3)]">
                    {[
                      onAgent ? null : item.agentName,
                      platformLabel(item.platformKey),
                      `${item.messageCount} messages`,
                      `${item.viewCount} ${item.viewCount === 1 ? "view" : "views"}`,
                      `Shared ${formatShareDate(item.createdAt)}`,
                      showSharer ? (item.sharedByMe ? "by you" : `by ${item.sharedByDisplay}`) : null,
                    ]
                      .filter(Boolean)
                      .join(" · ")}
                  </div>
                </div>
                {live && (
                  <div className="flex flex-wrap items-center gap-1.5">
                    <button
                      type="button"
                      className="af-btn af-btn-sm"
                      aria-label={`Rename ${item.title}`}
                      onClick={() => setRenaming(item)}
                    >
                      <Pencil size={13} /> Rename
                    </button>
                    <button
                      type="button"
                      className="af-btn af-btn-sm"
                      aria-label={`Revoke ${item.title}`}
                      onClick={() => setRevoking(item)}
                    >
                      <Link2Off size={13} /> Revoke
                    </button>
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}

      <div className="mt-4">
        <Pagination page={page} totalPages={totalPages} onPageChange={setPage} />
      </div>

      {renaming && <RenameDialog item={renaming} onClose={() => setRenaming(null)} />}
      <ConfirmationDialog
        open={revoking !== null}
        onOpenChange={(open) => !open && setRevoking(null)}
        title="Revoke this share link?"
        description={`Anyone who opens the link to “${revoking?.title ?? ""}” will see that it was not found. This can't be undone.`}
        confirmLabel="Revoke link"
        pendingLabel="Revoking…"
        variant="destructive"
        isPending={revoke.isPending}
        onConfirm={() => void confirmRevoke()}
      />
    </>
  );
}

function RenameDialog({ item, onClose }: { item: SharedTranscriptListItem; onClose: () => void }) {
  const [title, setTitle] = useState(item.title);
  const rename = useRenameSharedTranscript();
  const trimmed = title.trim();

  async function save() {
    await rename.mutateAsync({ id: item.id, title: trimmed });
    onClose();
  }

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Rename shared chat</DialogTitle>
          <DialogDescription>The title is the only part of a shared chat that can change.</DialogDescription>
        </DialogHeader>
        <Field>
          <FieldLabel htmlFor="shared-transcript-rename">Title</FieldLabel>
          <Input
            id="shared-transcript-rename"
            value={title}
            maxLength={200}
            onChange={(event) => setTitle(event.target.value)}
          />
          {rename.isError && (
            <FieldDescription role="alert" className="text-destructive">
              {getErrorDisplay(rename.error).description}
            </FieldDescription>
          )}
        </Field>
        <DialogFooter>
          <Button type="button" variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button
            type="button"
            disabled={!trimmed || trimmed === item.title || rename.isPending}
            onClick={() => void save().catch(() => {})}
          >
            {rename.isPending ? "Saving…" : "Save title"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
