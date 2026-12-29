import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import {
  Archive,
  ChevronDown,
  ChevronRight,
  Maximize2,
  MessagesSquare,
  MoreHorizontal,
  Minimize2,
  Pencil,
  Plus,
  Share2,
} from "lucide-react";
import { useLocation, useNavigate } from "@tanstack/react-router";
import {
  AssistantRuntimeProvider,
  useExternalStoreRuntime,
  useAuiState,
  type ThreadMessageLike,
} from "@assistant-ui/react";

import { Thread, UserMessage } from "@/components/assistant-ui/elements/thread.aui";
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
import { Sheet, SheetContent, SheetHeader, SheetTitle, SheetTrigger } from "@/components/ui/sheet";
import { cn } from "@/lib/utils";
import { ShareThreadDialog } from "@/features/shared-transcripts/components/share-thread-dialog";
import { TierLockedNote } from "@/features/tiers/components/tier-locked-note";
import { useTierEntitlements } from "@/features/tiers/hooks/use-tier-entitlements";
import { connectionLinksIn, withoutConnectionLinkLines } from "@/features/custom-api/chat-links";
import {
  CONNECTION_LINK_DATA_PART,
  ConnectionLinkChatCardRenderer,
} from "@/features/custom-api/components/connection-link-chat-card";
import { proposalLinkKey, repeatedProposalLinks, workflowLinksIn } from "@/features/workflows/chat-links";
import { WORKFLOW_LINK_DATA_PART, WorkflowChatCardRenderer } from "@/features/workflows/components/workflow-chat-cards";

import type { Agent, WebChatAttachment, WebChatMessage } from "../schemas";
import { useTypedText } from "../hooks/use-typed-text";
import { MAIN_THREAD_ID, useWebChat } from "../hooks/use-web-chat";
import { useArchivedWebChatThreads, useWebChatThread, useWebChatThreads } from "../hooks/use-web-chat-threads";
import { canAgent } from "../utils";
import { AgentAvatar } from "./agent-avatar";
import { APPROVAL_DATA_PART, WebChatApprovalRenderer } from "./web-chat-approval";
import { useWebChatAttachments, WebChatComposerAttachment, WebChatMessageAttachments } from "./web-chat-attachments";
import { type WebChatPrompt, WebChatPromptNavigator } from "./web-chat-prompt-navigator";

interface ChatTabProps {
  agent: Agent;
  isAgentWorking: boolean;
}

const WEB_CHAT_FAILURE_PREFIX = "⚠️ I couldn't process that message.";
const WEB_CHAT_FAILURE_FALLBACK = "The failure is recorded in this Connection's diagnostics.";
const PROMPT_PREVIEW_LENGTH = 140;

const WebChatAgentIdContext = createContext("");

/**
 * Each workflow or run page, and each of this Agent's connection pages, that the Agent's message
 * links to becomes a card under it. A connection link on a line of its own is left out of the
 * text, since its card stands in for it. The proposal links in `repeatedProposals` stay plain links.
 */
function convertMessageIn(organizationId: string, agentId: string, repeatedProposals: ReadonlySet<string>) {
  // The Agent's connection link names this web app's own address; any other host is not the page.
  const host = typeof window === "undefined" ? "" : window.location.host;
  return (message: WebChatMessage): ThreadMessageLike =>
    convertMessage(message, organizationId, agentId, host, repeatedProposals);
}

function convertMessage(
  message: WebChatMessage,
  organizationId: string,
  agentId: string,
  host: string,
  repeatedProposals: ReadonlySet<string>,
): ThreadMessageLike {
  const failureMessage = ["DEAD_LETTERED", "UNAVAILABLE"].includes(message.deliveryStatus)
    ? message.errorMessage || WEB_CHAT_FAILURE_FALLBACK
    : null;
  const assistant = message.direction === "OUTBOUND";
  const cards = assistant
    ? workflowLinksIn(message.content, organizationId).filter(
        (link) => link.kind !== "proposal" || !repeatedProposals.has(proposalLinkKey(message.id, link.id)),
      )
    : [];
  const connectionLinks = assistant && host ? connectionLinksIn(message.content, organizationId, agentId, host) : [];
  return {
    id: message.id,
    role: assistant ? "assistant" : "user",
    content: [
      { type: "text", text: withoutConnectionLinkLines(message.content, connectionLinks) },
      ...cards.map((link) => ({ type: "data" as const, name: WORKFLOW_LINK_DATA_PART, data: link })),
      ...connectionLinks.map((link) => ({ type: "data" as const, name: CONNECTION_LINK_DATA_PART, data: link })),
      ...(message.approval ? [{ type: "data" as const, name: APPROVAL_DATA_PART, data: message.approval }] : []),
    ],
    createdAt: new Date(message.occurredAt),
    metadata: {
      custom: {
        ...(failureMessage ? { webChatErrorMessage: failureMessage } : {}),
        ...(message.attachments.length ? { webChatAttachments: message.attachments } : {}),
      },
    },
  };
}

function liveTurn(messages: WebChatMessage[]): WebChatMessage | undefined {
  return messages.findLast(
    (message) =>
      message.direction === "INBOUND" && message.deliveryStatus === "PROCESSING" && !message.cancelRequestedAt,
  );
}

function withLiveReply(messages: WebChatMessage[]): WebChatMessage[] {
  const writing = liveTurn(messages);
  if (!writing?.liveText) return messages;
  return [
    ...messages,
    {
      ...writing,
      id: `${writing.id}:live`,
      direction: "OUTBOUND",
      content: writing.liveText,
      approval: null,
      errorMessage: null,
      liveText: null,
      liveStatus: null,
      attachments: [],
    },
  ];
}

function promptPreview(message: WebChatMessage) {
  const text =
    message.content.split(/\s+/).filter(Boolean).join(" ") ||
    message.attachments.map((file) => file.filename).join(", ");
  return text.length > PROMPT_PREVIEW_LENGTH ? `${text.slice(0, PROMPT_PREVIEW_LENGTH).trimEnd()}…` : text;
}

function promptsIn(messages: WebChatMessage[]): WebChatPrompt[] {
  return messages
    .filter((message) => message.direction === "INBOUND")
    .map((message) => ({ id: message.id, preview: promptPreview(message) }));
}

const WebChatUserMessage = () => {
  const agentId = useContext(WebChatAgentIdContext);
  const errorMessage = useAuiState((state) => {
    const value = state.message.metadata.custom?.webChatErrorMessage;
    return typeof value === "string" ? value : null;
  });
  const attachments = useAuiState(
    (state) => state.message.metadata.custom?.webChatAttachments as WebChatAttachment[] | undefined,
  );

  return (
    <UserMessage
      afterParts={
        <>
          {attachments?.length ? <WebChatMessageAttachments agentId={agentId} attachments={attachments} /> : null}
          {errorMessage ? (
            <div
              role="alert"
              className="border-destructive/30 bg-destructive/10 text-destructive mt-2 rounded-lg border px-3 py-2 text-left text-xs leading-relaxed"
            >
              {WEB_CHAT_FAILURE_PREFIX} {errorMessage}
            </div>
          ) : null}
        </>
      }
    />
  );
};

interface ChatThreadProps {
  agentId: string;
  agentName: string;
  organizationId: string;
  messages: WebChatMessage[];
  /** What the Agent is doing for the open turn, shown in place of "is working". */
  liveStatus: string | null;
  isAgentWorking: boolean;
  isAwaitingReply: boolean;
  canAnswerApprovals: boolean;
  /** False when the organization's tier leaves out Web Chat; approvals can still be answered. */
  canSend: boolean;
  sendMessage: (text: string, approvalId?: string, attachmentIds?: string[]) => Promise<void>;
  stopGeneration: () => Promise<void>;
  hasEarlierMessages: boolean;
  isLoadingEarlierMessages: boolean;
  loadEarlierMessages: () => Promise<void>;
}

function ChatThread({
  agentId,
  agentName,
  organizationId,
  messages,
  liveStatus,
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
  const attachments = useWebChatAttachments(agentId);
  const threadRef = useRef<HTMLDivElement>(null);
  const prompts = useMemo(() => promptsIn(messages), [messages]);
  // Joined, so the messages are converted again only when a repeated link comes or goes, not on every poll.
  const repeatedProposals = useMemo(
    () =>
      repeatedProposalLinks(
        messages.filter((message) => message.direction === "OUTBOUND"),
        organizationId,
      ).join(" "),
    [messages, organizationId],
  );
  const runtime = useExternalStoreRuntime<WebChatMessage>({
    messages,
    isDisabled: !isAgentWorking || !canSend,
    isRunning: isAgentWorking && isAwaitingReply,
    convertMessage: useMemo(
      () => convertMessageIn(organizationId, agentId, new Set(repeatedProposals.split(" "))),
      [organizationId, agentId, repeatedProposals],
    ),
    onNew: async (message) => {
      const part = message.content.find((candidate) => candidate.type === "text");
      const text = part?.type === "text" ? part.text : "";
      const attachmentIds = await attachments.takeArtifactIds(message.attachments ?? []);
      if (!text && attachmentIds.length === 0) return;
      await sendMessage(text, undefined, attachmentIds);
    },
    adapters: { attachments: canSend ? attachments.adapter : undefined },
    onCancel: async () => {
      await stopGeneration();
    },
  });

  return (
    <WebChatAgentIdContext.Provider value={agentId}>
      <AssistantRuntimeProvider runtime={runtime}>
        <WebChatApprovalRenderer canAnswer={canAnswerApprovals} disabled={!isAgentWorking} onAnswer={answerApproval} />
        <WorkflowChatCardRenderer organizationId={organizationId} />
        <ConnectionLinkChatCardRenderer agentId={agentId} />
        <div ref={threadRef} className="@container relative h-full">
          <Thread
            components={{ UserMessage: WebChatUserMessage, ComposerAttachment: WebChatComposerAttachment }}
            workingMessage={liveStatus ?? `${agentName} is working`}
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
          <WebChatPromptNavigator prompts={prompts} containerRef={threadRef} />
        </div>
      </AssistantRuntimeProvider>
    </WebChatAgentIdContext.Provider>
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
  const shownTitle = useTypedText(thread.title);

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
        <div className="text-[0.8125rem] font-medium truncate">
          {shownTitle === thread.title ? (
            thread.title
          ) : (
            <>
              <span aria-hidden="true">{shownTitle}</span>
              <span className="sr-only">{thread.title}</span>
            </>
          )}
        </div>
        {thread.lastContent && (
          <div className="text-[0.75rem] truncate" style={{ color: "var(--ink-3)" }}>
            {thread.lastContent}
          </div>
        )}
      </button>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <button
            className="absolute right-1 top-1/2 -translate-y-1/2 rounded-md p-1 opacity-0 group-hover:opacity-100 data-[state=open]:opacity-100 pointer-coarse:opacity-100"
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
              It&rsquo;ll move to Archived at the bottom of this list. The conversation is kept, and you can restore it
              from there.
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

interface ArchivedThreadListProps {
  agentId: string;
  openThreadId: string | null;
  onSelect: (threadId: string) => void;
}

function ArchivedThreadList({ agentId, openThreadId, onSelect }: ArchivedThreadListProps) {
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
        <div
          key={t.threadId}
          className="flex items-center gap-1 rounded-lg px-1 py-0.5 mb-0.5"
          style={{ background: t.threadId === openThreadId ? "var(--bg-soft)" : "transparent" }}
        >
          <button
            type="button"
            className="min-w-0 flex-1 rounded-lg px-1.5 py-1 text-left"
            style={{ color: "var(--ink-3)" }}
            onClick={() => onSelect(t.threadId)}
          >
            <div className="text-[0.8125rem] font-medium truncate">{t.title}</div>
            {t.lastContent && <div className="text-[0.75rem] truncate">{t.lastContent}</div>}
          </button>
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

/**
 * The open chat lives in the Agent page's address (`thread`), so the thread list and the
 * chat beside it stay in step wherever each is mounted. Read from the location, not the
 * page's route: the navigation panel shows the list as soon as a navigation to the page
 * starts, before the page itself is on screen.
 */
function useOpenChatThread(agentId: string) {
  const threadParam = useLocation({ select: (location) => location.search.thread }) ?? null;
  const navigate = useNavigate();
  const setThreadId = useCallback(
    (thread: string) => void navigate({ to: ".", search: (prev) => ({ ...prev, thread }), replace: true }),
    [navigate],
  );
  const archived = useArchivedWebChatThreads(agentId, true);
  const main = useWebChatThread(agentId, MAIN_THREAD_ID);
  const open = useWebChatThread(agentId, threadParam ?? MAIN_THREAD_ID);
  const threadId = threadParam ?? (main.isLoading || main.isArchived ? null : MAIN_THREAD_ID);
  return {
    threadId,
    setThreadId,
    archived,
    isArchived: threadId !== null && open.isArchived,
    isOpenKnown: threadId !== null && open.isKnown,
    isMainKnown: !main.isLoading,
    isMainArchived: main.isArchived,
    needsPick: threadParam === null && !main.isLoading && main.isArchived,
  };
}

/** The Agent's Web Chat threads with a New chat button; `onOpenThread` runs after a chat is opened or started. */
export function ChatThreadList({ agentId, onOpenThread }: { agentId: string; onOpenThread?: () => void }) {
  const { threadId, setThreadId, isArchived, isMainKnown, isMainArchived } = useOpenChatThread(agentId);
  const { threads, renameThread, deleteThread, hasMoreThreads, isLoadingMoreThreads, loadMoreThreads } =
    useWebChatThreads(agentId, true);
  const [showArchived, setShowArchived] = useState(false);

  function openThread(id: string) {
    setThreadId(id);
    onOpenThread?.();
  }

  function startNewChat() {
    openThread(crypto.randomUUID());
  }

  // `threads` is already most-recent-first. A brand-new thread (no messages
  // sent yet) isn't in that list, so it goes first — it's the newest one, by
  // definition more recent than anything with a message already in it. Main
  // chat still always appears (even with zero messages, for discoverability
  // of the default thread), but only pinned to the end if nothing else put
  // it earlier, and not once it is archived.
  const sidebarThreads = useMemo<SidebarThread[]>(() => {
    const known = new Map(threads.map((t) => [t.threadId, t]));
    const ids = [...threads.map((t) => t.threadId)];
    if (threadId !== null && !known.has(threadId) && !isArchived) {
      ids.unshift(threadId);
    }
    if (!ids.includes(MAIN_THREAD_ID) && isMainKnown && !isMainArchived) {
      ids.push(MAIN_THREAD_ID);
    }
    return ids.map((id) => {
      const meta = known.get(id);
      return {
        threadId: id,
        title: meta?.title ?? fallbackTitle(id),
        lastContent: meta?.lastContent ?? null,
      };
    });
  }, [threads, threadId, isArchived, isMainKnown, isMainArchived]);

  function handleArchive(archivedId: string) {
    const nextId = sidebarThreads.find((t) => t.threadId !== archivedId)?.threadId;
    void deleteThread(archivedId).then(() => {
      if (archivedId === threadId) setThreadId(nextId ?? crypto.randomUUID());
    });
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="p-2.5">
        <button className="af-btn af-btn-sm w-full flex items-center justify-center gap-1.5" onClick={startNewChat}>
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
            onSelect={() => openThread(t.threadId)}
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
        {showArchived && <ArchivedThreadList agentId={agentId} openThreadId={threadId} onSelect={openThread} />}
      </div>
    </div>
  );
}

export function ChatTab({ agent, isAgentWorking }: ChatTabProps) {
  const { threadId, setThreadId, archived, isArchived, isOpenKnown, needsPick } = useOpenChatThread(agent.id);

  const {
    messages,
    sendMessage,
    stopGeneration,
    isAwaitingReply,
    streamStatus,
    hasEarlierMessages,
    isLoadingEarlierMessages,
    loadEarlierMessages,
  } = useWebChat(agent.id, threadId ?? "", threadId !== null);
  const shownMessages = useMemo(() => withLiveReply(messages), [messages]);
  const liveStatus = useMemo(() => liveTurn(messages)?.liveStatus ?? null, [messages]);
  const { threads, isLoading: isLoadingThreads } = useWebChatThreads(agent.id, true, { live: true });

  useEffect(() => {
    if (needsPick && !isLoadingThreads) {
      setThreadId(threads[0]?.threadId ?? crypto.randomUUID());
    }
  }, [needsPick, isLoadingThreads, threads, setThreadId]);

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
  const [isThreadSheetOpen, setIsThreadSheetOpen] = useState(false);
  const canShare = agent.allowedActions.includes("agent.update") && messages.length > 0;

  return (
    <div
      className={cn(
        "flex overflow-hidden",
        // Below the breakpoint a framed panel with its own thread list; on desktop the
        // page's whole height, with the threads in the navigation panel beside it.
        isMaximized ? "fixed inset-4 z-50 rounded-2xl shadow-2xl" : "h-[min(760px,80vh)] rounded-2xl border",
        "lg:static lg:inset-auto lg:z-auto lg:h-full lg:rounded-none lg:border-0 lg:shadow-none",
      )}
      style={{ borderColor: "var(--line)", background: "var(--bg)" }}
    >
      <div
        className="hidden w-56 flex-shrink-0 flex-col sm:flex lg:hidden"
        style={{ borderRight: "1px solid var(--line)" }}
      >
        <ChatThreadList agentId={agent.id} />
      </div>

      <div className="flex flex-1 flex-col overflow-hidden">
        <div
          className="flex items-center justify-between gap-2 px-3 py-3 flex-shrink-0 sm:px-4"
          style={{ borderBottom: "1px solid var(--line)" }}
        >
          <div className="flex items-center gap-2.5 min-w-0">
            <span className="sm:hidden">
              <Sheet open={isThreadSheetOpen} onOpenChange={setIsThreadSheetOpen}>
                <SheetTrigger asChild>
                  <button type="button" className="af-btn af-btn-ghost af-btn-icon" aria-label="Chats">
                    <MessagesSquare size={16} />
                  </button>
                </SheetTrigger>
                <SheetContent
                  side="bottom"
                  className="flex max-h-[85vh] flex-col gap-0 rounded-t-[20px] px-1 pb-4 pt-5"
                >
                  <SheetHeader className="px-3.5 pt-0 pb-1">
                    <SheetTitle>Chats</SheetTitle>
                  </SheetHeader>
                  <ChatThreadList agentId={agent.id} onOpenThread={() => setIsThreadSheetOpen(false)} />
                </SheetContent>
              </Sheet>
            </span>
            <span className="max-sm:hidden">
              <AgentAvatar agent={agent} size="sm" />
            </span>
            <div className="min-w-0">
              <div className="flex items-center gap-2 leading-tight max-sm:flex-col max-sm:items-start max-sm:gap-1">
                <span className="max-w-full truncate text-[0.875rem] font-medium" style={{ color: "var(--ink)" }}>
                  Chat with {agent.name}
                </span>
              </div>
              <div className="text-[0.75rem] max-sm:hidden" style={{ color: "var(--ink-3)" }}>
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
              <span className="max-sm:sr-only">
                {isLive ? "Live updates" : streamStatus === "connecting" ? "Connecting…" : "Updates paused"}
              </span>
            </span>
            {canShare && (
              <button
                type="button"
                className="af-btn af-btn-ghost af-btn-sm flex items-center gap-1.5"
                onClick={() => setIsShareOpen(true)}
              >
                <Share2 size={14} /> <span className="max-sm:sr-only">Share chat</span>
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
        {threadId !== null && isArchived && (
          <div
            className="flex items-center justify-between gap-3 px-4 py-2"
            style={{ borderBottom: "1px solid var(--line)" }}
          >
            <span className="text-[0.8125rem]" style={{ color: "var(--ink-3)" }}>
              This chat is archived. Restore it to keep chatting.
            </span>
            <button
              type="button"
              className="af-btn af-btn-sm flex-shrink-0"
              disabled={archived.restoringThreadId === threadId}
              onClick={() => void archived.restoreThread(threadId)}
            >
              Restore chat
            </button>
          </div>
        )}
        <div className="flex-1 overflow-hidden">
          {threadId !== null && (
            <ChatThread
              key={threadId}
              agentId={agent.id}
              agentName={agent.name}
              organizationId={agent.organizationId}
              messages={shownMessages}
              liveStatus={liveStatus}
              isAgentWorking={isAgentWorking}
              isAwaitingReply={isAwaitingReply}
              canAnswerApprovals={agent.allowedActions.includes("agent.update") && isOpenKnown && !isArchived}
              canSend={canSend && isOpenKnown && !isArchived}
              sendMessage={sendMessage}
              stopGeneration={stopGeneration}
              hasEarlierMessages={hasEarlierMessages}
              isLoadingEarlierMessages={isLoadingEarlierMessages}
              loadEarlierMessages={loadEarlierMessages}
            />
          )}
        </div>
      </div>
      {threadId !== null && (
        <ShareThreadDialog
          agentId={agent.id}
          agentName={agent.name}
          source={{ kind: "WEB_CHAT_THREAD", threadId }}
          seesAgentShares={canAgent(agent, "agent.conversation.share")}
          open={isShareOpen}
          onOpenChange={setIsShareOpen}
        />
      )}
    </div>
  );
}
