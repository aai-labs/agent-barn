"use client";

import { Copy } from "lucide-react";
import { toast } from "sonner";

import { useSecondsLeft } from "../hooks/use-seconds-left";
import { useSlackLinks } from "../hooks/use-slack-links-query";
import type { SlackLinkCode } from "../schemas";
import { formatCountdown } from "../utils";

/**
 * The one-time code while it waits to be sent in Slack. Mount it once per code (key it by
 * the code) so its countdown starts with the code; it polls the Member's links until the
 * code expires or the panel goes away.
 */
export function SlackLinkCodePanel({
  organizationId,
  linkCode,
  isIssuing,
  onNewCode,
  onCancel,
}: {
  organizationId: string;
  linkCode: SlackLinkCode;
  isIssuing: boolean;
  onNewCode: () => void;
  onCancel: () => void;
}) {
  const secondsLeft = useSecondsLeft(linkCode.expiresAt) ?? 0;
  const expired = secondsLeft === 0;
  useSlackLinks(organizationId, { poll: !expired });

  return (
    <div
      className="rounded-lg p-4 mb-5"
      style={{ background: "var(--bg-soft)" }}
      role="region"
      aria-label="Slack link code"
    >
      {expired ? (
        <p className="text-sm font-medium mb-3">This code expired.</p>
      ) : (
        <>
          <p className="text-sm mb-3" style={{ color: "var(--ink-2)" }}>
            Send this code in a direct message to any of this Organization&apos;s Agents in Slack.
          </p>
          <div className="flex flex-wrap items-center gap-3 mb-2">
            <code
              className="font-mono text-[26px] font-semibold tracking-[0.12em]"
              style={{ color: "var(--ink)" }}
              data-testid="slack-link-code"
            >
              {linkCode.code}
            </code>
            <button
              type="button"
              className="af-btn af-btn-sm"
              aria-label="Copy code"
              title="Copy code"
              onClick={() => {
                void navigator.clipboard.writeText(linkCode.code).then(() => toast.success("Code copied to clipboard"));
              }}
            >
              <Copy width={13} height={13} /> Copy
            </button>
          </div>
          <p className="text-xs mb-3" style={{ color: "var(--ink-3)" }} aria-live="polite">
            Expires in {formatCountdown(secondsLeft)} · Waiting for your message in Slack…
          </p>
        </>
      )}
      <div className="flex flex-wrap gap-2">
        <button type="button" className="af-btn af-btn-sm" disabled={isIssuing} onClick={onNewCode}>
          {isIssuing ? "Getting a code…" : "Get a new code"}
        </button>
        <button type="button" className="af-btn af-btn-sm" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </div>
  );
}
