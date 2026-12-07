"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Archive,
  ChevronDown,
  ChevronRight,
  Maximize2,
  MoreHorizontal,
  Minimize2,
  Pencil,
  Plus,
  Share2,
} from "lucide-react";
import { useQueryState, parseAsString } from "nuqs";
import {
  AssistantRuntimeProvider,
  useExternalStoreRuntime,
  useAuiState,
  type ThreadMessageLike,
} from "@assistant-ui/react";

import { Thread, UserMessage } from "@/components/assistant-ui/elements/thread.aui";
import { Badge } from "@/components/badge";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { cn } from "@/lib/utils";
import { ShareThreadDialog } from "@/features/shared-transcripts/components/share-thread-dialog";
import { TierLockedNote } from "@/features/tiers/components/tier-locked-note";
import { useTierEntitlements } from "@/features/tiers/hooks/use-tier-entitlements";
import { workflowLinksIn } from "@/features/workflows/chat-links";
import {
  WORKFLOW_LINK_DATA_PART,
  WorkflowChatCardRenderer,
} from "@/features/workflows/components/workflow-chat-cards";

import type { Agent, WebChatMessage } from "../schemas";
import { MAIN_THREAD_ID, useWebChat } from "../hooks/use-web-chat";
import { useArchivedWebChatThreads, useWebChatThreads } from "../hooks/use-web-chat-threads";
import { canAgent } from "../utils";
import { AgentAvatar } from "./agent-avatar";
import { APPROVAL_DATA_PART, WebChatApprovalRenderer } from "./web-chat-approval";

interface ChatTabProps {
  agent: Agent;
  isAgentWorking: boolean;
}

const WEB_CHAT_FAILURE_PREFIX = "⚠️ I couldn't process that message.";
const WEB_CHAT_FAILURE_FALLBACK = "The failure is recorded in this Connection's diagnostics.";

/** Each workflow or run page the Agent's message links to becomes a card under it. */
function convertMessageIn(organizationId: string) {
  return (message: WebChatMessage): ThreadMessageLike => convertMessage(message, organizationId);
}

function convertMessage(message: WebChatMessage, organizationId: string): ThreadMessageLike {
  const failureMessage = ["DEAD_LETTERED", "UNAVAILABLE"].includes(message.deliveryStatus)
    ? message.errorMessage || WEB_CHAT_FAILURE_FALLBACK
    : null;
  const assistant = message.direction === "OUTBOUND";
  const cards = assistant ? workflowLinksIn(message.content, organizationId) : [];
  return {
    id: message.id,
    role: assistant ? "assistant" : "user",
    content: [
      { type: "text", text: message.content },
      ...cards.map((link) => ({ type: "data" as const, name: WORKFLOW_LINK_DATA_PART, data: link })),
      ...(message.approval
        ? [{ type: "data" as const, name: APPROVAL_DATA_PART, data: message.approval }]
        : []),
    ],
    createdAt: new Date(message.occurredAt),
    ...(failureMessage
      ? { metadata: { custom: { webChatErrorMessage: failureMessage } } }
      : {}),
  };
}

const WebChatUserMessage = () => {
  const errorMessage = useAuiState((state) => {
    const value = state.message.metadata.custom?.webChatErrorMessage;
    return typeof value === "string" ? value : null;
  });

  return <UserMessage afterParts={errorMessage ? (
    <div
      role="alert"
      className="border-destructive/30 bg-destructive/10 text-destructive mt-2 rounded-lg border px-3 py-2 text-left text-xs leading-relaxed"
    >
      {WEB_CHAT_FAILURE_PREFIX} {errorMessage}
    </div>
  ) : null} />;
};

interface ChatThreadProps {
  agentName: string;
  organizationId: string;
  messages: WebChatMessage[];
  isAgentWorking: boolean;
  isAwaitingReply: boolean;
  canAnswerApprovals: boolean;
  /** False when the organization's tier leaves out Web Chat; approvals can still be answered. */
  canSend: boolean;
  sendMessage: (text: string, approvalId?: string) => Promise<void>;
  stopGeneration: () => Promise<void>;
  hasEarlierMessages: boolean;
  isLoadingEarlierMessages: boolean;
  loadEarlierMessages: () => Promise<void>;
}

function ChatThread({
  agentName,
  organizationId,
  messages,
  isAgentWorking,
  isAwaitingReply,
  canAnswerApprovals,
  canSend,
  sendMessage,
  stopGeneration,
  hasEarlierMessages,
  isLoadingEarlierMessages,
  loadEarlierMessages,
}: ChatThreadProps) {
  const answerApproval = useCallback(
    async (choice: string, approvalId: string) => {
      await sendMessage(choice, approvalId);
    },
    [sendMessage],
  );
  const runtime = useExternalStoreRuntime<WebChatMessage>({
    messages,
    isDisabled: !isAgentWorking || !canSend,
    isRunning: isAgentWorking && isAwaitingReply,
    convertMessage: useMemo(() => convertMessageIn(organizationId), [organizationId]),
    onNew: async (message) => {
      const part = message.content.find((candidate) => candidate.type === "text");
      if (!part || part.type !== "text") return;
      await sendMessage(part.text);
    },
    onCancel: async () => {
      await stopGeneration();
    },
  });

  return (
    <AssistantRuntimeProvider runtime={runtime}>
      <WebChatApprovalRenderer
        canAnswer={canAnswerApprovals}
        disabled={!isAgentWorking}
        onAnswer={answerApproval}
      />
      <WorkflowChatCardRenderer organizationId={organizationId} />
      <Thread
        components={{ UserMessage: WebChatUserMessage }}
        workingMessage={`${agentName} is working`}
        beforeMessages={
          hasEarlierMessages ? (
            <div className="mb-6 flex justify-center">
              <button
                type="button"
                className="af-btn af-btn-ghost af-btn-sm"
                disabled={isLoadingEarlierMessages}
                onClick={() => void loadEarlierMessages()}
              >
                {isLoadingEarlierMessages ? "Loading earlier messages…" : "Load earlier messages"}
              </button>
            </div>
          ) : null
        }
      />
    </AssistantRuntimeProvider>
  );
}

function fallbackTitle(threadId: string) {
  return threadId === MAIN_THREAD_ID ? "Main chat" : "New chat";
}

interface SidebarThread {
  threadId: string;
  title: string;
  lastContent: string | null;
}

interface ThreadListItemProps {
  thread: SidebarThread;
  active: boolean;
  onSelect: () => void;
  onRename: (title: string) => void;
  onArchive: () => void;
}

function ThreadListItem({ thread, active, onSelect, onRename, onArchive }: ThreadListItemProps) {
  const [isEditing, setIsEditing] = useState(false);
  const [draft, setDraft] = useState(thread.title);
  const [confirmArchiveOpen, setConfirmArchiveOpen] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  function startEditing() {
    setDraft(thread.title);
    setIsEditing(true);
  }

  function commitEdit() {
    const trimmed = draft.trim();
    setIsEditing(false);
    if (trimmed && trimmed !== thread.title) onRename(trimmed);
  }

  if (isEditing) {
    return (
      <input
        ref={inputRef}
        autoFocus
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={commitEdit}
        onKeyDown={(e) => {
          if (e.key === "Enter") {
            e.preventDefault();
            commitEdit();
          } else if (e.key === "Escape") {
            setIsEditing(false);
          }
        }}
        className="w-full rounded-lg px-2.5 py-2 mb-0.5 text-[0.8125rem] font-medium outline-none"
        style={{ background: "var(--bg-soft)", color: "var(--ink)", border: "1px solid var(--line)" }}
      />
    );
  }

  return (
    <div
      className="group relative w-full rounded-lg mb-0.5"
      style={{ background: active ? "var(--bg-soft)" : "transparent" }}
    >
      <button
        onClick={onSelect}
        className="w-full rounded-lg px-2.5 py-2 pr-8 text-left"
        style={{ color: active ? "var(--ink)" : "var(--ink-3)" }}
      >
        <div className="text-[0.8125rem] font-medium truncate">{thread.title}</div>
        {thread.lastContent && (
          <div className="text-[0.75rem] truncate" style={{ color: "var(--ink-3)" }}>
            {thread.lastContent}
          </div>
        )}
      </button>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <button
            className="absolute right-1 top-1/2 -translate-y-1/2 rounded-md p-1 opacity-0 group-hover:opacity-100 data-[state=open]:opacity-100"
            style={{ color: "var(--ink-3)" }}
            aria-label="Thread options"
            onClick={(e) => e.stopPropagation()}
          >
            <MoreHorizontal size={14} />
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start">
          <DropdownMenuItem onSelect={startEditing}>
            <Pencil size={14} /> Rename
          </DropdownMenuItem>
          <DropdownMenuItem variant="destructive" onSelect={() => setConfirmArchiveOpen(true)}>
            <Archive size={14} /> Archive
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      <AlertDialog open={confirmArchiveOpen} onOpenChange={setConfirmArchiveOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Archive &ldquo;{thread.title}&rdquo;?</AlertDialogTitle>
            <AlertDialogDescription>
              It&rsquo;ll move to Archived at the bottom of this list. The conversation is
              kept, and you can restore it from there.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction variant="destructive" onClick={onArchive}>
              Archive
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}

function ArchivedThreadList({ agentId }: { agentId: string }) {
  const {
    archivedThreads,
    isLoading,
    hasMoreArchived,
    isLoadingMoreArchived,
    loadMoreArchived,
    restoreThread,
    restoringThreadId,
  } = useArchivedWebChatThreads(agentId, true);

  if (isLoading) {
    return (
      <div className="px-2.5 py-2 text-[0.75rem]" style={{ color: "var(--ink-3)" }}>
        Loading…
      </div>
    );
  }
  if (archivedThreads.length === 0) {
    return (
      <div className="px-2.5 py-2 text-[0.75rem]" style={{ color: "var(--ink-3)" }}>
        No archived chats
      </div>
    );
  }
  return (
    <>
      {archivedThreads.map((t) => (
        <div key={t.threadId} className="flex items-center gap-1 rounded-lg px-2.5 py-1.5 mb-0.5">
          <div className="min-w-0 flex-1" style={{ color: "var(--ink-3)" }}>
            <div className="text-[0.8125rem] font-medium truncate">{t.title}</div>
            {t.lastContent && <div className="text-[0.75rem] truncate">{t.lastContent}</div>}
          </div>
          <button
            type="button"
            className="af-btn af-btn-ghost af-btn-sm flex-shrink-0"
            aria-label={`Restore ${t.title}`}
            disabled={restoringThreadId === t.threadId}
            onClick={() => void restoreThread(t.threadId)}
          >
            Restore
          </button>
        </div>
      ))}
      {hasMoreArchived && (
        <button
          type="button"
          className="af-btn af-btn-ghost af-btn-sm mt-1 w-full"
          disabled={isLoadingMoreArchived}
          onClick={() => void loadMoreArchived()}
        >
          {isLoadingMoreArchived ? "Loading…" : "Show more archived"}
        </button>
      )}
    </>
  );
}

function useChatThreadId() {
  return useQueryState(
    "thread",
    parseAsString.withDefault(MAIN_THREAD_ID).withOptions({ history: "replace" }),
  );
}

/**
 * The Agent's Web Chat threads with a New chat button. The selected thread lives in
 * the URL, so this list and the chat beside it stay in step wherever each is mounted.
 */
export function ChatThreadList({ agentId }: { agentId: string }) {
  const [threadId, setThreadId] = useChatThreadId();
  const {
    threads,
    renameThread,
    deleteThread,
    hasMoreThreads,
    isLoadingMoreThreads,
    loadMoreThreads,
  } = useWebChatThreads(agentId, true);
  const [showArchived, setShowArchived] = useState(false);

  function startNewChat() {
    void setThreadId(crypto.randomUUID());
  }

  // `threads` is already most-recent-first. A brand-new thread (no messages
  // sent yet) isn't in that list, so it goes first — it's the newest one, by
  // definition more recent than anything with a message already in it. Main
  // chat still always appears (even with zero messages, for discoverability
  // of the default thread), but only pinned to the end if nothing else put
  // it earlier.
  const sidebarThreads = useMemo<SidebarThread[]>(() => {
    const known = new Map(threads.map((t) => [t.threadId, t]));
    const ids = [...threads.map((t) => t.threadId)];
    if (!known.has(threadId)) ids.unshift(threadId);
    if (!known.has(MAIN_THREAD_ID) && threadId !== MAIN_THREAD_ID) ids.push(MAIN_THREAD_ID);
    return ids.map((id) => {
      const meta = known.get(id);
      return {
        threadId: id,
        title: meta?.title ?? fallbackTitle(id),
        lastContent: meta?.lastContent ?? null,
      };
    });
  }, [threads, threadId]);

  function handleArchive(archivedId: string) {
    void deleteThread(archivedId).then(() => {
      if (archivedId === threadId) void setThreadId(MAIN_THREAD_ID);
    });
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="p-2.5">
        <button
          className="af-btn af-btn-sm w-full flex items-center justify-center gap-1.5"
          onClick={startNewChat}
        >
          <Plus size={14} /> New chat
        </button>
      </div>
      <div className="flex-1 overflow-y-auto px-1.5 pb-2">
        <div
          className="px-2 pt-1 pb-1.5 text-[0.6875rem] font-semibold uppercase tracking-[0.06em]"
          style={{ color: "var(--ink-3)" }}
        >
          Threads
        </div>
        {sidebarThreads.map((t) => (
          <ThreadListItem
            key={t.threadId}
            thread={t}
            active={t.threadId === threadId}
            onSelect={() => void setThreadId(t.threadId)}
            onRename={(title) => void renameThread(t.threadId, title)}
            onArchive={() => handleArchive(t.threadId)}
          />
        ))}
        {hasMoreThreads && (
          <button
            type="button"
            className="af-btn af-btn-ghost af-btn-sm mt-1 w-full"
            disabled={isLoadingMoreThreads}
            onClick={() => void loadMoreThreads()}
          >
            {isLoadingMoreThreads ? "Loading…" : "Show more"}
          </button>
        )}
        <button
          type="button"
          className="mt-3 flex w-full items-center gap-1 px-2 pt-1 pb-1.5 text-[0.6875rem] font-semibold uppercase tracking-[0.06em]"
          style={{ color: "var(--ink-3)" }}
          aria-expanded={showArchived}
          onClick={() => setShowArchived((open) => !open)}
        >
          {showArchived ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
          Archived
        </button>
        {showArchived && <ArchivedThreadList agentId={agentId} />}
      </div>
    </div>
  );
}

export function ChatTab({ agent, isAgentWorking }: ChatTabProps) {
  const [threadId] = useChatThreadId();

  const {
    messages,
    sendMessage,
    stopGeneration,
    isAwaitingReply,
    streamStatus,
    hasEarlierMessages,
    isLoadingEarlierMessages,
    loadEarlierMessages,
  } = useWebChat(agent.id, threadId, true);
  useWebChatThreads(agent.id, true, { live: true });

  const [isMaximized, setIsMaximized] = useState(false);

  useEffect(() => {
    if (!isMaximized) return;
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") setIsMaximized(false);
    }
    document.body.style.overflow = "hidden";
    window.addEventListener("keydown", onKeyDown);
    return () => {
      document.body.style.overflow = "";
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [isMaximized]);

  const isLive = streamStatus === "streaming";
  const { tier, allowsPlatform } = useTierEntitlements();
  const canSend = allowsPlatform("web");
  const [isShareOpen, setIsShareOpen] = useState(false);
  const canShare = agent.allowedActions.includes("agent.update") && messages.length > 0;

  return (
      <div
        className={cn(
          "flex overflow-hidden",
          // Below the breakpoint a framed panel with its own thread list; on desktop the
          // page's whole height, with the threads in the navigation panel beside it.
          isMaximized
            ? "fixed inset-4 z-50 rounded-2xl shadow-2xl"
            : "h-[min(760px,80vh)] rounded-2xl border",
          "lg:static lg:inset-auto lg:z-auto lg:h-full lg:rounded-none lg:border-0 lg:shadow-none",
        )}
        style={{ borderColor: "var(--line)", background: "var(--bg)" }}
      >
        <div
          className="flex w-56 flex-shrink-0 flex-col lg:hidden"
          style={{ borderRight: "1px solid var(--line)" }}
        >
          <ChatThreadList agentId={agent.id} />
        </div>

        <div className="flex flex-1 flex-col overflow-hidden">
          <div
            className="flex items-center justify-between px-4 py-3 flex-shrink-0"
            style={{ borderBottom: "1px solid var(--line)" }}
          >
            <div className="flex items-center gap-2.5 min-w-0">
              <AgentAvatar agent={agent} size="sm" />
              <div className="min-w-0">
                <div className="flex items-center gap-2 leading-tight">
                  <span className="text-[0.875rem] font-medium" style={{ color: "var(--ink)" }}>
                    Chat with {agent.name}
                  </span>
                  <Badge variant="warn" title="Web Chat is under active development and may change or break without notice.">
                    Experimental
                  </Badge>
                </div>
                <div className="text-[0.75rem]" style={{ color: "var(--ink-3)" }}>
                  Try the agent here before connecting a messaging platform.
                </div>
              </div>
            </div>
            <div className="flex items-center gap-2 flex-shrink-0">
              <span
                className="flex items-center gap-1.5 text-[0.75rem] font-medium"
                style={{ color: isLive ? "var(--ok, #16a34a)" : "var(--ink-3)" }}
                title="Whether this panel is receiving new messages in real time — independent of whether the Agent itself is running or reachable."
              >
                <span
                  className="h-1.5 w-1.5 rounded-full"
                  style={{ background: isLive ? "var(--ok, #16a34a)" : "var(--ink-3)" }}
                />
                {isLive
                  ? "Live updates"
                  : streamStatus === "connecting"
                    ? "Connecting…"
                    : "Updates paused"}
              </span>
              {canShare && (
                <button
                  type="button"
                  className="af-btn af-btn-ghost af-btn-sm flex items-center gap-1.5"
                  onClick={() => setIsShareOpen(true)}
                >
                  <Share2 size={14} /> Share chat
                </button>
              )}
              {/* Wrapped: .af-btn sets its own display, which would win over lg:hidden. */}
              <span className="lg:hidden">
                <button
                  type="button"
                  className="af-btn af-btn-ghost af-btn-icon"
                  onClick={() => setIsMaximized((v) => !v)}
                  aria-label={isMaximized ? "Restore" : "Maximize"}
                >
                  {isMaximized ? <Minimize2 size={14} /> : <Maximize2 size={14} />}
                </button>
              </span>
            </div>
          </div>

          {!canSend && (
            <div className="px-4 py-2" style={{ borderBottom: "1px solid var(--line)" }}>
              <TierLockedNote tierName={tier?.name} what="Web Chat" />
            </div>
          )}
          <div className="flex-1 overflow-hidden">
            <ChatThread
              key={threadId}
              agentName={agent.name}
              organizationId={agent.organizationId}
              messages={messages}
              isAgentWorking={isAgentWorking}
              isAwaitingReply={isAwaitingReply}
              canAnswerApprovals={agent.allowedActions.includes("agent.update")}
              canSend={canSend}
              sendMessage={sendMessage}
              stopGeneration={stopGeneration}
              hasEarlierMessages={hasEarlierMessages}
              isLoadingEarlierMessages={isLoadingEarlierMessages}
              loadEarlierMessages={loadEarlierMessages}
            />
          </div>
        </div>
        <ShareThreadDialog
          agentId={agent.id}
          agentName={agent.name}
          source={{ kind: "WEB_CHAT_THREAD", threadId }}
          seesAgentShares={canAgent(agent, "agent.conversation.share")}
          open={isShareOpen}
          onOpenChange={setIsShareOpen}
        />
      </div>
  );
}
