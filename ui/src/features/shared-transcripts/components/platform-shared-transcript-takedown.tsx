"use client";

import { useState, type FormEvent } from "react";
import { Link2Off, ShieldAlert } from "lucide-react";

import { ConfirmationDialog } from "@/components/confirmation-dialog";
import { SettingsHint } from "@/components/settings/settings-hint";
import { Field, FieldDescription, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { ApiError } from "@/shared/api/error/errors";
import { getErrorDisplay } from "@/shared/api/error/get-error-display";

import { useTakeDownSharedTranscript } from "../hooks/use-shared-transcripts";
import { isNoResponse } from "../request-errors";
import type { SharedTranscriptTakenDown } from "../schemas";

/**
 * Platform settings → Shared chats. A Platform Administrator pastes a Share Link and takes
 * it down, in whichever Organization it belongs to. Nothing is listed: only the link finds
 * a Shared Transcript, and the answer names it just enough to confirm which one it was.
 */
export function PlatformSharedTranscriptTakedown() {
  const [link, setLink] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [result, setResult] = useState<SharedTranscriptTakenDown | null>(null);
  const takeDown = useTakeDownSharedTranscript();
  const trimmed = link.trim();

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!trimmed) return;
    setResult(null);
    takeDown.reset();
    setConfirming(true);
  }

  async function confirm() {
    try {
      setResult(await takeDown.mutateAsync(trimmed));
      setLink("");
    } catch {
      // Shown under the field; the link stays so it can be corrected.
    } finally {
      setConfirming(false);
    }
  }

  return (
    <>
      <SettingsHint>
        <ShieldAlert size={15} style={{ flexShrink: 0, marginTop: 2 }} />
        <span>
          Take down a shared chat reported to you, in any organization. Paste its link; shared chats can&apos;t be
          browsed from here. The organization&apos;s owners and admins see the takedown in their audit log.
        </span>
      </SettingsHint>

      <form className="af-card p-5" aria-label="Take down a shared chat" onSubmit={submit}>
        <Field>
          <FieldLabel htmlFor="shared-transcript-takedown-link">Share Link</FieldLabel>
          <Input
            id="shared-transcript-takedown-link"
            value={link}
            placeholder="https://…/s/…"
            maxLength={2048}
            autoComplete="off"
            spellCheck={false}
            onChange={(event) => setLink(event.target.value)}
          />
          <FieldDescription>The page link or the token alone.</FieldDescription>
          {takeDown.isError && (
            <FieldDescription role="alert" className="text-destructive">
              {takedownError(takeDown.error)}
            </FieldDescription>
          )}
        </Field>
        <div className="mt-4 flex justify-end">
          <button type="submit" className="af-btn af-btn-sm" disabled={!trimmed || takeDown.isPending}>
            <Link2Off size={13} /> Take down
          </button>
        </div>
        {result && (
          <p className="mb-0 mt-3 text-sm" role="status">
            {result.alreadyRevoked
              ? `“${result.title}” from ${result.agentName} in ${result.organizationName} was already revoked. It is taken down now, so it can't be restored.`
              : `Taken down: “${result.title}” from ${result.agentName} in ${result.organizationName}.`}
          </p>
        )}
      </form>

      <ConfirmationDialog
        open={confirming}
        onOpenChange={setConfirming}
        title="Take down this shared chat?"
        description="Anyone who opens the link will see that it was not found. This can't be undone."
        confirmLabel="Take down link"
        pendingLabel="Taking down…"
        variant="destructive"
        isPending={takeDown.isPending}
        onConfirm={() => void confirm()}
      />
    </>
  );
}

function takedownError(error: unknown): string {
  // It may have gone through; a second takedown of the same link changes nothing.
  if (isNoResponse(error)) {
    return "No answer came back, so the link may already be taken down. Taking it down again is safe.";
  }
  // The API says what was wrong with the link (not a Share Link, or no such link).
  if (error instanceof ApiError && (error.status === 400 || error.status === 404) && error.message) {
    return error.message;
  }
  return getErrorDisplay(error).description;
}
