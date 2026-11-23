"use client";

import { useState } from "react";

import { ConfirmationDialog } from "@/components/confirmation-dialog";
import { useOrganizationContext } from "@/features/organizations/providers/organization-provider";
import { ApiError } from "@/shared/api/error/errors";

import { useSlackLinksActions } from "../hooks/use-slack-links-actions";
import { useSlackLinks } from "../hooks/use-slack-links-query";
import type { SlackLink, SlackLinkCode } from "../schemas";
import { formatLinkedDate, slackLinkMethodLabel, slackUserLabel, slackWorkspaceLabel } from "../utils";
import { SlackLinkCodePanel } from "./slack-link-code-panel";

type PendingCode = {
  organizationId: string;
  linkCode: SlackLinkCode;
  /** The links that existed when the code was issued; a new one means the code was used. */
  knownLinkIds: string[];
};

function errorMessage(cause: unknown, fallback: string) {
  return cause instanceof Error && cause.message ? cause.message : fallback;
}

/** The signed-in Member's Slack users linked to their Membership in the selected Organization. */
export function SlackLinksSection() {
  const { selectedOrganization } = useOrganizationContext();
  const organizationId = selectedOrganization?.id ?? null;
  const { slackLinks, isLoadingSlackLinks, error, refetch } = useSlackLinks(organizationId);
  const { issueCode, unlink } = useSlackLinksActions(organizationId);
  const [pending, setPending] = useState<PendingCode | null>(null);
  const [unlinking, setUnlinking] = useState<SlackLink | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  if (!selectedOrganization || !organizationId) return null;

  const pendingHere = pending?.organizationId === organizationId ? pending : null;
  const codeUsed = Boolean(
    pendingHere && slackLinks?.some((link) => !pendingHere.knownLinkIds.includes(link.id)),
  );
  const showCode = pendingHere !== null && !codeUsed;
  const forbidden = error instanceof ApiError && error.status === 403;

  function getCode() {
    if (!organizationId) return;
    setMessage(null);
    issueCode.mutate(undefined, {
      onSuccess: (linkCode) =>
        setPending({ organizationId, linkCode, knownLinkIds: (slackLinks ?? []).map((link) => link.id) }),
      onError: (cause) => setMessage(errorMessage(cause, "Could not get a code. Try again.")),
    });
  }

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

      {forbidden ? null : showCode && pendingHere ? (
        <SlackLinkCodePanel
          key={pendingHere.linkCode.code}
          organizationId={organizationId}
          linkCode={pendingHere.linkCode}
          isIssuing={issueCode.isPending}
          onNewCode={getCode}
          onCancel={() => setPending(null)}
        />
      ) : (
        <div className="flex flex-wrap items-center gap-3 mb-5">
          <button
            type="button"
            className="af-btn af-btn-primary"
            disabled={issueCode.isPending}
            onClick={getCode}
          >
            {issueCode.isPending ? "Getting a code…" : "Link a Slack account"}
          </button>
          {codeUsed && (
            <span role="status" className="text-sm" style={{ color: "var(--ok, var(--ink-2))" }}>
              Slack account linked.
            </span>
          )}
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
