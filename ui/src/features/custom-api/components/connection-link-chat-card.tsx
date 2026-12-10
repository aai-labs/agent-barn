"use client";

import { useAssistantDataUI, type DataMessagePartProps } from "@assistant-ui/react";
import { ExternalLink, KeyRound, Lock } from "lucide-react";

import type { ConnectionChatLink } from "../chat-links";

/** The message part a Web Chat message carries for each connection link the Agent sent. */
export const CONNECTION_LINK_DATA_PART = "connection-link";

/**
 * The connection link as a card: what it connects and a button to the page. It shows only what
 * the link says; the page checks who may add the key when it opens.
 */
function ConnectionLinkChatCard({ data }: DataMessagePartProps<ConnectionChatLink>) {
  const { connection } = data;
  const replace = connection !== null;
  const title = connection ?? data.name ?? "Connect an API";
  const label = replace
    ? `Replace the ${connection} key`
    : data.name
      ? `Connect ${data.name}`
      : "Connect an API";
  return (
    <section
      aria-label={label}
      className="mt-2 flex max-w-xl flex-col gap-3 rounded-xl border border-[var(--line)] bg-[var(--bg-elev)] px-4 py-3"
    >
      <div className="flex items-center gap-3">
        <span
          aria-hidden
          className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-[var(--bg-soft)] text-[var(--ink-3)]"
        >
          <KeyRound size={17} />
        </span>
        <div className="min-w-0 flex-1">
          <p className="line-clamp-2 text-sm font-semibold break-words text-[var(--ink)]">
            {replace ? <code className="font-mono">{title}</code> : title}
          </p>
          <p className="mt-0.5 truncate text-xs text-[var(--ink-3)]">
            {replace ? "Replace this connection's key" : (data.baseUrl ?? "New API connection")}
          </p>
        </div>
      </div>
      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2">
        <p className="m-0 flex min-w-0 items-center gap-1.5 text-xs text-[var(--ink-3)]">
          <Lock aria-hidden className="size-3 shrink-0" />
          You enter the key in Agent Barn, never in this chat.
        </p>
        <a
          className="af-btn af-btn-sm af-btn-primary shrink-0"
          href={data.href}
          target="_blank"
          rel="noopener noreferrer"
        >
          {replace ? "Replace key" : "Add key"}
          <ExternalLink aria-hidden className="size-3" />
        </a>
      </div>
    </section>
  );
}

const CONNECTION_LINK_UI = { name: CONNECTION_LINK_DATA_PART, render: ConnectionLinkChatCard };

/** Shows each connection link in an Agent's Web Chat message as a card under it. */
export function ConnectionLinkChatCardRenderer() {
  useAssistantDataUI(CONNECTION_LINK_UI);
  return null;
}
