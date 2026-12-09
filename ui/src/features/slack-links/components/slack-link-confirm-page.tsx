"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useSyncExternalStore } from "react";

import { useCurrentUserContext } from "@/auth/hooks/use-current-user-context";
import { forgetReturnFragment, returnFragment } from "@/auth/return-path";
import { useOrganizationContext } from "@/features/organizations/providers/organization-provider";
import { ApiError } from "@/shared/api/error/errors";

import { useSlackLinksActions } from "../hooks/use-slack-links-actions";
import { SLACK_LINK_COMMAND, slackUserLabel, slackWorkspaceLabel } from "../utils";

const unchanging = () => () => {};

/** The secret of the link Agent Barn sent in Slack, from the fragment; undefined until the browser renders. */
function useLinkToken(): string | null | undefined {
  // The fragment is cleared once read, so later renders of this page keep what the first one found.
  // A Member who had to log in first gets it back from the tab, kept for this page while they did.
  const captured = useRef<string | null>(null);
  const linkToken = useCallback((): string | null => {
    const fragment =
      window.location.hash.slice(1) || returnFragment(`${window.location.pathname}${window.location.search}`);
    if (fragment) captured.current = fragment;
    return captured.current;
  }, []);
  const token = useSyncExternalStore<string | null | undefined>(unchanging, linkToken, () => undefined);
  useEffect(() => {
    // Off the address bar, out of history and out of the tab, so the secret is not left behind.
    if (window.location.hash) window.history.replaceState(null, "", window.location.pathname + window.location.search);
    forgetReturnFragment();
  }, []);
  return token;
}

function problem(cause: unknown): string {
  if (cause instanceof ApiError && cause.status === 403) {
    return "You are not a Member of this Organization, so you can't link a Slack account here.";
  }
  if (cause instanceof ApiError && cause.status === 404 && cause.message) return cause.message;
  return "Agent Barn could not check this link just now. Open it from Slack again in a moment.";
}

/** Links the signed-in Member to the Slack user Agent Barn sent this page's link to after `/agentbarn link`. */
export function SlackLinkConfirmPage({ organizationId }: { organizationId: string }) {
  const token = useLinkToken();
  const { lookup, confirm } = useSlackLinksActions(organizationId);
  const { organizations } = useOrganizationContext();
  const user = useCurrentUserContext().data?.data;
  const organization = organizations.find((candidate) => candidate.id === organizationId);
  const { mutate: lookUp } = lookup;

  useEffect(() => {
    if (token) lookUp(token);
  }, [token, lookUp]);

  const request = lookup.data;
  const you = user ? user.fullName || user.email : "you";
  const accountLink = (
    <Link className="af-btn" href="/dashboard/account">
      Your linked Slack accounts
    </Link>
  );

  let body;
  if (token === undefined || lookup.isPending) {
    body = <p role="status">Checking the link…</p>;
  } else if (token === null) {
    body = (
      <p role="alert">
        This page needs the link Agent Barn sent you in Slack. Type{" "}
        <code className="font-mono font-semibold">{SLACK_LINK_COMMAND}</code> to an Agent in Slack, then open the link
        from your direct messages.
      </p>
    );
  } else if (lookup.error) {
    body = <p role="alert">{problem(lookup.error)}</p>;
  } else if (confirm.data) {
    body = (
      <>
        <p role="status" className="font-medium" style={{ color: "var(--ok, var(--ink))" }}>
          Linked.
        </p>
        <p>
          Agents in {slackWorkspaceLabel(confirm.data)} now act for you when {slackUserLabel(confirm.data)} writes to
          them. You can go back to Slack.
        </p>
        <div>{accountLink}</div>
      </>
    );
  } else if (request) {
    body = (
      <>
        <p>
          <strong>{slackUserLabel(request)}</strong> in <strong>{slackWorkspaceLabel(request)}</strong> will be
          linked to {you}
          {organization ? ` in ${organization.name}` : ""}. {organization?.name ?? "This Organization"}&apos;s Agents
          in that workspace then act for you when that Slack account writes to them, with your access.
        </p>
        <p className="text-sm" style={{ color: "var(--ink-3)" }}>
          Only continue if this is your own Slack account. Linking it ends any earlier link of yours in that
          workspace.
        </p>
        {confirm.error && <p role="alert">{problem(confirm.error)}</p>}
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            className="af-btn af-btn-primary"
            disabled={confirm.isPending}
            onClick={() => confirm.mutate(token)}
          >
            {confirm.isPending ? "Linking…" : "Link my Slack account"}
          </button>
          <Link className="af-btn" href="/dashboard/account">
            Cancel
          </Link>
        </div>
      </>
    );
  }

  return (
    <div className="mx-auto max-w-xl">
      <section className="af-card flex flex-col gap-4 p-6" aria-labelledby="slack-link-heading">
        <h1 id="slack-link-heading" className="m-0 text-[22px] font-semibold tracking-tight">
          Link your Slack account
        </h1>
        {body}
      </section>
    </div>
  );
}
