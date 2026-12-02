"use client";

import { useState } from "react";

import { ConfirmationDialog } from "@/components/confirmation-dialog";
import { useOrganizationContext } from "@/features/organizations/providers/organization-provider";
import { ApiError } from "@/shared/api/error/errors";

import { useSlackLinksActions } from "../hooks/use-slack-links-actions";
import { useSlackLinks } from "../hooks/use-slack-links-query";
import type { SlackLink } from "../schemas";
import {
  SLACK_LINK_COMMAND,
  formatLinkedDate,
  slackLinkMethodLabel,
  slackUserLabel,
  slackWorkspaceLabel,
} from "../utils";

function errorMessage(cause: unknown, fallback: string) {
  return cause instanceof Error && cause.message ? cause.message : fallback;
}

/** The signed-in Member's Slack users linked to their Membership in the selected Organization. */
export function SlackLinksSection() {
  const { selectedOrganization } = useOrganizationContext();
  const organizationId = selectedOrganization?.id ?? null;
  const { slackLinks, isLoadingSlackLinks, error, refetch } = useSlackLinks(organizationId);
  const { unlink } = useSlackLinksActions(organizationId);
  const [unlinking, setUnlinking] = useState<SlackLink | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  if (!selectedOrganization || !organizationId) return null;

  const forbidden = error instanceof ApiError && error.status === 403;

  async function confirmUnlink() {
    if (!unlinking) return;
    setMessage(null);
    try {
      await unlink.mutateAsync(unlinking.id);
    } catch (cause) {
      setMessage(errorMessage(cause, `Could not unlink ${slackUserLabel(unlinking)}. Try again.`));
    }
    setUnlinking(null);
  }

  return (
    <section className="af-card p-6" aria-labelledby="slack-links-heading">
      <h2 id="slack-links-heading" className="font-semibold text-[15px] mb-1">
        Slack
      </h2>
      <p className="text-[13.5px] mb-5" style={{ color: "var(--ink-3)" }}>
        Link your Slack account so Agents in Slack can act for you in {selectedOrganization.name}, such as
        managing your workflows. Agent Barn links you automatically when your Slack email matches your verified
        Agent Barn email.
      </p>

      {forbidden ? null : (
        <div className="rounded-lg p-4 mb-5 text-sm" style={{ background: "var(--bg-soft)", color: "var(--ink-2)" }}>
          To link another Slack account, type <code className="font-mono font-semibold">{SLACK_LINK_COMMAND}</code> to
          any of {selectedOrganization.name}&apos;s Agents in Slack. Agent Barn sends you a link in your direct
          messages with that Agent; open it here, signed in, to finish.
        </div>
      )}

      {message && (
        <p role="alert" className="text-sm mb-3" style={{ color: "var(--err)" }}>
          {message}
        </p>
      )}

      {error ? (
        <div role="alert" className="text-sm">
          {forbidden ? (
            "You are not a Member of this Organization, so you can't link Slack here."
          ) : (
            <>
              Could not load your linked Slack accounts.{" "}
              <button type="button" className="af-btn af-btn-sm" onClick={() => void refetch()}>
                Try again
              </button>
            </>
          )}
        </div>
      ) : isLoadingSlackLinks ? (
        <p className="text-sm">Loading linked Slack accounts…</p>
      ) : !slackLinks || slackLinks.length === 0 ? (
        <p className="text-sm">No Slack accounts linked yet.</p>
      ) : (
        <ul className="divide-y" style={{ borderColor: "var(--line)" }} aria-label="Linked Slack accounts">
          {slackLinks.map((link) => (
            <li
              key={link.id}
              className="py-3 flex flex-wrap gap-3 items-center justify-between"
              data-testid="slack-link"
            >
              <div>
                <div className="font-medium text-sm">
                  {slackUserLabel(link)}
                  <span className="font-normal ml-2" style={{ color: "var(--ink-3)" }}>
                    in {slackWorkspaceLabel(link)}
                  </span>
                </div>
                <div className="text-xs" style={{ color: "var(--ink-3)" }}>
                  {slackLinkMethodLabel(link.method)} · {formatLinkedDate(link.createdAt)}
                </div>
              </div>
              <button
                type="button"
                className="af-btn af-btn-sm"
                aria-label={`Unlink ${slackUserLabel(link)} in ${slackWorkspaceLabel(link)}`}
                onClick={() => setUnlinking(link)}
              >
                Unlink
              </button>
            </li>
          ))}
        </ul>
      )}

      <ConfirmationDialog
        open={unlinking !== null}
        onOpenChange={(open) => {
          if (!open) setUnlinking(null);
        }}
        title="Unlink Slack account?"
        description={
          unlinking
            ? `Agents in ${slackWorkspaceLabel(unlinking)} stop acting for ${slackUserLabel(unlinking)} in ${selectedOrganization.name} until you link again.`
            : ""
        }
        confirmLabel="Unlink"
        pendingLabel="Unlinking…"
        variant="destructive"
        isPending={unlink.isPending}
        onConfirm={confirmUnlink}
      />
    </section>
  );
}
