import {
  useDeferredValue,
  useEffect,
  useEffectEvent,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type MouseEvent,
} from "react";
import {
  ArrowRight,
  ChevronDown,
  CopyIcon,
  ExternalLink,
  Link2,
  Link2Off,
  RotateCw,
  SearchIcon,
  TriangleAlert,
} from "lucide-react";
import { useIsMutating } from "@tanstack/react-query";
import { toast } from "sonner";

import { ConfirmationDialog } from "@/components/confirmation-dialog";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Field, FieldDescription, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { InputGroup, InputGroupAddon, InputGroupButton, InputGroupInput } from "@/components/ui/input-group";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useOrganizationContext } from "@/features/organizations/providers/organization-provider";
import { cn } from "@/lib/utils";
import { getErrorDisplay } from "@/shared/api/error/get-error-display";
import { toastError } from "@/shared/toast";

import {
  sharedTranscriptsKey,
  useRenameSharedTranscript,
  useRevokeSharedTranscript,
  useSharePreview,
  useShareTranscript,
  useStopSharePreview,
} from "../hooks/use-shared-transcripts";
import { useSlow } from "../hooks/use-slow";
import { isNoResponse, isRetryable } from "../request-errors";
import type {
  ShareSource,
  SharedTranscriptCreated,
  SharedTranscriptListItem,
  SharedTranscriptPreview,
  SharedTranscriptPreviewMessage,
} from "../schemas";
import { defaultTitle, shareMoment } from "../utils";
import { Link, type LinkTarget } from "@/shared/link";
import { agentLink } from "@/features/agents/links";
import { organizationSettingsLink } from "@/features/organizations/links";

interface MessageEntry {
  message: SharedTranscriptPreviewMessage;
  // Its place in time order, which the checkboxes are named by.
  index: number;
}

interface ThreadItem {
  kind: "thread";
  key: string;
  // Null while the message that starts the thread isn't loaded.
  root: MessageEntry | null;
  replies: MessageEntry[];
}

type ListItem = { kind: "message"; entry: MessageEntry } | ThreadItem;

interface ShareThreadDialogProps {
  agentId: string;
  agentName: string;
  source: ShareSource;
  /** A Conversations source that is a direct message, which earns a warning. */
  directMessage?: boolean;
  /** Whether the caller sees every share of the Agent (its Shared chats tab), or only their own in Settings. */
  seesAgentShares?: boolean;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

const SHARER = "User 1";
const MAX_LABEL_LENGTH = 40;

/** A label as the API stores it: whitespace collapsed. */
function cleanLabel(label: string | undefined): string {
  return (label ?? "").split(/\s+/).filter(Boolean).join(" ");
}

/** What is being shared, in the dialog's words. */
type Place = "chat" | "thread" | "channel" | "direct message";

function placeOf(source: ShareSource, directMessage: boolean): Place {
  if (source.kind === "WEB_CHAT_THREAD") return "chat";
  if (source.threadRootId) return "thread";
  return directMessage ? "direct message" : "channel";
}

/**
 * Shares a Web Chat thread, or a channel, direct message or thread from Conversations,
 * as a Shared Transcript. The sharer first previews the messages exactly as they would
 * appear publicly and picks which to include. The Share Link it then shows stays in the
 * lists for whoever may revoke it.
 */
export function ShareThreadDialog({
  agentId,
  agentName,
  source,
  directMessage = false,
  seesAgentShares = false,
  open,
  onOpenChange,
}: ShareThreadDialogProps) {
  const [created, setCreated] = useState<SharedTranscriptCreated | null>(null);
  const { selectedOrganization } = useOrganizationContext();
  const orgId = selectedOrganization?.id ?? "";
  const manage: LinkTarget = seesAgentShares
    ? agentLink(orgId, agentId, "shared-chats")
    : organizationSettingsLink(orgId, "shared-chats");
  const preview = useSharePreview(agentId, source, open && !created);
  const stopLoading = useStopSharePreview(agentId, source);
  // While a link is being created, the dialog stays open: closing it would leave the
  // sharer not knowing whether the link exists.
  const creating = useIsMutating({ mutationKey: sharedTranscriptsKey.create }) > 0;
  const place = placeOf(source, directMessage);
  const loaded = preview.data ? combinePages(preview.data.pages) : null;

  /** Loads the page before the earliest one loaded, and returns every loaded message. */
  async function loadEarlier(): Promise<LoadedPreview> {
    const result = await preview.fetchNextPage();
    if (result.isError || !result.data) throw result.error ?? new Error("Could not load earlier messages");
    return combinePages(result.data.pages);
  }

  function handleOpenChange(next: boolean) {
    if (!next && creating) return;
    if (!next) setCreated(null);
    onOpenChange(next);
  }

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      <DialogContent className="max-h-[calc(100dvh-2rem)] overflow-y-auto sm:max-w-2xl" showCloseButton={!creating}>
        {created ? (
          <CreatedStep created={created} onDone={() => handleOpenChange(false)} />
        ) : !loaded && preview.isError ? (
          <LoadFailedStep
            place={place}
            error={preview.error}
            retrying={preview.isFetching}
            onRetry={() => void preview.refetch()}
            onClose={() => handleOpenChange(false)}
          />
        ) : !loaded ? (
          <LoadingStep place={place} />
        ) : (
          <ChooseStep
            // A fresh preview starts a fresh selection; loading earlier pages keeps it.
            key={loaded.messages.at(-1)?.id ?? "empty"}
            agentId={agentId}
            agentName={agentName}
            source={source}
            place={place}
            preview={loaded}
            hasMore={preview.hasNextPage}
            loadingMore={preview.isFetchingNextPage}
            onLoadEarlier={loadEarlier}
            onStopLoading={() => void stopLoading()}
            manage={manage}
            onCreated={setCreated}
            onCancel={() => handleOpenChange(false)}
          />
        )}
      </DialogContent>
    </Dialog>
  );
}

function LoadingStep({ place }: { place: Place }) {
  const slow = useSlow(true);
  return (
    <>
      <DialogHeader>
        <DialogTitle>Share this {place}</DialogTitle>
        <DialogDescription aria-live="polite">
          {slow
            ? "Still loading the messages. This is taking longer than usual, so the connection may be slow."
            : "Loading the messages…"}
        </DialogDescription>
      </DialogHeader>
      <div className="flex flex-col gap-2" aria-hidden>
        <Skeleton className="h-9 w-full" />
        <Skeleton className="h-40 w-full" />
      </div>
    </>
  );
}

/** The first page didn't load. Trying again is offered only where it may work. */
function LoadFailedStep({
  place,
  error,
  retrying,
  onRetry,
  onClose,
}: {
  place: Place;
  error: unknown;
  retrying: boolean;
  onRetry: () => void;
  onClose: () => void;
}) {
  return (
    <>
      <DialogHeader>
        <DialogTitle>Share this {place}</DialogTitle>
        <DialogDescription role="alert">
          {retrying ? "Trying again…" : `Couldn't load the messages. ${getErrorDisplay(error).description}`}
        </DialogDescription>
      </DialogHeader>
      <DialogFooter>
        <Button type="button" variant="outline" onClick={onClose}>
          Close
        </Button>
        {isRetryable(error) && (
          <Button type="button" disabled={retrying} onClick={onRetry}>
            <RotateCw data-icon="inline-start" />
            {retrying ? "Trying again…" : "Try again"}
          </Button>
        )}
      </DialogFooter>
    </>
  );
}

/** Every loaded page as one preview, oldest message first. Pages come latest first. */
interface LoadedPreview extends SharedTranscriptPreview {
  hasMore: boolean;
}

function combinePages(pages: SharedTranscriptPreview[]): LoadedPreview {
  const [latest] = pages;
  const earliest = pages[pages.length - 1];
  return {
    ...latest,
    messages: [...pages].reverse().flatMap((page) => page.messages),
    hasEarlier: earliest.hasEarlier,
    hasMore: earliest.nextCursor != null,
  };
}

interface ChooseStepProps {
  agentId: string;
  agentName: string;
  source: ShareSource;
  place: Place;
  preview: SharedTranscriptPreview;
  /** Whether earlier messages can be loaded, and whether they are loading. */
  hasMore: boolean;
  loadingMore: boolean;
  onLoadEarlier: () => Promise<LoadedPreview>;
  /** Stops a page that is loading, keeping those loaded. */
  onStopLoading: () => void;
  /** Where the sharer manages their links. */
  manage: LinkTarget;
  onCreated: (created: SharedTranscriptCreated) => void;
  onCancel: () => void;
}

function ChooseStep({
  agentId,
  agentName,
  source,
  place,
  preview,
  hasMore,
  loadingMore,
  onLoadEarlier,
  onStopLoading,
  manage,
  onCreated,
  onCancel,
}: ChooseStepProps) {
  const { messages, maxMessages, ownName, hasEarlier, shares } = preview;
  // Everything by default, or the latest messages that fit when the thread is longer.
  const [included, setIncluded] = useState(() => new Set(messages.slice(-maxMessages).map((m) => m.id)));
  const [title, setTitle] = useState("");
  const [showOwnName, setShowOwnName] = useState(false);
  const [query, setQuery] = useState("");
  // Conversations only: the sharer's label for each preview participant, instead of "User N".
  const [labels, setLabels] = useState<Record<string, string>>({});
  // While Select all loads earlier pages: how many messages are loaded so far.
  const [selecting, setSelecting] = useState<number | null>(null);
  const stopSelecting = useRef(false);
  // A page that failed to load, and whether loading it was for Select all. Scrolling
  // doesn't try again until the sharer does, so a dead connection isn't asked in a loop.
  const [loadFailure, setLoadFailure] = useState<{ forSelectAll: boolean; error: unknown } | null>(null);
  const needle = useDeferredValue(query).trim().toLocaleLowerCase();
  // By id: loading earlier messages moves every index.
  const lastToggled = useRef<string | null>(null);
  const list = useRef<HTMLOListElement>(null);
  const topOfList = useRef<HTMLLIElement>(null);
  // The list's distance from its bottom before earlier messages load above, to keep the
  // sharer's place once they do.
  const keepPlace = useRef<number | null>(null);
  const share = useShareTranscript(agentId);
  const slowEarlier = useSlow(loadingMore && selecting === null);
  const slowSelect = useSlow(selecting !== null);
  const slowCreate = useSlow(share.isPending);
  // Everyone in a Conversation is anonymized; only a Web Chat sharer may show their name.
  const anonymized = source.kind === "CONVERSATION";

  const selection = useMemo(() => {
    const indexes = messages.flatMap((message, index) => (included.has(message.id) ? [index] : []));
    if (indexes.length === 0) return null;
    const first = indexes[0];
    const last = indexes[indexes.length - 1];
    return {
      first,
      last,
      count: indexes.length,
      span: last - first + 1,
      excludedMessageIds: messages
        .slice(first, last + 1)
        .filter((message) => !included.has(message.id))
        .map((message) => message.id),
      // Exactly what the sharer saw and kept: the API refuses the share if the range now
      // holds anything else, such as a reply that arrived after the preview.
      includedMessageIds: indexes.map((index) => messages[index].id),
    };
  }, [included, messages]);

  // While searching, the messages shown: those whose text or sender matches, and every
  // message of a thread that holds a match, so a thread can be found and shared whole.
  const shown = useMemo(() => {
    if (!needle) return null;
    const matches = (message: SharedTranscriptPreviewMessage) =>
      [message.content, message.senderLabel, message.senderName].some((text) =>
        text?.toLocaleLowerCase().includes(needle),
      );
    const matched = messages.filter(matches);
    const roots = new Set(matched.map((message) => message.threadKey).filter((root) => root != null));
    return new Set(
      messages
        .filter((message) => matches(message) || (message.threadKey != null && roots.has(message.threadKey)))
        .map((message) => message.id),
    );
  }, [messages, needle]);

  const tooLong = selection !== null && selection.span > maxMessages;
  const sharerLabel = showOwnName && ownName ? ownName : SHARER;

  // A share numbers its own participants from 1, in order of appearance among the
  // messages it holds, so the numbers follow the selection.
  const participantNumbers = useMemo(() => {
    const numbers = new Map<string, number>();
    for (const message of messages) {
      if (included.has(message.id) && message.participant != null && !numbers.has(message.participant)) {
        numbers.set(message.participant, numbers.size + 1);
      }
    }
    return numbers;
  }, [included, messages]);

  // Each person in the share, in its order, with the label readers will see and why it
  // can't be used: readers must tell people apart, and the Agent keeps its own name.
  const people = useMemo(() => {
    const seen = new Map<string, string>();
    return [...participantNumbers].map(([participant, number]) => {
      const first = messages.find((message) => message.participant === participant);
      const name = first?.senderName ?? first?.senderLabel ?? `User ${number}`;
      const label = cleanLabel(labels[participant]) || `User ${number}`;
      const key = label.toLocaleLowerCase();
      let problem: string | null = null;
      if (key === agentName.toLocaleLowerCase()) problem = `${agentName} is the Agent's name.`;
      else if (seen.has(key)) problem = `${seen.get(key)} already uses this label.`;
      else seen.set(key, name);
      return { participant, number, name, label, problem };
    });
  }, [participantNumbers, messages, labels, agentName]);
  const labelProblem = people.some((person) => person.problem !== null);
  const labelled = people.some((person) => cleanLabel(labels[person.participant]) !== "");

  // Like the share: a thread counts only while it holds two or more included messages,
  // numbered from 1 in order of appearance.
  const threads = useMemo(() => {
    const held = new Map<string, number>();
    for (const message of messages) {
      if (message.threadKey && included.has(message.id)) {
        held.set(message.threadKey, (held.get(message.threadKey) ?? 0) + 1);
      }
    }
    const numbers = new Map<string, number>();
    for (const [root, count] of held) if (count >= 2) numbers.set(root, numbers.size + 1);
    return { held, numbers };
  }, [included, messages]);

  // As the Conversations tab shows them: each thread's messages together under the one
  // that starts it, wherever they fall in time. A thread whose start isn't loaded yet
  // shows where its first loaded message is.
  const layout = useMemo(() => {
    const items: ListItem[] = [];
    const byThread = new Map<string, ThreadItem>();
    messages.forEach((message, index) => {
      const entry = { message, index };
      const key = message.threadKey;
      if (key == null) {
        items.push({ kind: "message", entry });
        return;
      }
      let thread = byThread.get(key);
      if (!thread) {
        thread = { kind: "thread", key, root: null, replies: [] };
        byThread.set(key, thread);
        items.push(thread);
      }
      if (message.threadRoot && !thread.root) thread.root = entry;
      else thread.replies.push(entry);
    });
    const order = items.flatMap((item) =>
      item.kind === "message"
        ? [item.entry.message.id]
        : [...(item.root ? [item.root] : []), ...item.replies].map((entry) => entry.message.id),
    );
    return { items, order };
  }, [messages]);
  const byId = useMemo(() => new Map(messages.map((message) => [message.id, message])), [messages]);
  // Threads the sharer folded; a search shows every thread open.
  const [folded, setFolded] = useState<Set<string>>(() => new Set());

  function toggleThread(thread: ThreadItem) {
    const ids = [...(thread.root ? [thread.root] : []), ...thread.replies]
      .map((entry) => entry.message.id)
      .filter((id) => !shown || shown.has(id));
    const value = !ids.every((id) => included.has(id));
    setIncluded((current) => {
      const next = new Set(current);
      for (const id of ids) {
        if (value) next.add(id);
        else next.delete(id);
      }
      return next;
    });
  }

  function threadBar(root: string): string {
    const number = threads.numbers.get(root);
    if (number) return `Thread ${String(number).padStart(2, "0")} · ${threads.held.get(root)} messages`;
    return threads.held.get(root) ? "Thread · shared as a single message" : "Thread · left out";
  }

  function labelFor(message: SharedTranscriptPreviewMessage): string {
    if (message.fromAgent) return message.senderLabel;
    if (!anonymized) return sharerLabel;
    if (!included.has(message.id)) return "Left out";
    const person = people.find((candidate) => candidate.participant === message.participant);
    const label = person ? person.label : message.senderLabel;
    return message.senderName ? `${label} · ${message.senderName}` : label;
  }

  function toggle(id: string, event: MouseEvent) {
    event.preventDefault();
    const value = !included.has(id);
    // Shift-click sets every message shown between the last one toggled and this one.
    const at = layout.order.indexOf(id);
    const previous = lastToggled.current === null ? -1 : layout.order.indexOf(lastToggled.current);
    const run = event.shiftKey && previous !== -1;
    const from = run ? Math.min(previous, at) : at;
    const to = run ? Math.max(previous, at) : at;
    setIncluded((current) => {
      const next = new Set(current);
      for (const message of layout.order.slice(from, to + 1).map((other) => byId.get(other)!)) {
        // A run never reaches messages the search hides.
        if (shown && !shown.has(message.id)) continue;
        if (value) next.add(message.id);
        else next.delete(message.id);
      }
      return next;
    });
    lastToggled.current = id;
  }

  async function loadEarlier(forSelectAll = false): Promise<LoadedPreview | null> {
    const element = list.current;
    if (element) keepPlace.current = element.scrollHeight - element.scrollTop;
    setLoadFailure(null);
    try {
      return await onLoadEarlier();
    } catch (error) {
      keepPlace.current = null;
      // A page Select all was loading when the sharer stopped it failed on purpose.
      if (!(forSelectAll && stopSelecting.current)) setLoadFailure({ forSelectAll, error });
      return null;
    }
  }

  // Select all reaches past the loaded messages: it loads earlier pages until a share's
  // limit is loaded or the history ends, then selects the latest that fit. Stopped or
  // failed part way, it leaves the selection as it was.
  async function selectAll() {
    stopSelecting.current = false;
    setSelecting(messages.length);
    try {
      let loaded: SharedTranscriptPreviewMessage[] = messages;
      let more = hasMore;
      while (more && loaded.length < maxMessages) {
        const next = await loadEarlier(true);
        if (stopSelecting.current || !next) return;
        loaded = next.messages;
        more = next.hasMore;
        setSelecting(loaded.length);
      }
      setIncluded(new Set(loaded.slice(-maxMessages).map((m) => m.id)));
    } finally {
      setSelecting(null);
    }
  }

  function stopSelectAll() {
    stopSelecting.current = true;
    onStopLoading();
  }

  // The list opens on the latest messages, like the conversation itself.
  useLayoutEffect(() => {
    const element = list.current;
    if (element) element.scrollTop = element.scrollHeight;
  }, []);

  // Earlier messages load above: keep what the sharer was looking at in place.
  useLayoutEffect(() => {
    const element = list.current;
    if (element && keepPlace.current !== null) {
      element.scrollTop = element.scrollHeight - keepPlace.current;
      keepPlace.current = null;
    }
  }, [messages.length]);

  // Scrolling to the top of the list loads the messages before it.
  const onReachTop = useEffectEvent(() => void loadEarlier());
  useEffect(() => {
    const root = list.current;
    const target = topOfList.current;
    // Not while searching: a short list would keep the top in view and load the whole history.
    if (!root || !target || !hasMore || loadingMore || selecting !== null || loadFailure || needle) return;
    const observer = new IntersectionObserver(
      ([entry]) => {
        if (entry.isIntersecting) onReachTop();
      },
      { root, rootMargin: "120px 0px 0px 0px" },
    );
    observer.observe(target);
    return () => observer.disconnect();
  }, [hasMore, loadingMore, selecting, loadFailure, needle]);

  async function createLink() {
    if (!selection) return;
    const result = await share.mutateAsync({
      source,
      firstMessageId: messages[selection.first].id,
      lastMessageId: messages[selection.last].id,
      excludedMessageIds: selection.excludedMessageIds,
      includedMessageIds: selection.includedMessageIds,
      title: title.trim() || undefined,
      showOwnName: anonymized ? false : showOwnName,
      ...(anonymized && labelled
        ? {
            participantLabels: Object.fromEntries(
              people.flatMap((person) => {
                const label = cleanLabel(labels[person.participant]);
                return label ? [[String(person.number), label]] : [];
              }),
            ),
          }
        : {}),
    });
    onCreated(result);
  }

  function row({ message, index }: MessageEntry) {
    const checked = included.has(message.id);
    const inputId = `shared-transcript-message-${message.id}`;
    const at = new Date(message.occurredAt);
    return (
      <div
        className="flex items-start gap-2.5 rounded-lg px-2 py-1.5 data-[excluded=true]:opacity-55"
        data-excluded={!checked}
      >
        <Checkbox
          id={inputId}
          checked={checked}
          className="mt-0.5"
          aria-label={`Include message ${index + 1}`}
          onClick={(event) => toggle(message.id, event)}
        />
        {/* `anywhere`, not `break-words`: only it lets an unbroken URL stop widening the dialog. */}
        <label htmlFor={inputId} className="flex min-w-0 flex-1 cursor-pointer items-start gap-2.5 wrap-anywhere">
          <time
            dateTime={message.occurredAt}
            title={at.toLocaleString()}
            className="mt-0.5 w-14 shrink-0 text-[0.7rem] text-[var(--ink-3)] tabular-nums"
          >
            {at.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
          </time>
          <span className="flex min-w-0 flex-1 flex-wrap items-start gap-x-2.5 gap-y-0.5">
            <span
              className={cn(
                "mt-0.5 inline-flex shrink-0 items-center rounded px-1.5 py-0.5 text-[0.65rem] font-semibold tracking-wide text-black",
                !checked && message.participant != null
                  ? "bg-muted text-muted-foreground"
                  : message.fromAgent
                    ? "bg-[rgba(74,222,128,0.35)]"
                    : "bg-[rgba(167,139,250,0.35)]",
              )}
            >
              {labelFor(message)}
            </span>
            <span className="line-clamp-3 min-w-0 flex-1 basis-48 text-sm leading-relaxed whitespace-pre-wrap">
              {message.content}
            </span>
          </span>
        </label>
      </div>
    );
  }

  const messagesPanel = (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-1">
        <div className="min-w-60 flex-1">
          <InputGroup>
            <InputGroupAddon>
              <SearchIcon />
            </InputGroupAddon>
            <InputGroupInput
              type="search"
              aria-label="Search messages"
              placeholder={anonymized ? "Search messages and names" : "Search messages"}
              value={query}
              onChange={(event) => setQuery(event.target.value)}
            />
          </InputGroup>
        </div>
        <div className="flex gap-1">
          {shown ? (
            <Button
              type="button"
              size="sm"
              variant="ghost"
              disabled={shown.size === 0}
              onClick={() => setIncluded(new Set(shown))}
            >
              Select only these
            </Button>
          ) : selecting !== null ? (
            <Button type="button" size="sm" variant="ghost" onClick={stopSelectAll}>
              Stop
            </Button>
          ) : (
            <Button type="button" size="sm" variant="ghost" onClick={() => void selectAll()}>
              {messages.length > maxMessages ? `Select latest ${maxMessages}` : "Select all"}
            </Button>
          )}
          <Button
            type="button"
            size="sm"
            variant="ghost"
            disabled={selecting !== null}
            onClick={() => setIncluded(new Set())}
          >
            Clear
          </Button>
        </div>
      </div>
      <ol
        ref={list}
        aria-label="Messages"
        aria-busy={loadingMore}
        className="flex max-h-[42vh] flex-col gap-0.5 overflow-y-auto rounded-md border p-1"
      >
        {hasMore && (
          <li ref={topOfList} className="flex flex-col items-center gap-1 border-b px-3 py-1.5 text-center">
            {loadFailure && !loadFailure.forSelectAll ? (
              <>
                <span role="alert" className="text-xs text-destructive">
                  {`Couldn't load earlier messages. ${getErrorDisplay(loadFailure.error).description}`}
                </span>
                {isRetryable(loadFailure.error) && (
                  <Button type="button" size="sm" variant="outline" onClick={() => void loadEarlier()}>
                    <RotateCw data-icon="inline-start" />
                    Try again
                  </Button>
                )}
              </>
            ) : (
              <Button
                type="button"
                size="sm"
                variant="ghost"
                disabled={loadingMore || selecting !== null}
                onClick={() => void loadEarlier()}
              >
                {loadingMore
                  ? slowEarlier
                    ? "Still loading earlier messages…"
                    : "Loading earlier messages…"
                  : "Load earlier messages"}
              </Button>
            )}
          </li>
        )}
        {shown?.size === 0 && (
          <li className="px-3 py-6 text-center text-sm text-muted-foreground">No messages match “{query.trim()}”.</li>
        )}
        {layout.items.map((item) => {
          if (item.kind === "message") {
            if (shown && !shown.has(item.entry.message.id)) return null;
            return <li key={item.entry.message.id}>{row(item.entry)}</li>;
          }
          const root = item.root && (!shown || shown.has(item.root.message.id)) ? item.root : null;
          const replies = item.replies.filter((entry) => !shown || shown.has(entry.message.id));
          if (!root && replies.length === 0) return null;
          const all = [...(item.root ? [item.root] : []), ...item.replies].filter(
            (entry) => !shown || shown.has(entry.message.id),
          );
          const open = Boolean(shown) || !folded.has(item.key);
          const label = threadBar(item.key);
          return (
            <li key={item.key} className="flex flex-col">
              {replies.length === 0 && root && row(root)}
              {replies.length > 0 && (
                <div
                  role="group"
                  aria-label={label}
                  className="my-1 overflow-hidden rounded-lg border border-[var(--line-strong)]"
                >
                  <div className="flex items-center gap-2 bg-[var(--bg-soft)] px-2">
                    <Checkbox
                      checked={all.every((entry) => included.has(entry.message.id))}
                      aria-label={`Include the whole thread: ${label}`}
                      onClick={(event) => {
                        event.preventDefault();
                        toggleThread(item);
                      }}
                    />
                    <button
                      type="button"
                      aria-expanded={open}
                      disabled={Boolean(shown)}
                      className="flex min-w-0 flex-1 items-center gap-1.5 py-1.5 text-left text-xs font-medium text-[var(--ink-3)]"
                      onClick={() =>
                        setFolded((current) => {
                          const next = new Set(current);
                          if (next.has(item.key)) next.delete(item.key);
                          else next.add(item.key);
                          return next;
                        })
                      }
                    >
                      <ChevronDown className={cn("size-3.5 shrink-0 transition-transform", !open && "-rotate-90")} />
                      <span className="shrink-0">{label}</span>
                      {/* Wraps rather than truncates: a line that can't wrap sets the dialog's
                          narrowest width, and would widen it past a phone's screen. */}
                      {!item.root && hasMore && (
                        <span className="min-w-0 font-normal">
                          · started earlier; scroll up to load its first message
                        </span>
                      )}
                    </button>
                  </div>
                  {/* The message that starts the thread stays in view when it's folded, so a folded
                      thread still says what it is about. */}
                  <div className="flex flex-col bg-[var(--bg)] px-1 py-1">
                    {root && row(root)}
                    {open && (
                      <ol aria-label="Replies" className="flex flex-col gap-0.5">
                        {replies.map((entry) => (
                          <li key={entry.message.id}>{row(entry)}</li>
                        ))}
                      </ol>
                    )}
                  </div>
                </div>
              )}
            </li>
          );
        })}
      </ol>
      {loadFailure?.forSelectAll && (
        <div role="alert" className="flex flex-wrap items-center gap-2 text-xs text-destructive">
          <span className="min-w-0 flex-1 basis-60">
            {`Select all stopped: some messages didn't load, so the selection hasn't changed. ${getErrorDisplay(loadFailure.error).description}`}
          </span>
          {isRetryable(loadFailure.error) && (
            <Button type="button" size="sm" variant="outline" onClick={() => void selectAll()}>
              <RotateCw data-icon="inline-start" />
              Try again
            </Button>
          )}
        </div>
      )}
      <p className="text-xs text-muted-foreground" aria-live="polite">
        {selecting !== null
          ? `Loading messages to select: ${selecting} of up to ${maxMessages}…${slowSelect ? " The connection is slow; Stop keeps the selection as it is." : ""}`
          : selection
            ? `${selection.count} of ${messages.length} ${hasMore ? "loaded " : ""}messages selected.`
            : "No messages selected."}
        {shown && ` ${shown.size} shown${hasMore ? " (search covers the loaded messages)" : ""}.`}
        {selection && " Shift-click to select a run."}
        {hasEarlier && !hasMore && ` Only the latest ${messages.length} messages can be shared.`}
      </p>
      {tooLong && selection && (
        <p role="alert" className="text-xs text-destructive">
          From the first to the last selected message spans {selection.span} messages; a share holds at most{" "}
          {maxMessages} in a row.
        </p>
      )}
    </div>
  );

  return (
    <>
      <DialogHeader>
        <DialogTitle>Share this {place}</DialogTitle>
        <DialogDescription>
          {anonymized
            ? `Creates a public, read-only copy of the messages you choose from this ${place}. Later messages are not added. Tool calls are left out.`
            : `Creates a public, read-only copy of the messages you choose with ${agentName}. Later messages are not added. Tool calls and approvals are left out.`}
        </DialogDescription>
      </DialogHeader>

      {/* Always shown, so a note: an alert would be announced as if something went wrong. */}
      <Alert
        role="note"
        className="border-[color-mix(in_srgb,var(--warn)_28%,transparent)] bg-[var(--warn-soft)] *:data-[slot=alert-description]:text-[var(--ink-2)]"
      >
        <TriangleAlert className="text-[var(--warn)]" />
        <AlertTitle>
          {place === "direct message" ? "This is a direct message" : "Anyone with the link can read it"}
        </AlertTitle>
        <AlertDescription>
          {place === "direct message" &&
            `Someone wrote to ${agentName} privately. Share it only if they would be comfortable with anyone reading it. `}
          {`Email addresses and common API keys are replaced${anonymized ? ", and people are numbered" : ""}. Anything else in the text, such as phone numbers, passwords or customer details, is published as written, so leave out messages that hold it.`}
        </AlertDescription>
      </Alert>

      {shares.length > 0 && <EarlierLinks shares={shares} manage={manage} />}

      <Field>
        <FieldLabel htmlFor="shared-transcript-title">Title (optional)</FieldLabel>
        <Input
          id="shared-transcript-title"
          value={title}
          maxLength={200}
          placeholder={
            // A conversation's default never quotes anyone: the API names it after the Agent.
            anonymized
              ? `Conversation with ${agentName}`
              : selection
                ? defaultTitle(messages[selection.first].content)
                : "Defaults to the first message"
          }
          onChange={(event) => setTitle(event.target.value)}
        />
      </Field>

      {anonymized ? (
        <Tabs defaultValue="messages" className="gap-3">
          <TabsList variant="line" className="w-full justify-start border-b">
            <TabsTrigger value="messages" className="flex-none px-2">
              Messages
              <span className="text-xs text-muted-foreground tabular-nums">{selection?.count ?? 0}</span>
            </TabsTrigger>
            <TabsTrigger value="people" className="flex-none px-2">
              People
              <span className="text-xs text-muted-foreground tabular-nums">{people.length}</span>
              {labelProblem && (
                <span className="size-1.5 rounded-full bg-destructive" role="img" aria-label="needs attention" />
              )}
            </TabsTrigger>
          </TabsList>
          <TabsContent value="messages" className="min-h-80">
            {messagesPanel}
          </TabsContent>
          <TabsContent value="people" className="flex min-h-80 flex-col gap-3">
            {people.length === 0 ? (
              <p className="py-6 text-center text-sm text-muted-foreground">
                Select messages to see who is in this share.
              </p>
            ) : (
              <>
                <div className="flex items-center justify-between gap-2">
                  <p id="shared-transcript-people" className="text-sm text-muted-foreground">
                    Readers see each person as User 1, User 2 and so on, or the label you give them.
                  </p>
                  {labelled && (
                    <Button type="button" size="sm" variant="ghost" onClick={() => setLabels({})}>
                      Reset to numbers
                    </Button>
                  )}
                </div>
                <ul
                  aria-labelledby="shared-transcript-people"
                  className="flex max-h-[36vh] flex-col overflow-y-auto rounded-md border"
                >
                  {people.map((person) => (
                    <li
                      key={person.participant}
                      className="grid grid-cols-1 items-center gap-x-3 gap-y-1 border-b px-3 py-2 last:border-b-0 sm:grid-cols-[9rem_1fr]"
                    >
                      <span className="truncate text-sm text-muted-foreground" title={person.name}>
                        {person.name}
                      </span>
                      <Input
                        value={labels[person.participant] ?? ""}
                        maxLength={MAX_LABEL_LENGTH}
                        placeholder={`User ${person.number}`}
                        aria-label={`Label for ${person.name}`}
                        aria-invalid={person.problem !== null}
                        onChange={(event) =>
                          setLabels((current) => ({ ...current, [person.participant]: event.target.value }))
                        }
                      />
                      {person.problem && (
                        <span role="alert" className="text-xs text-destructive sm:col-start-2">
                          {person.problem}
                        </span>
                      )}
                    </li>
                  ))}
                </ul>
              </>
            )}
            <p className="text-xs text-muted-foreground">
              {`The names you see here and the channel's name are never published, but names written inside messages are. Don't use a label that identifies someone unless they'd be comfortable with it. Platform mentions are published as @someone, or @${agentName} for the Agent, so leave out any message that names someone in its text.`}
            </p>
          </TabsContent>
        </Tabs>
      ) : (
        <>
          <div className="flex flex-col gap-2">
            <span id="shared-transcript-messages" className="text-sm font-medium">
              Messages
            </span>
            {messagesPanel}
          </div>
          <Field orientation="horizontal">
            <Checkbox
              id="shared-transcript-own-name"
              checked={showOwnName}
              disabled={!ownName}
              onCheckedChange={(value) => setShowOwnName(value === true)}
            />
            <div className="flex flex-col gap-0.5">
              <FieldLabel htmlFor="shared-transcript-own-name">
                {ownName ? `Show my name, ${ownName}` : "Show my name"}
              </FieldLabel>
              <FieldDescription>
                {ownName
                  ? `Otherwise your messages show as “${SHARER}”.`
                  : `Your profile has no name, so your messages show as “${SHARER}”.`}
              </FieldDescription>
            </div>
          </Field>
        </>
      )}

      {/* Kept in view while the dialog scrolls, so a short screen still reaches Create link. */}
      <DialogFooter className="sticky -bottom-6 z-10 -mx-6 -mb-6 border-t bg-popover px-6 py-4">
        {slowCreate && (
          <span aria-live="polite" className="text-xs text-muted-foreground sm:mr-auto sm:self-center">
            {"Still creating the link. Keep this open until it's ready."}
          </span>
        )}
        {/* In the footer, not above it: the sticky footer would cover it until the sharer scrolled. */}
        {share.isError && (
          <p role="alert" className="text-sm text-destructive sm:mr-auto sm:self-center">
            {isNoResponse(share.error) ? (
              <>
                No answer came back, so the link may have been created. Check{" "}
                <Link {...manage} className="underline underline-offset-2">
                  Shared chats
                </Link>{" "}
                before trying again.
              </>
            ) : (
              getErrorDisplay(share.error).description
            )}
          </p>
        )}
        <Button type="button" variant="outline" disabled={share.isPending} onClick={onCancel}>
          Cancel
        </Button>
        <Button
          type="button"
          disabled={!selection || tooLong || labelProblem || share.isPending || selecting !== null}
          onClick={() => void createLink().catch(() => {})}
        >
          {share.isPending ? "Creating link…" : "Create link"}
        </Button>
      </DialogFooter>
    </>
  );
}

/** Links already shared from this place: the latest is one click to copy, the rest in a menu. */
function EarlierLinks({ shares, manage }: { shares: SharedTranscriptListItem[]; manage: LinkTarget }) {
  const [latest] = shares;
  const { day, time } = shareMoment(latest.createdAt);
  const when = day === "Today" || day === "Yesterday" ? `${day.toLowerCase()} at ${time}` : `on ${day} at ${time}`;
  const summary =
    shares.length === 1 ? `Shared once before, ${when}.` : `Shared ${shares.length} times before. Latest ${when}.`;

  return (
    <section
      aria-label="Shared before"
      className="flex flex-wrap items-center gap-x-2 gap-y-1.5 rounded-lg bg-muted py-1.5 pr-1.5 pl-3 text-sm"
    >
      <Link2 aria-hidden className="size-3.5 shrink-0 text-muted-foreground" />
      <span className="min-w-0 flex-1 basis-48">{summary}</span>
      <span className="flex items-center gap-1">
        <Button
          type="button"
          variant="outline"
          size="sm"
          className="bg-background"
          onClick={() => void copyShareLink(latest).catch((error) => toastError(error, "Could not copy the link"))}
        >
          <CopyIcon /> {shares.length === 1 ? "Copy link" : "Copy latest"}
        </Button>
        <Popover>
          <PopoverTrigger asChild>
            <Button type="button" variant="ghost" size="sm">
              All links <ChevronDown />
            </Button>
          </PopoverTrigger>
          <PopoverContent
            align="end"
            aria-label="Links shared before"
            className="w-96 max-w-[calc(100vw-2rem)] gap-0 p-1.5"
          >
            <p className="px-2 pt-1 pb-1.5 text-xs text-muted-foreground">Live links, newest first</p>
            <ul className="flex flex-col">
              {shares.map((share) => (
                <EarlierLink key={share.id} share={share} />
              ))}
            </ul>
            <div className="mt-1 border-t px-1 pt-1.5">
              <Button asChild variant="ghost" size="sm" className="w-full justify-between">
                <Link {...manage}>
                  Manage links <ArrowRight />
                </Link>
              </Button>
            </div>
          </PopoverContent>
        </Popover>
      </span>
    </section>
  );
}

function EarlierLink({ share }: { share: SharedTranscriptListItem }) {
  const url = new URL(share.path, window.location.origin).toString();
  const { day, time } = shareMoment(share.createdAt);
  const when = `${day}, ${time}`;
  const views = `${share.viewCount} ${share.viewCount === 1 ? "view" : "views"}`;
  const by = share.sharedByMe ? "" : ` · by ${share.sharedByDisplay}`;

  return (
    <li className="flex items-center gap-1 rounded-md py-1.5 pr-1 pl-2 hover:bg-accent">
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium">{when}</p>
        <p className="truncate text-xs text-muted-foreground">{`${views} · ${share.messageCount} messages · ${share.title}${by}`}</p>
      </div>
      <Button asChild variant="ghost" size="icon-sm" className="text-muted-foreground">
        <a href={url} target="_blank" rel="noopener noreferrer" aria-label={`Open the link shared ${when}`}>
          <ExternalLink />
        </a>
      </Button>
      <Button
        type="button"
        variant="ghost"
        size="icon-sm"
        aria-label={`Copy the link shared ${when}`}
        onClick={() => void copyShareLink(share).catch((error) => toastError(error, "Could not copy the link"))}
      >
        <CopyIcon />
      </Button>
    </li>
  );
}

async function copyShareLink(share: SharedTranscriptListItem) {
  await navigator.clipboard.writeText(new URL(share.path, window.location.origin).toString());
  toast.success("Share link copied");
}

function CreatedStep({ created, onDone }: { created: SharedTranscriptCreated; onDone: () => void }) {
  const [savedTitle, setSavedTitle] = useState(created.sharedTranscript.title);
  const [title, setTitle] = useState(savedTitle);
  const [revoked, setRevoked] = useState(false);
  const [confirmRevokeOpen, setConfirmRevokeOpen] = useState(false);
  const rename = useRenameSharedTranscript();
  const revoke = useRevokeSharedTranscript();

  const shareUrl = new URL(created.path, window.location.origin).toString();
  const canSaveTitle = !revoked && title.trim() !== "" && title.trim() !== savedTitle && !rename.isPending;

  async function copyLink() {
    await navigator.clipboard.writeText(shareUrl);
    toast.success("Share link copied");
  }

  async function saveTitle() {
    const updated = await rename.mutateAsync({ id: created.sharedTranscript.id, title: title.trim() });
    setSavedTitle(updated.title);
    setTitle(updated.title);
    toast.success("Title saved");
  }

  async function revokeLink() {
    await revoke.mutateAsync(created.sharedTranscript.id);
    setConfirmRevokeOpen(false);
    setRevoked(true);
  }

  return (
    <>
      <DialogHeader>
        <DialogTitle>Share link ready</DialogTitle>
        <DialogDescription>
          {revoked
            ? "The link is revoked. Anyone who opens it now sees that it was not found."
            : "Anyone with this link can read it without signing in. You can find it again in Shared chats."}
        </DialogDescription>
      </DialogHeader>

      <Field>
        <FieldLabel htmlFor="shared-transcript-link">Share link</FieldLabel>
        {/* Read-only, and styled so: muted, monospace, selected whole on focus, copied inline. */}
        <InputGroup className="bg-muted/60">
          <InputGroupInput
            id="shared-transcript-link"
            value={shareUrl}
            readOnly
            disabled={revoked}
            aria-readonly
            className="cursor-text font-mono text-[0.8125rem] text-muted-foreground"
            onFocus={(event) => event.currentTarget.select()}
          />
          {!revoked && (
            <InputGroupAddon align="inline-end">
              <InputGroupButton
                size="sm"
                onClick={() => void copyLink().catch((error) => toastError(error, "Could not copy the link"))}
              >
                <CopyIcon data-icon="inline-start" />
                Copy link
              </InputGroupButton>
            </InputGroupAddon>
          )}
        </InputGroup>
        <FieldDescription>{created.sharedTranscript.messageCount} messages</FieldDescription>
      </Field>

      <Field>
        <FieldLabel htmlFor="shared-transcript-saved-title">Title</FieldLabel>
        <div className="flex gap-2">
          <Input
            id="shared-transcript-saved-title"
            value={title}
            maxLength={200}
            disabled={revoked}
            onChange={(event) => setTitle(event.target.value)}
          />
          <Button
            type="button"
            variant="outline"
            disabled={!canSaveTitle}
            onClick={() => void saveTitle().catch(() => {})}
          >
            {rename.isPending ? "Saving…" : "Save title"}
          </Button>
        </div>
        {rename.isError && (
          <FieldDescription role="alert" className="text-destructive">
            {getErrorDisplay(rename.error).description}
          </FieldDescription>
        )}
      </Field>

      <DialogFooter>
        {!revoked && (
          <Button type="button" variant="outline" onClick={() => setConfirmRevokeOpen(true)}>
            <Link2Off data-icon="inline-start" />
            Revoke link
          </Button>
        )}
        <Button type="button" onClick={onDone}>
          Done
        </Button>
      </DialogFooter>

      <ConfirmationDialog
        open={confirmRevokeOpen}
        onOpenChange={setConfirmRevokeOpen}
        title="Revoke this share link?"
        description="Anyone who opens it will see that it was not found, until it is restored from Shared chats."
        confirmLabel="Revoke link"
        pendingLabel="Revoking…"
        variant="destructive"
        isPending={revoke.isPending}
        onConfirm={() =>
          revokeLink().catch(() => {
            toast.error("Couldn't revoke the link. Try again.");
          })
        }
      />
    </>
  );
}
