"use client";

import { useCallback, useMemo, useRef, useState } from "react";
import {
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

type MessagePages = InfiniteData<WebChatMessage[], string | null>;

const UNSETTLED_STATUSES = new Set(["PENDING", "PROCESSING"]);

function streamFromId(current: MessagePages | undefined, postedOnly: ReadonlySet<string>) {
  const messages = [...(current?.pages ?? [])].reverse().flat();
  const seen = messages
    .filter((message) => !postedOnly.has(message.id))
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

function withMessage(current: MessagePages | undefined, message: WebChatMessage): MessagePages {
  if (!current) return { pages: [[message]], pageParams: [null] };
  for (const [pageIndex, page] of current.pages.entries()) {
    const index = page.findIndex((item) => item.id === message.id);
    if (index === -1) continue;
    if (sameMessageState(page[index], message)) return current;
    const pages = current.pages.map((candidate, i) =>
      i === pageIndex ? candidate.map((item, j) => (j === index ? message : item)) : candidate,
    );
    return { ...current, pages };
  }
  const [newest = [], ...older] = current.pages;
  return { ...current, pages: [[...newest, message], ...older] };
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

  const postedOnly = useRef(new Set<string>());

  const fetchPage = useCallback(
    async (beforeId: string | null) => {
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
      for (const message of response.data) postedOnly.current.delete(message.id);
      return response.data;
    },
    [orgApiBase, agentId, threadId],
  );

  const historyQuery = useInfiniteQuery({
    queryKey,
    queryFn: ({ pageParam }) => fetchPage(pageParam),
    initialPageParam: null as string | null,
    getNextPageParam: (page) =>
      page.length < WEB_CHAT_MESSAGE_PAGE_SIZE ? undefined : page[0]?.id,
    enabled: enabled && !!agentId && !!threadId,
    staleTime: Infinity,
  });

  const messages = useMemo(
    () => [...(historyQuery.data?.pages ?? [])].reverse().flat(),
    [historyQuery.data],
  );

  const appendMessage = useCallback(
    (message: WebChatMessage) => {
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

  const sendMessage = useCallback(
    async (text: string, approvalId?: string, attachmentIds?: string[]) => {
      const message = await sendMutation.mutateAsync({ text, approvalId, attachmentIds });
      const known = queryClient.getQueryData<MessagePages>(queryKey)?.pages.some((page) =>
        page.some((item) => item.id === message.id),
      );
      if (!known) postedOnly.current.add(message.id);
      appendMessage(message);
    },
    [appendMessage, queryClient, queryKey, sendMutation],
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

  const stopGeneration = useCallback(async () => {
    await stopMutation.mutateAsync();
  }, [stopMutation]);

  const [isLoadingEarlierMessages, setLoadingEarlierMessages] = useState(false);
  const loadEarlierMessages = useCallback(async () => {
    const beforeId = queryClient.getQueryData<MessagePages>(queryKey)?.pages.at(-1)?.[0]?.id;
    if (!beforeId) return;
    setLoadingEarlierMessages(true);
    try {
      const page = await fetchPage(beforeId);
      queryClient.setQueryData<MessagePages>(queryKey, (current) => withOlderPage(current, beforeId, page));
    } finally {
      setLoadingEarlierMessages(false);
    }
  }, [fetchPage, queryClient, queryKey]);

  const streamReady = enabled && !!agentId && !!threadId && !historyQuery.isPending;

  const onStreamLine = useCallback(
    (line: string) => {
      try {
        const parsed = WebChatMessageSchema.parse(camelizeKeys(JSON.parse(line)));
        postedOnly.current.delete(parsed.id);
        appendMessage(parsed);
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
    const fromId = streamFromId(queryClient.getQueryData<MessagePages>(queryKey), postedOnly.current);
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
