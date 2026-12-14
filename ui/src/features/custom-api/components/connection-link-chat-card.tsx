"use client";

import { useMemo, useState } from "react";
import { useAssistantDataUI, type DataMessagePartProps } from "@assistant-ui/react";
import { KeyRound, Lock } from "lucide-react";

import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";

import type { ConnectionChatLink } from "../chat-links";
import { ConnectionLinkFlow } from "./connection-link-flow";

/** The message part a Web Chat message carries for each connection link the Agent sent. */
export const CONNECTION_LINK_DATA_PART = "connection-link";

/**
 * The connection link as a card: what it connects, and a button that adds or replaces the key in
 * a dialog over the chat. The card shows only what the link says; the dialog checks who may save.
 */
function ConnectionLinkChatCard({ agentId, link }: { agentId: string; link: ConnectionChatLink }) {
  const [open, setOpen] = useState(false);
  const { connection } = link;
  const replace = connection !== null;
  const title = connection ?? link.name ?? "Connect an API";
  const label = replace ? `Replace the ${connection} key` : link.name ? `Connect ${link.name}` : "Connect an API";
  return (
    <>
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
              {replace ? "Replace this connection's key" : (link.baseUrl ?? "New API connection")}
            </p>
          </div>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2">
          <p className="m-0 flex min-w-0 items-center gap-1.5 text-xs text-[var(--ink-3)]">
            <Lock aria-hidden className="size-3 shrink-0" />
            You enter the key in Agent Barn, never in this chat.
          </p>
          <button type="button" className="af-btn af-btn-sm af-btn-primary shrink-0" onClick={() => setOpen(true)}>
            {replace ? "Replace key" : "Add key"}
          </button>
        </div>
      </section>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="flex max-h-[92vh] w-[calc(100vw-2rem)] max-w-[460px] flex-col gap-0 overflow-hidden p-0 sm:max-w-[460px]">
          <DialogTitle className="sr-only">{label}</DialogTitle>
          <DialogDescription className="sr-only">
            The key is saved in Agent Barn and never sent in the chat.
          </DialogDescription>
          <div className="min-h-0 flex-1 overflow-y-auto px-6 pt-10 pb-6">
            {open && <ConnectionLinkFlow agentId={agentId} target={link} inChat />}
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}

/** Shows each connection link in an Agent's Web Chat message as a card under it. */
export function ConnectionLinkChatCardRenderer({ agentId }: { agentId: string }) {
  const dataUI = useMemo(() => {
    function ConnectionLinkPart({ data }: DataMessagePartProps<ConnectionChatLink>) {
      return <ConnectionLinkChatCard agentId={agentId} link={data} />;
    }
    return { name: CONNECTION_LINK_DATA_PART, render: ConnectionLinkPart };
  }, [agentId]);

  useAssistantDataUI(dataUI);

  return null;
}
