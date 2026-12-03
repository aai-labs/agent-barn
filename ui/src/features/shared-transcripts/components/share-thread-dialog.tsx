"use client";

import { useState } from "react";
import { CopyIcon, Link2Off } from "lucide-react";
import { toast } from "sonner";

import { ConfirmationDialog } from "@/components/confirmation-dialog";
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
import { getErrorDisplay } from "@/shared/api/error/get-error-display";

import { useRevokeSharedTranscript, useShareWebChatThread } from "../hooks/use-shared-transcripts";
import type { SharedTranscriptCreated } from "../schemas";

interface ShareThreadDialogProps {
  agentId: string;
  agentName: string;
  threadId: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

/**
 * Shares a whole Web Chat thread as a Shared Transcript. The Share Link is shown once,
 * like a Personal API Key: only its hash is stored.
 */
export function ShareThreadDialog({ agentId, agentName, threadId, open, onOpenChange }: ShareThreadDialogProps) {
  const [title, setTitle] = useState("");
  const [created, setCreated] = useState<SharedTranscriptCreated | null>(null);
  const [revoked, setRevoked] = useState(false);
  const [confirmRevokeOpen, setConfirmRevokeOpen] = useState(false);
  const share = useShareWebChatThread(agentId);
  const revoke = useRevokeSharedTranscript();

  const shareUrl = created ? new URL(created.path, window.location.origin).toString() : "";

  function handleOpenChange(next: boolean) {
    if (!next) {
      setTitle("");
      setCreated(null);
      setRevoked(false);
      share.reset();
    }
    onOpenChange(next);
  }

  async function createLink() {
    const result = await share.mutateAsync({ threadId, title: title.trim() || undefined });
    setCreated(result);
  }

  async function copyLink() {
    await navigator.clipboard.writeText(shareUrl);
    toast.success("Share link copied");
  }

  async function revokeLink() {
    if (!created) return;
    await revoke.mutateAsync(created.sharedTranscript.id);
    setConfirmRevokeOpen(false);
    setRevoked(true);
  }

  return (
    <>
      <Dialog open={open} onOpenChange={handleOpenChange}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{created ? "Share link ready" : "Share this chat"}</DialogTitle>
            <DialogDescription>
              {created
                ? revoked
                  ? "The link is revoked. Anyone who opens it now sees that it was not found."
                  : "Anyone with this link can read the chat without signing in. Copy it now: it is shown only once."
                : `Creates a public, read-only copy of this chat with ${agentName}. Later messages are not added, and you appear as “Participant 1”. Tool calls and approvals are left out.`}
            </DialogDescription>
          </DialogHeader>

          {created ? (
            <Field>
              <FieldLabel htmlFor="shared-transcript-link">Share link</FieldLabel>
              <Input id="shared-transcript-link" value={shareUrl} readOnly disabled={revoked} />
              <FieldDescription>
                {created.sharedTranscript.messageCount} messages · “{created.sharedTranscript.title}”
              </FieldDescription>
            </Field>
          ) : (
            <Field>
              <FieldLabel htmlFor="shared-transcript-title">Title (optional)</FieldLabel>
              <Input
                id="shared-transcript-title"
                value={title}
                maxLength={200}
                placeholder="Defaults to the first message"
                onChange={(event) => setTitle(event.target.value)}
              />
              {share.isError && (
                <FieldDescription role="alert" className="text-destructive">
                  {getErrorDisplay(share.error).description}
                </FieldDescription>
              )}
            </Field>
          )}

          <DialogFooter>
            {created ? (
              <>
                {!revoked && (
                  <Button type="button" variant="outline" onClick={() => setConfirmRevokeOpen(true)}>
                    <Link2Off data-icon="inline-start" />
                    Revoke link
                  </Button>
                )}
                {!revoked && (
                  <Button type="button" variant="outline" onClick={() => void copyLink()}>
                    <CopyIcon data-icon="inline-start" />
                    Copy link
                  </Button>
                )}
                <Button type="button" onClick={() => handleOpenChange(false)}>
                  Done
                </Button>
              </>
            ) : (
              <>
                <Button type="button" variant="outline" onClick={() => handleOpenChange(false)}>
                  Cancel
                </Button>
                <Button type="button" disabled={share.isPending} onClick={() => void createLink().catch(() => {})}>
                  {share.isPending ? "Creating link…" : "Create link"}
                </Button>
              </>
            )}
          </DialogFooter>
        </DialogContent>
      </Dialog>
      <ConfirmationDialog
        open={confirmRevokeOpen}
        onOpenChange={setConfirmRevokeOpen}
        title="Revoke this share link?"
        description="Anyone who opens it will see that it was not found. This can't be undone; to share again, create a new link."
        confirmLabel="Revoke link"
        pendingLabel="Revoking…"
        variant="destructive"
        isPending={revoke.isPending}
        onConfirm={() =>
          revokeLink().catch(() => {
            toast.error("Couldn't revoke the link. Try again.");
          })
        }
      />
    </>
  );
}
