import { useCallback, useMemo, useState } from "react";
import {
  infiniteQueryOptions,
  useInfiniteQuery,
  useMutation,
  useQueryClient,
  type InfiniteData,
} from "@tanstack/react-query";
import { camelizeKeys } from "humps";
import { z } from "zod";

import { api } from "@/shared/api";
import { useOrganizationApiBase } from "@/features/organizations/hooks/use-organization-api-base";

import { WebChatMessageSchema, type WebChatMessage } from "../schemas";
import { agentsKey } from "../utils";
import { useSseStream } from "./use-sse-stream";

export const MAIN_THREAD_ID = "main";
export const WEB_CHAT_MESSAGE_PAGE_SIZE = 100;

const MessagesListSchema = z.array(WebChatMessageSchema);

/** `sentOnly`: known only from this browser's own send, not yet from the history or the stream. */
type CachedMessage = WebChatMessage & { sentOnly?: true };

type MessagePages = InfiniteData<CachedMessage[], string | null>;

const UNSETTLED_STATUSES = new Set(["PENDING", "PROCESSING"]);

function streamFromId(current: MessagePages | undefined) {
  const messages = [...(current?.pages ?? [])].reverse().flat();
  const seen = messages
    .filter((message) => !message.sentOnly)
    .reduce<string | undefined>((newest, message) => (newest && newest > message.id ? newest : message.id), undefined);
  if (!seen) return undefined;
  const unsettled = messages.find((message) => UNSETTLED_STATUSES.has(message.deliveryStatus))?.id;
  return unsettled && unsettled < seen ? unsettled : seen;
}

function withOlderPage(current: MessagePages | undefined, beforeId: string, page: WebChatMessage[]) {
  if (!current || current.pages.at(-1)?.[0]?.id !== beforeId) return current;
  const loaded = new Set(current.pages.flat().map((message) => message.id));
  return {
    pages: [...current.pages, page.filter((message) => !loaded.has(message.id))],
    pageParams: [...current.pageParams, beforeId],
  };
}

function sameMessageState(a: WebChatMessage, b: WebChatMessage) {
  return (
    a.deliveryStatus === b.deliveryStatus
    && a.cancelRequestedAt === b.cancelRequestedAt
    && a.approval?.approvalId === b.approval?.approvalId
    && a.errorMessage === b.errorMessage
    && a.liveText === b.liveText
    && a.liveStatus === b.liveStatus
    && a.attachments.length === b.attachments.length
    && a.attachments.every((file, i) => file.available === b.attachments[i]?.available)
  );
}

function withMessage(current: MessagePages | undefined, message: CachedMessage): MessagePages {
  if (!current) return { pages: [[message]], pageParams: [null] };
  for (const [pageIndex, page] of current.pages.entries()) {
    const index = page.findIndex((item) => item.id === message.id);
    if (index === -1) continue;
    const kept = page[index];
    if (message.sentOnly || (sameMessageState(kept, message) && !kept.sentOnly)) return current;
    const pages = current.pages.map((candidate, i) =>
      i === pageIndex ? candidate.map((item, j) => (j === index ? message : item)) : candidate,
    );
    return { ...current, pages };
  }
  const [newest = [], ...older] = current.pages;
  const at = newest.findIndex((item) => item.id > message.id);
  const placed = at === -1 ? [...newest, message] : [...newest.slice(0, at), message, ...newest.slice(at)];
  return { ...current, pages: [placed, ...older] };
}

async function fetchMessages(orgApiBase: string, agentId: string, threadId: string, beforeId: string | null) {
  const response = await api.get<WebChatMessage[]>(
    `${orgApiBase}/agents/${agentId}/web-chat/messages`,
    {
      params: {
        thread_id: threadId,
        limit: WEB_CHAT_MESSAGE_PAGE_SIZE,
        ...(beforeId ? { before_id: beforeId } : {}),
      },
      schema: MessagesListSchema,
    },
  );
  return response.data;
}

/** A chat's messages, newest page first. Read once: the stream keeps the cache current after that. */
export function webChatHistoryQuery(orgApiBase: string, agentId: string, threadId: string) {
  return infiniteQueryOptions({
    queryKey: agentsKey.webChatMessages(agentId, threadId),
    queryFn: ({ pageParam }): Promise<CachedMessage[]> => fetchMessages(orgApiBase, agentId, threadId, pageParam),
    initialPageParam: null as string | null,
    getNextPageParam: (page) =>
      page.length < WEB_CHAT_MESSAGE_PAGE_SIZE ? undefined : page[0]?.id,
    staleTime: Infinity,
  });
}

export function useWebChat(
  agentId: string,
  threadId: string,
  enabled: boolean,
) {
  const orgApiBase = useOrganizationApiBase();
  const queryClient = useQueryClient();
  // Stable identity across renders — appendMessage (below) closes over this
  // and is itself an effect dependency; a fresh array here every render was
  // tearing down and reopening the SSE connection on every render.
  const queryKey = useMemo(
    () => agentsKey.webChatMessages(agentId, threadId),
    [agentId, threadId],
  );

  const historyQuery = useInfiniteQuery({
    ...webChatHistoryQuery(orgApiBase, agentId, threadId),
    queryKey,
    enabled: enabled && !!agentId && !!threadId,
  });

  const messages = useMemo(
    () => [...(historyQuery.data?.pages ?? [])].reverse().flat(),
    [historyQuery.data],
  );

  const appendMessage = useCallback(
    (message: CachedMessage) => {
      queryClient.setQueryData<MessagePages>(queryKey, (current) => withMessage(current, message));
    },
    [queryClient, queryKey],
  );

  const sendMutation = useMutation({
    mutationFn: async ({
      text,
      approvalId,
      attachmentIds,
    }: { text: string; approvalId?: string; attachmentIds?: string[] }) => {
      const response = await api.post<WebChatMessage>(
        `${orgApiBase}/agents/${agentId}/web-chat/messages`,
        {
          text,
          threadId,
          ...(approvalId ? { approvalId } : {}),
          ...(attachmentIds?.length ? { attachmentIds } : {}),
        },
        { schema: WebChatMessageSchema },
      );
      return response.data;
    },
  });

  const sendAsync = sendMutation.mutateAsync;
  const sendMessage = useCallback(
    async (text: string, approvalId?: string, attachmentIds?: string[]) => {
      const message = await sendAsync({ text, approvalId, attachmentIds });
      appendMessage({ ...message, sentOnly: true });
    },
    [appendMessage, sendAsync],
  );

  const stopMutation = useMutation({
    mutationFn: async () => {
      await api.post(
        `${orgApiBase}/agents/${agentId}/web-chat/threads/${encodeURIComponent(threadId)}/stop`,
      );
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey, exact: true });
    },
  });

  const stopAsync = stopMutation.mutateAsync;
  const stopGeneration = useCallback(async () => {
    await stopAsync();
  }, [stopAsync]);

  const [isLoadingEarlierMessages, setLoadingEarlierMessages] = useState(false);
  const loadEarlierMessages = useCallback(async () => {
    const beforeId = queryClient.getQueryData<MessagePages>(queryKey)?.pages.at(-1)?.[0]?.id;
    if (!beforeId) return;
    setLoadingEarlierMessages(true);
    try {
      const page = await fetchMessages(orgApiBase, agentId, threadId, beforeId);
      queryClient.setQueryData<MessagePages>(queryKey, (current) => withOlderPage(current, beforeId, page));
    } finally {
      setLoadingEarlierMessages(false);
    }
  }, [orgApiBase, agentId, threadId, queryClient, queryKey]);

  const streamReady = enabled && !!agentId && !!threadId && !historyQuery.isPending;

  const onStreamLine = useCallback(
    (line: string) => {
      try {
        appendMessage(WebChatMessageSchema.parse(camelizeKeys(JSON.parse(line))));
      } catch {
        // Ignore malformed frames rather than dropping the stream.
      }
    },
    [appendMessage],
  );

  const streamUrl = streamReady
    ? `${orgApiBase}/agents/${agentId}/web-chat/stream?thread_id=${encodeURIComponent(threadId)}`
    : null;
  const resolveStreamUrl = useCallback(() => {
    const fromId = streamFromId(queryClient.getQueryData<MessagePages>(queryKey));
    return fromId ? `${streamUrl}&from_id=${encodeURIComponent(fromId)}` : `${streamUrl}`;
  }, [queryClient, queryKey, streamUrl]);

  const { status: streamStatus } = useSseStream({
    url: streamUrl,
    enabled: streamReady,
    onLine: onStreamLine,
    resolveUrl: resolveStreamUrl,
  });

  const latestMessage = messages.at(-1);
  const isAwaitingReply =
    sendMutation.isPending ||
    (latestMessage?.direction === "INBOUND" &&
      ["PENDING", "PROCESSING"].includes(latestMessage.deliveryStatus) &&
      !latestMessage.cancelRequestedAt);

  return useMemo(
    () => ({
      messages,
      isLoading: historyQuery.isPending,
      error: historyQuery.error,
      streamStatus,
      sendMessage,
      stopGeneration,
      isAwaitingReply,
      hasEarlierMessages: historyQuery.hasNextPage,
      isLoadingEarlierMessages,
      loadEarlierMessages,
    }),
    [
      messages,
      historyQuery.isPending,
      historyQuery.error,
      historyQuery.hasNextPage,
      isLoadingEarlierMessages,
      streamStatus,
      sendMessage,
      stopGeneration,
      isAwaitingReply,
      loadEarlierMessages,
    ],
  );
}
