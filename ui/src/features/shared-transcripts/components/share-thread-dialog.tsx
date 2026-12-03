"use client";

import { useMemo, useRef, useState, type MouseEvent } from "react";
import { CopyIcon, Link2Off } from "lucide-react";
import { toast } from "sonner";

import { ConfirmationDialog } from "@/components/confirmation-dialog";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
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
import { InputGroup, InputGroupAddon, InputGroupButton, InputGroupInput } from "@/components/ui/input-group";
import { Skeleton } from "@/components/ui/skeleton";
import { getErrorDisplay } from "@/shared/api/error/get-error-display";

import {
  useRenameSharedTranscript,
  useRevokeSharedTranscript,
  useSharePreview,
  useShareWebChatThread,
} from "../hooks/use-shared-transcripts";
import type { SharedTranscriptCreated, SharedTranscriptPreview } from "../schemas";
import { defaultTitle } from "../utils";

interface ShareThreadDialogProps {
  agentId: string;
  agentName: string;
  threadId: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

const PARTICIPANT = "Participant 1";

/**
 * Shares a Web Chat thread as a Shared Transcript. The sharer first previews the thread
 * exactly as it would appear publicly and picks which messages to include; the Share
 * Link is then shown once, like a Personal API Key, since only its hash is stored.
 */
export function ShareThreadDialog({ agentId, agentName, threadId, open, onOpenChange }: ShareThreadDialogProps) {
  const [created, setCreated] = useState<SharedTranscriptCreated | null>(null);
  const preview = useSharePreview(agentId, threadId, open && !created);

  function handleOpenChange(next: boolean) {
    if (!next) setCreated(null);
    onOpenChange(next);
  }

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      <DialogContent className="sm:max-w-2xl">
        {created ? (
          <CreatedStep created={created} onDone={() => handleOpenChange(false)} />
        ) : preview.isPending ? (
          <LoadingStep />
        ) : preview.isError ? (
          <>
            <DialogHeader>
              <DialogTitle>Share this chat</DialogTitle>
              <DialogDescription role="alert">{getErrorDisplay(preview.error).description}</DialogDescription>
            </DialogHeader>
            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => handleOpenChange(false)}>
                Close
              </Button>
            </DialogFooter>
          </>
        ) : (
          <ChooseStep
            // A fresh preview starts a fresh selection.
            key={preview.dataUpdatedAt}
            agentId={agentId}
            agentName={agentName}
            threadId={threadId}
            preview={preview.data}
            onCreated={setCreated}
            onCancel={() => handleOpenChange(false)}
          />
        )}
      </DialogContent>
    </Dialog>
  );
}

function LoadingStep() {
  return (
    <>
      <DialogHeader>
        <DialogTitle>Share this chat</DialogTitle>
        <DialogDescription>Loading the chat…</DialogDescription>
      </DialogHeader>
      <div className="flex flex-col gap-2" aria-hidden>
        <Skeleton className="h-9 w-full" />
        <Skeleton className="h-40 w-full" />
      </div>
    </>
  );
}

interface ChooseStepProps {
  agentId: string;
  agentName: string;
  threadId: string;
  preview: SharedTranscriptPreview;
  onCreated: (created: SharedTranscriptCreated) => void;
  onCancel: () => void;
}

function ChooseStep({ agentId, agentName, threadId, preview, onCreated, onCancel }: ChooseStepProps) {
  const { messages, maxMessages, ownName, hasEarlier } = preview;
  // Everything by default, or the latest messages that fit when the thread is longer.
  const [included, setIncluded] = useState(() => new Set(messages.slice(-maxMessages).map((m) => m.id)));
  const [title, setTitle] = useState("");
  const [showOwnName, setShowOwnName] = useState(false);
  const lastToggled = useRef<number | null>(null);
  const share = useShareWebChatThread(agentId);

  const selection = useMemo(() => {
    const indexes = messages.flatMap((message, index) => (included.has(message.id) ? [index] : []));
    if (indexes.length === 0) return null;
    const first = indexes[0];
    const last = indexes[indexes.length - 1];
    return {
      first,
      last,
      count: indexes.length,
      span: last - first + 1,
      excludedMessageIds: messages
        .slice(first, last + 1)
        .filter((message) => !included.has(message.id))
        .map((message) => message.id),
    };
  }, [included, messages]);

  const tooLong = selection !== null && selection.span > maxMessages;
  const sharerLabel = showOwnName && ownName ? ownName : PARTICIPANT;

  function toggle(index: number, event: MouseEvent) {
    event.preventDefault();
    const id = messages[index].id;
    const value = !included.has(id);
    // Shift-click sets every message between the last one toggled and this one.
    const from = event.shiftKey && lastToggled.current !== null ? Math.min(lastToggled.current, index) : index;
    const to = event.shiftKey && lastToggled.current !== null ? Math.max(lastToggled.current, index) : index;
    setIncluded((current) => {
      const next = new Set(current);
      for (const message of messages.slice(from, to + 1)) {
        if (value) next.add(message.id);
        else next.delete(message.id);
      }
      return next;
    });
    lastToggled.current = index;
  }

  async function createLink() {
    if (!selection) return;
    const result = await share.mutateAsync({
      threadId,
      firstMessageId: messages[selection.first].id,
      lastMessageId: messages[selection.last].id,
      excludedMessageIds: selection.excludedMessageIds,
      title: title.trim() || undefined,
      showOwnName,
    });
    onCreated(result);
  }

  return (
    <>
      <DialogHeader>
        <DialogTitle>Share this chat</DialogTitle>
        <DialogDescription>
          Creates a public, read-only copy of the messages you choose with {agentName}. Later messages are not
          added. Tool calls and approvals are left out.
        </DialogDescription>
      </DialogHeader>

      <Field>
        <FieldLabel htmlFor="shared-transcript-title">Title (optional)</FieldLabel>
        <Input
          id="shared-transcript-title"
          value={title}
          maxLength={200}
          placeholder={selection ? defaultTitle(messages[selection.first].content) : "Defaults to the first message"}
          onChange={(event) => setTitle(event.target.value)}
        />
      </Field>

      <div className="flex flex-col gap-2">
        <div className="flex items-center justify-between gap-2">
          <span id="shared-transcript-messages" className="text-sm font-medium">
            Messages
          </span>
          <div className="flex gap-1">
            <Button
              type="button"
              size="sm"
              variant="ghost"
              onClick={() => setIncluded(new Set(messages.slice(-maxMessages).map((m) => m.id)))}
            >
              {messages.length > maxMessages ? `Select latest ${maxMessages}` : "Select all"}
            </Button>
            <Button type="button" size="sm" variant="ghost" onClick={() => setIncluded(new Set())}>
              Clear
            </Button>
          </div>
        </div>
        <ol
          aria-labelledby="shared-transcript-messages"
          className="flex max-h-[42vh] flex-col overflow-y-auto rounded-md border"
        >
          {messages.map((message, index) => {
            const checked = included.has(message.id);
            const inputId = `shared-transcript-message-${message.id}`;
            return (
              <li
                key={message.id}
                className="flex gap-3 border-b px-3 py-2 last:border-b-0 data-[excluded=true]:opacity-55"
                data-excluded={!checked}
              >
                <Checkbox
                  id={inputId}
                  checked={checked}
                  className="mt-0.5"
                  aria-label={`Include message ${index + 1}`}
                  onClick={(event) => toggle(index, event)}
                />
                <label htmlFor={inputId} className="min-w-0 flex-1 cursor-pointer">
                  <span className="block text-xs text-muted-foreground">
                    {message.fromAgent ? message.senderLabel : sharerLabel}
                  </span>
                  <span className="line-clamp-3 text-sm break-words whitespace-pre-wrap">{message.content}</span>
                </label>
              </li>
            );
          })}
        </ol>
        <p className="text-xs text-muted-foreground" aria-live="polite">
          {selection
            ? `${selection.count} of ${messages.length} messages selected. Shift-click to select a run.`
            : "No messages selected."}
          {hasEarlier && ` Only the latest ${messages.length} messages can be shared.`}
        </p>
        {tooLong && selection && (
          <p role="alert" className="text-xs text-destructive">
            From the first to the last selected message spans {selection.span} messages; a share holds at most{" "}
            {maxMessages} in a row.
          </p>
        )}
      </div>

      <Field orientation="horizontal">
        <Checkbox
          id="shared-transcript-own-name"
          checked={showOwnName}
          disabled={!ownName}
          onCheckedChange={(value) => setShowOwnName(value === true)}
        />
        <div className="flex flex-col gap-0.5">
          <FieldLabel htmlFor="shared-transcript-own-name">
            {ownName ? `Show my name, ${ownName}` : "Show my name"}
          </FieldLabel>
          <FieldDescription>
            {ownName
              ? `Otherwise your messages show as “${PARTICIPANT}”.`
              : `Your profile has no name, so your messages show as “${PARTICIPANT}”.`}
          </FieldDescription>
        </div>
      </Field>

      {share.isError && (
        <p role="alert" className="text-sm text-destructive">
          {getErrorDisplay(share.error).description}
        </p>
      )}

      <DialogFooter>
        <Button type="button" variant="outline" onClick={onCancel}>
          Cancel
        </Button>
        <Button
          type="button"
          disabled={!selection || tooLong || share.isPending}
          onClick={() => void createLink().catch(() => {})}
        >
          {share.isPending ? "Creating link…" : "Create link"}
        </Button>
      </DialogFooter>
    </>
  );
}

function CreatedStep({ created, onDone }: { created: SharedTranscriptCreated; onDone: () => void }) {
  const [savedTitle, setSavedTitle] = useState(created.sharedTranscript.title);
  const [title, setTitle] = useState(savedTitle);
  const [revoked, setRevoked] = useState(false);
  const [confirmRevokeOpen, setConfirmRevokeOpen] = useState(false);
  const rename = useRenameSharedTranscript();
  const revoke = useRevokeSharedTranscript();

  const shareUrl = new URL(created.path, window.location.origin).toString();
  const canSaveTitle = !revoked && title.trim() !== "" && title.trim() !== savedTitle && !rename.isPending;

  async function copyLink() {
    await navigator.clipboard.writeText(shareUrl);
    toast.success("Share link copied");
  }

  async function saveTitle() {
    const updated = await rename.mutateAsync({ id: created.sharedTranscript.id, title: title.trim() });
    setSavedTitle(updated.title);
    setTitle(updated.title);
    toast.success("Title saved");
  }

  async function revokeLink() {
    await revoke.mutateAsync(created.sharedTranscript.id);
    setConfirmRevokeOpen(false);
    setRevoked(true);
  }

  return (
    <>
      <DialogHeader>
        <DialogTitle>Share link ready</DialogTitle>
        <DialogDescription>
          {revoked
            ? "The link is revoked. Anyone who opens it now sees that it was not found."
            : "Anyone with this link can read the chat without signing in. Copy it now: it is shown only once."}
        </DialogDescription>
      </DialogHeader>

      <Field>
        <FieldLabel htmlFor="shared-transcript-link">Share link</FieldLabel>
        {/* Read-only, and styled so: muted, monospace, selected whole on focus, copied inline. */}
        <InputGroup className="bg-muted/60">
          <InputGroupInput
            id="shared-transcript-link"
            value={shareUrl}
            readOnly
            disabled={revoked}
            aria-readonly
            className="cursor-text font-mono text-[0.8125rem] text-muted-foreground"
            onFocus={(event) => event.currentTarget.select()}
          />
          {!revoked && (
            <InputGroupAddon align="inline-end">
              <InputGroupButton size="sm" onClick={() => void copyLink()}>
                <CopyIcon data-icon="inline-start" />
                Copy link
              </InputGroupButton>
            </InputGroupAddon>
          )}
        </InputGroup>
        <FieldDescription>{created.sharedTranscript.messageCount} messages</FieldDescription>
      </Field>

      <Field>
        <FieldLabel htmlFor="shared-transcript-saved-title">Title</FieldLabel>
        <div className="flex gap-2">
          <Input
            id="shared-transcript-saved-title"
            value={title}
            maxLength={200}
            disabled={revoked}
            onChange={(event) => setTitle(event.target.value)}
          />
          <Button
            type="button"
            variant="outline"
            disabled={!canSaveTitle}
            onClick={() => void saveTitle().catch(() => {})}
          >
            {rename.isPending ? "Saving…" : "Save title"}
          </Button>
        </div>
        {rename.isError && (
          <FieldDescription role="alert" className="text-destructive">
            {getErrorDisplay(rename.error).description}
          </FieldDescription>
        )}
      </Field>

      <DialogFooter>
        {!revoked && (
          <Button type="button" variant="outline" onClick={() => setConfirmRevokeOpen(true)}>
            <Link2Off data-icon="inline-start" />
            Revoke link
          </Button>
        )}
        <Button type="button" onClick={onDone}>
          Done
        </Button>
      </DialogFooter>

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
