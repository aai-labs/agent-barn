import { useLayoutEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import { useLocation, useNavigate } from "@tanstack/react-router";
import { Share2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { ShareThreadDialog } from "@/features/shared-transcripts/components/share-thread-dialog";
import type { ShareSource } from "@/features/shared-transcripts/schemas";

import type { Agent, ConversationChannel, ConversationMessage, ConversationThread } from "../schemas";
import { useChannelMessages, useConversationChannels } from "../hooks/use-conversations";
import { canAgent } from "../utils";

interface ConversationsTabProps {
  agent: Agent;
}

/**
 * The open channel, in the Agent page's address (`channel`). Read from the location, not
 * the page's route: the navigation panel lists the channels as soon as a navigation to the
 * page starts.
 */
function useSelectedChannel() {
  const selected = useLocation({ select: (location) => location.search.channel });
  const navigate = useNavigate();
  const select = (channel: string) =>
    void navigate({ to: ".", search: (prev) => ({ ...prev, channel }), replace: true, resetScroll: false });
  return [selected, select] as const;
}

function channelLabel(ch: ConversationChannel): string {
  if (ch.conversationType === "DM") {
    return ch.channelName ?? ch.channelId;
  }
  return `#${ch.channelName ?? ch.channelId.toLowerCase()}`;
}

function channelSelectionKey(channel: ConversationChannel): string {
  return `${channel.connectionId}:${channel.channelId}`;
}

/**
 * Below the breakpoint a framed panel with its own channel list; on desktop the page's whole
 * height, with the channels in the navigation panel beside it. The switch is CSS, so the
 * open conversation stays mounted when the window crosses the breakpoint.
 */
export function ConversationsTab({ agent }: ConversationsTabProps) {
  const { channels, isLoading, error, refetch } = useConversationChannels(agent.id);
  const [selectedChannel, setSelectedChannel] = useSelectedChannel();
  // On desktop the loading and empty states keep a margin; only the message panel runs
  // edge to edge.
  const inset = (node: ReactNode) => <div className="lg:p-6">{node}</div>;

  if (isLoading) return inset(<ConversationsSkeleton />);

  if (error) {
    return inset(
      <div
        className="flex flex-col items-center justify-center text-center py-20 rounded-2xl"
        style={{ border: "1px dashed var(--line-strong)" }}
      >
        <div className="font-medium text-[0.9375rem] mb-2" style={{ color: "var(--ink)" }}>
          Failed to load conversations
        </div>
        <Button type="button" variant="outline" size="sm" onClick={() => void refetch()}>
          Retry
        </Button>
      </div>,
    );
  }

  if (channels.length === 0) {
    return inset(
      <div
        className="flex flex-col items-center justify-center text-center py-20 rounded-2xl"
        style={{ border: "1px dashed var(--line-strong)" }}
      >
        <div className="text-3xl mb-3">💬</div>
        <div className="font-medium text-[0.9375rem] mb-1" style={{ color: "var(--ink)" }}>
          No conversations yet
        </div>
        <div className="text-[0.844rem]" style={{ color: "var(--ink-3)" }}>
          Messages will appear here once the agent starts receiving messages.
        </div>
      </div>,
    );
  }

  const activeChannel = channels.find((channel) => channelSelectionKey(channel) === selectedChannel) ?? channels[0];

  const channelConvos = channels.filter((c) => c.conversationType === "CHANNEL");
  const dmConvos = channels.filter((c) => c.conversationType === "DM");

  return (
    <div
      className="flex h-[min(760px,80vh)] overflow-hidden rounded-2xl border lg:h-full lg:rounded-none lg:border-0"
      style={{ borderColor: "var(--line-strong)" }}
    >
      <div className="contents lg:hidden">
        <ConversationSidebar
          channelConvos={channelConvos}
          dmConvos={dmConvos}
          activeChannelKey={channelSelectionKey(activeChannel)}
          onSelect={setSelectedChannel}
        />
      </div>
      <MessagePanel
        key={channelSelectionKey(activeChannel)}
        agentId={agent.id}
        agentName={agent.name}
        channel={activeChannel}
        // Email can't be shared: quoted replies and signatures would name people.
        canShare={canAgent(agent, "agent.conversation.share") && activeChannel.platformKey !== "email"}
      />
    </div>
  );
}

/**
 * The Agent's conversation channels for the navigation panel. The selection lives in
 * the URL, so it stays in step with the message panel beside it.
 */
export function ConversationChannelList({ agentId }: { agentId: string }) {
  const { channels, isLoading } = useConversationChannels(agentId);
  const [selectedChannel, setSelectedChannel] = useSelectedChannel();

  // Rows the shape of the list, so the panel keeps its form while the channels arrive
  // instead of emptying and then filling.
  if (isLoading) {
    return (
      <div className="flex flex-col gap-1.5 px-2.5 pt-4" aria-busy="true" aria-label="Loading conversations">
        {[0, 1, 2].map((row) => (
          <div key={row} className="py-1.5">
            <Skeleton className="h-3.5 w-3/4" />
            <Skeleton className="mt-1.5 h-3 w-1/2" />
          </div>
        ))}
      </div>
    );
  }
  if (channels.length === 0) {
    return (
      <p className="m-0 px-2.5 py-3 text-[0.8125rem]" style={{ color: "var(--ink-3)" }}>
        No conversations yet.
      </p>
    );
  }

  // The message panel opens the first channel when none is chosen; mark that one.
  const activeKey = channels.some((channel) => channelSelectionKey(channel) === selectedChannel)
    ? selectedChannel
    : channelSelectionKey(channels[0]);
  const groups = [
    { label: "Channels", items: channels.filter((c) => c.conversationType === "CHANNEL") },
    { label: "Direct messages", items: channels.filter((c) => c.conversationType === "DM") },
  ].filter((group) => group.items.length > 0);

  return (
    <div className="flex flex-col">
      {groups.map((group) => (
        <div key={group.label}>
          <div
            className="px-2.5 pb-1 pt-3.5 text-[10.5px] font-semibold uppercase tracking-[0.09em]"
            style={{ color: "var(--ink-4)" }}
          >
            {group.label}
          </div>
          {group.items.map((channel) => {
            const key = channelSelectionKey(channel);
            const active = key === activeKey;
            return (
              <button
                key={key}
                type="button"
                aria-current={active ? "true" : undefined}
                onClick={() => setSelectedChannel(key)}
                className={`w-full rounded-lg px-2.5 py-2 text-left ${active ? "" : "af-hover-bg"}`}
                style={{ background: active ? "var(--bg-soft)" : undefined }}
              >
                <span
                  className="block truncate text-[13.5px]"
                  style={{ color: "var(--ink)", fontWeight: active ? 600 : 500 }}
                >
                  {channelLabel(channel)}
                </span>
                <span className="block truncate text-[12px]" style={{ color: "var(--ink-4)" }}>
                  {channel.connectionName}
                </span>
              </button>
            );
          })}
        </div>
      ))}
    </div>
  );
}

function ConversationSidebar({
  channelConvos,
  dmConvos,
  activeChannelKey,
  onSelect,
}: {
  channelConvos: ConversationChannel[];
  dmConvos: ConversationChannel[];
  activeChannelKey: string;
  onSelect: (id: string) => void;
}) {
  function SidebarItem({ ch }: { ch: ConversationChannel }) {
    const selectionKey = channelSelectionKey(ch);
    const active = selectionKey === activeChannelKey;
    return (
      <button
        key={ch.channelId}
        onClick={() => onSelect(selectionKey)}
        className="w-full text-left px-4 py-2 text-[0.844rem] font-medium transition-colors"
        style={{
          color: active ? "var(--ink)" : "var(--ink-3)",
          background: active ? "var(--bg)" : "transparent",
          borderLeft: active ? "2px solid var(--accent, #4f46e5)" : "2px solid transparent",
        }}
      >
        <span className="block">{channelLabel(ch)}</span>
        <span className="block truncate text-[0.7rem] font-normal" style={{ color: "var(--ink-4)" }}>
          {ch.connectionName}
        </span>
      </button>
    );
  }

  return (
    <div
      className="w-44 flex-shrink-0 flex flex-col overflow-y-auto"
      style={{ borderRight: "1px solid var(--line-strong)", background: "var(--bg-soft)" }}
    >
      {channelConvos.length > 0 && (
        <>
          <div
            className="px-4 py-3 text-[0.75rem] uppercase tracking-[0.08em] font-semibold"
            style={{ color: "var(--ink-3)" }}
          >
            Channels
          </div>
          {channelConvos.map((ch) => (
            <SidebarItem key={channelSelectionKey(ch)} ch={ch} />
          ))}
        </>
      )}
      {dmConvos.length > 0 && (
        <>
          <div
            className="px-4 py-3 text-[0.75rem] uppercase tracking-[0.08em] font-semibold"
            style={{ color: "var(--ink-3)", marginTop: channelConvos.length > 0 ? "0.25rem" : 0 }}
          >
            Direct Messages
          </div>
          {dmConvos.map((ch) => (
            <SidebarItem key={channelSelectionKey(ch)} ch={ch} />
          ))}
        </>
      )}
    </div>
  );
}

function toIso(localDatetimeValue: string): string {
  if (!localDatetimeValue) return "";
  const d = new Date(localDatetimeValue);
  if (Number.isNaN(d.getTime())) return "";
  return d.toISOString();
}

function MessagePanel({
  agentId,
  agentName,
  channel,
  canShare,
}: {
  agentId: string;
  agentName: string;
  channel: ConversationChannel;
  /** Sharing publishes other people's messages, so only the Agent's Owners may. */
  canShare: boolean;
}) {
  const [sharing, setSharing] = useState<ShareSource | null>(null);
  const directMessage = channel.conversationType === "DM";
  const [fromDate, setFromDate] = useState("");
  const [toDate, setToDate] = useState("");
  const filters = useMemo(() => ({ fromDate: toIso(fromDate), toDate: toIso(toDate) }), [fromDate, toDate]);

  const { data, fetchNextPage, hasNextPage, isFetchingNextPage, isLoading, error } = useChannelMessages(
    agentId,
    channel,
    filters,
  );

  const allThreads: ConversationThread[] = useMemo(() => {
    if (!data) return [];
    const oldestFirst = [...data.pages].reverse();
    return oldestFirst.flatMap((p) => p.threads);
  }, [data]);

  const scrollRef = useRef<HTMLDivElement | null>(null);
  const initialScrolledRef = useRef(false);
  const preservedScrollHeightRef = useRef<number | null>(null);

  useLayoutEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    if (preservedScrollHeightRef.current !== null) {
      el.scrollTop = el.scrollHeight - preservedScrollHeightRef.current;
      preservedScrollHeightRef.current = null;
      return;
    }
    if (!initialScrolledRef.current && allThreads.length > 0) {
      el.scrollTop = el.scrollHeight;
      initialScrolledRef.current = true;
    }
  }, [allThreads.length]);

  function loadEarlier() {
    const el = scrollRef.current;
    if (el) preservedScrollHeightRef.current = el.scrollHeight;
    fetchNextPage();
  }

  return (
    <div className="flex-1 flex flex-col overflow-hidden" style={{ background: "var(--bg)" }}>
      <div
        className="px-5 py-3 flex items-center gap-3 flex-wrap"
        style={{ borderBottom: "1px solid var(--line-strong)" }}
      >
        <div className="text-[0.75rem] uppercase tracking-[0.08em] font-semibold" style={{ color: "var(--ink-3)" }}>
          {channelLabel(channel)}
        </div>
        {canShare && allThreads.length > 0 && (
          <button
            type="button"
            className="af-btn af-btn-sm"
            onClick={() =>
              setSharing({ kind: "CONVERSATION", connectionId: channel.connectionId, channelId: channel.channelId })
            }
          >
            <Share2 size={13} aria-hidden /> {directMessage ? "Share direct message" : "Share channel"}
          </button>
        )}
        <div className="flex items-center gap-2 ml-auto">
          <label htmlFor="conversations-from" className="text-[0.75rem]" style={{ color: "var(--ink-3)" }}>
            From
          </label>
          <input
            id="conversations-from"
            type="datetime-local"
            className="af-input"
            style={{ width: "13rem" }}
            value={fromDate}
            onChange={(e) => setFromDate(e.target.value)}
          />
          <label htmlFor="conversations-to" className="text-[0.75rem]" style={{ color: "var(--ink-3)" }}>
            To
          </label>
          <input
            id="conversations-to"
            type="datetime-local"
            className="af-input"
            style={{ width: "13rem" }}
            value={toDate}
            onChange={(e) => setToDate(e.target.value)}
          />
        </div>
      </div>
      <div ref={scrollRef} className="flex-1 overflow-y-auto px-5 py-4 flex flex-col gap-1" style={{ minHeight: 0 }}>
        {hasNextPage && (
          <div className="flex justify-center py-2">
            <button
              onClick={loadEarlier}
              disabled={isFetchingNextPage}
              className="text-[0.75rem] px-4 py-1.5 rounded-lg transition-colors"
              style={{
                color: "var(--ink)",
                border: "1px solid var(--line-strong)",
                background: "var(--bg-soft)",
                opacity: isFetchingNextPage ? 0.6 : 1,
                cursor: isFetchingNextPage ? "default" : "pointer",
              }}
            >
              {isFetchingNextPage ? "Fetching…" : "Load earlier conversations"}
            </button>
          </div>
        )}
        {!hasNextPage && allThreads.length > 0 && (
          <div className="text-center text-[0.7rem] py-2" style={{ color: "var(--ink-3)" }}>
            Beginning of conversation
          </div>
        )}
        {error && (
          <div className="text-center text-[0.844rem] py-4" style={{ color: "var(--ink-3)" }}>
            Failed to load messages
          </div>
        )}
        {isLoading && !data && (
          <div className="flex flex-col gap-2 py-2">
            {[0, 1, 2, 3].map((i) => (
              <div key={i} className="h-4 rounded animate-pulse" style={{ background: "var(--bg-soft)" }} />
            ))}
          </div>
        )}
        {!isLoading && allThreads.length === 0 && (
          <div className="text-center text-[0.844rem] py-12" style={{ color: "var(--ink-3)" }}>
            No messages in this range.
          </div>
        )}
        {allThreads.map((thread) => (
          <div key={thread.root.id}>
            {thread.replies.length === 0 && <MessageRow message={thread.root} agentName={agentName} />}
            {thread.replies.length > 0 && (
              <ThreadBlock
                root={thread.root}
                messages={thread.replies}
                agentName={agentName}
                onShare={
                  canShare
                    ? () =>
                        setSharing({
                          kind: "CONVERSATION",
                          connectionId: channel.connectionId,
                          channelId: channel.channelId,
                          threadRootId: thread.root.id,
                        })
                    : undefined
                }
              />
            )}
          </div>
        ))}
      </div>
      {sharing && (
        <ShareThreadDialog
          agentId={agentId}
          agentName={agentName}
          source={sharing}
          directMessage={directMessage}
          // Only the Agent's Owners share from Conversations, and they see all its shares.
          seesAgentShares
          open
          onOpenChange={(open) => !open && setSharing(null)}
        />
      )}
    </div>
  );
}

function MessageRow({ message, agentName }: { message: ConversationMessage; agentName: string }) {
  const isIn = message.direction === "INBOUND";
  const time = new Date(message.occurredAt).toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
  });
  const senderLabel = isIn ? message.senderName || message.senderId : agentName;

  return (
    <div className="flex items-start gap-3 py-1.5 px-2 rounded-lg" style={{ background: "transparent" }}>
      <span
        className="text-[0.7rem] mt-0.5 w-[3.5rem] flex-shrink-0 tabular-nums"
        style={{ color: "var(--ink-4, var(--ink-3))" }}
      >
        {time}
      </span>
      {senderLabel && (
        <span
          className="inline-flex items-center px-1.5 py-0.5 rounded text-[0.65rem] font-semibold tracking-wide flex-shrink-0 mt-0.5"
          style={{
            background: isIn ? "rgba(167,139,250,0.35)" : "rgba(74,222,128,0.35)",
            color: "#000",
          }}
        >
          {senderLabel}
        </span>
      )}
      <span
        className="text-[0.875rem] leading-relaxed"
        style={{ color: "var(--ink)", whiteSpace: "pre-wrap", wordBreak: "break-word" }}
      >
        {message.content}
      </span>
    </div>
  );
}

function ThreadBlock({
  root,
  messages,
  agentName,
  onShare,
}: {
  /** The message that starts the thread; it stays in view when the thread is folded. */
  root: ConversationMessage;
  messages: ConversationMessage[];
  agentName: string;
  /** Shares the thread, root included; absent for anyone who may not share. */
  onShare?: () => void;
}) {
  const [expanded, setExpanded] = useState(true);
  return (
    <div className="mt-1 mb-1 rounded-lg overflow-hidden" style={{ border: "1px solid var(--line-strong)" }}>
      <div className="flex items-center gap-2 pr-2" style={{ background: "var(--bg-soft)" }}>
        <button onClick={() => setExpanded((e) => !e)} className="flex flex-1 items-center gap-2 px-3 py-2 text-left">
          <span className="text-[0.7rem]" style={{ color: "var(--ink-3)" }}>
            {expanded ? "▾" : "▸"}
          </span>
          <span className="text-[0.75rem] font-medium" style={{ color: "var(--ink-3)" }}>
            Thread · {messages.length + 1} messages
          </span>
        </button>
        {onShare && (
          <button type="button" className="af-btn af-btn-sm" onClick={onShare}>
            <Share2 size={13} aria-hidden /> Share thread
          </button>
        )}
      </div>
      <div className="px-2 py-1 flex flex-col gap-0.5" style={{ background: "var(--bg)" }}>
        <MessageRow message={root} agentName={agentName} />
        {expanded && messages.map((msg) => <MessageRow key={msg.id} message={msg} agentName={agentName} />)}
      </div>
    </div>
  );
}

function ConversationsSkeleton() {
  return (
    <div
      className="flex rounded-2xl overflow-hidden animate-pulse"
      style={{ border: "1px solid var(--line-strong)", minHeight: 620 }}
    >
      <div
        className="w-44 flex-shrink-0"
        style={{ background: "var(--bg-soft)", borderRight: "1px solid var(--line-strong)" }}
      />
      <div className="flex-1 px-5 py-4 flex flex-col gap-3">
        {[...Array(5)].map((_, i) => (
          <div key={i} className="flex gap-3 items-start">
            <div className="h-4 w-10 rounded" style={{ background: "var(--bg-soft)" }} />
            <div className="h-4 w-8 rounded" style={{ background: "var(--bg-soft)" }} />
            <div className="h-4 rounded flex-1" style={{ background: "var(--bg-soft)", maxWidth: `${40 + i * 10}%` }} />
          </div>
        ))}
      </div>
    </div>
  );
}
