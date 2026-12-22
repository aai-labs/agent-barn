import { useCallback, useMemo } from "react";
import {
  queryOptions,
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
  type InfiniteData,
} from "@tanstack/react-query";
import { camelizeKeys } from "humps";
import { z } from "zod";

import { api } from "@/shared/api";
import { useOrganizationApiBase } from "@/features/organizations/hooks/use-organization-api-base";

import { WebChatThreadSchema, type WebChatThread } from "../schemas";
import { agentsKey } from "../utils";
import { useSseStream } from "./use-sse-stream";

export const WEB_CHAT_THREAD_PAGE_SIZE = 100;

const ThreadsListSchema = z.array(WebChatThreadSchema);

type ThreadPages = InfiniteData<WebChatThread[], string | null>;

/** `live` keeps the list current over the chat-list stream; only one mounted caller should set it. */
export function useWebChatThreads(agentId: string, enabled: boolean, { live = false } = {}) {
  const orgApiBase = useOrganizationApiBase();
  const queryClient = useQueryClient();
  const queryKey = useMemo(() => agentsKey.webChatThreads(agentId), [agentId]);

  const query = useInfiniteQuery({
    queryKey,
    queryFn: async ({ pageParam }) => {
      const response = await api.get<WebChatThread[]>(
        `${orgApiBase}/agents/${agentId}/web-chat/threads`,
        {
          params: {
            limit: WEB_CHAT_THREAD_PAGE_SIZE,
            ...(pageParam ? { before_message_id: pageParam } : {}),
          },
          schema: ThreadsListSchema,
        },
      );
      return response.data;
    },
    initialPageParam: null as string | null,
    getNextPageParam: (page) =>
      page.length < WEB_CHAT_THREAD_PAGE_SIZE ? undefined : (page.at(-1)?.lastMessageId ?? undefined),
    enabled: enabled && !!agentId,
  });

  const threads = useMemo(() => query.data?.pages.flat() ?? [], [query.data]);

  const onStreamLine = useCallback(
    (line: string) => {
      let streamed: WebChatThread[];
      try {
        streamed = ThreadsListSchema.parse(camelizeKeys(JSON.parse(line)));
      } catch {
        return;
      }
      const streamedIds = new Set(streamed.map((t) => t.threadId));
      void queryClient.invalidateQueries({ queryKey: agentsKey.webChatArchivedThreads(agentId), exact: true });
      for (const [threadKey, thread] of queryClient.getQueriesData<WebChatThread>({
        queryKey: agentsKey.webChatThread(agentId),
      })) {
        if (thread && streamedIds.has(thread.threadId)) {
          queryClient.setQueryData<WebChatThread>(threadKey, { ...thread, archived: false });
        } else {
          void queryClient.invalidateQueries({ queryKey: threadKey, exact: true });
        }
      }
      const current = queryClient.getQueryData<ThreadPages>(queryKey);
      if (current && current.pages.length > 1) {
        void queryClient.invalidateQueries({ queryKey, exact: true });
        return;
      }
      const renamedEmpty = (current?.pages[0] ?? []).filter(
        (t) => !t.lastMessageId && !streamedIds.has(t.threadId),
      );
      queryClient.setQueryData<ThreadPages>(queryKey, {
        pages: [[...renamedEmpty, ...streamed]],
        pageParams: [null],
      });
    },
    [agentId, queryClient, queryKey],
  );

  const streamReady = live && enabled && !!agentId && !query.isPending;
  useSseStream({
    url: streamReady ? `${orgApiBase}/agents/${agentId}/web-chat/threads/stream` : null,
    enabled: streamReady,
    onLine: onStreamLine,
  });

  const renameThread = useMutation({
    mutationFn: async ({ threadId, title }: { threadId: string; title: string }) => {
      const response = await api.patch<WebChatThread>(
        `${orgApiBase}/agents/${agentId}/web-chat/threads/${encodeURIComponent(threadId)}`,
        { displayName: title },
        { schema: WebChatThreadSchema },
      );
      return response.data;
    },
    onSuccess: (thread) => {
      queryClient.setQueryData<ThreadPages>(queryKey, (current) => {
        if (!current) return { pages: [[thread]], pageParams: [null] };
        const known = current.pages.some((page) => page.some((t) => t.threadId === thread.threadId));
        if (known) {
          return {
            ...current,
            pages: current.pages.map((page) =>
              page.map((t) => (t.threadId === thread.threadId ? thread : t)),
            ),
          };
        }
        const [first = [], ...rest] = current.pages;
        return { ...current, pages: [[...first, thread], ...rest] };
      });
    },
  });

  const deleteThread = useMutation({
    mutationFn: async (threadId: string) => {
      await api.delete(
        `${orgApiBase}/agents/${agentId}/web-chat/threads/${encodeURIComponent(threadId)}`,
      );
      return threadId;
    },
    onSuccess: (threadId) => {
      queryClient.setQueryData<ThreadPages>(queryKey, (current) =>
        current
          ? { ...current, pages: current.pages.map((page) => page.filter((t) => t.threadId !== threadId)) }
          : current,
      );
      void queryClient.invalidateQueries({ queryKey: agentsKey.webChatArchivedThreads(agentId), exact: true });
      void queryClient.invalidateQueries({ queryKey: agentsKey.webChatThread(agentId) });
    },
  });

  return {
    threads,
    isLoading: query.isPending,
    refetch: query.refetch,
    hasMoreThreads: query.hasNextPage,
    isLoadingMoreThreads: query.isFetchingNextPage,
    loadMoreThreads: () => query.fetchNextPage(),
    renameThread: (threadId: string, title: string) =>
      renameThread.mutateAsync({ threadId, title }),
    deleteThread: (threadId: string) => deleteThread.mutateAsync(threadId),
  };
}

export function webChatThreadQuery(orgApiBase: string, agentId: string, threadId: string) {
  return queryOptions({
    queryKey: agentsKey.webChatThread(agentId, threadId),
    queryFn: async () => {
      const response = await api.get<WebChatThread>(
        `${orgApiBase}/agents/${agentId}/web-chat/threads/${encodeURIComponent(threadId)}/details`,
        { schema: WebChatThreadSchema },
      );
      return response.data;
    },
  });
}

/**
 * One of the caller's chats, read whether or not it is archived. `isKnown` holds only while
 * the last read succeeded and no newer read is running, so a chat that may have been archived
 * elsewhere is not treated as active until it is read again.
 */
export function useWebChatThread(agentId: string, threadId: string) {
  const orgApiBase = useOrganizationApiBase();
  const query = useQuery({
    ...webChatThreadQuery(orgApiBase, agentId, threadId),
    enabled: !!agentId && !!threadId,
    refetchOnMount: "always",
  });
  return {
    isArchived: query.data?.archived ?? false,
    isKnown: query.status === "success" && query.fetchStatus === "idle",
    isLoading: query.isPending,
  };
}

export function useArchivedWebChatThreads(agentId: string, enabled: boolean) {
  const orgApiBase = useOrganizationApiBase();
  const queryClient = useQueryClient();
  const queryKey = agentsKey.webChatArchivedThreads(agentId);

  const query = useInfiniteQuery({
    queryKey,
    queryFn: async ({ pageParam }) => {
      const response = await api.get<WebChatThread[]>(
        `${orgApiBase}/agents/${agentId}/web-chat/threads`,
        {
          params: {
            archived: true,
            limit: WEB_CHAT_THREAD_PAGE_SIZE,
            ...(pageParam ? { before_thread_id: pageParam } : {}),
          },
          schema: ThreadsListSchema,
        },
      );
      return response.data;
    },
    initialPageParam: null as string | null,
    getNextPageParam: (page) =>
      page.length < WEB_CHAT_THREAD_PAGE_SIZE ? undefined : page.at(-1)?.threadId,
    enabled: enabled && !!agentId,
  });

  const archivedThreads = useMemo(() => query.data?.pages.flat() ?? [], [query.data]);

  const restoreThread = useMutation({
    mutationFn: async (threadId: string) => {
      await api.post(
        `${orgApiBase}/agents/${agentId}/web-chat/threads/${encodeURIComponent(threadId)}/restore`,
      );
    },
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey, exact: true }),
        queryClient.invalidateQueries({ queryKey: agentsKey.webChatThreads(agentId), exact: true }),
        queryClient.invalidateQueries({ queryKey: agentsKey.webChatThread(agentId) }),
      ]);
    },
  });

  return {
    archivedThreads,
    isLoading: query.isPending,
    hasMoreArchived: query.hasNextPage,
    isLoadingMoreArchived: query.isFetchingNextPage,
    loadMoreArchived: () => query.fetchNextPage(),
    restoreThread: (threadId: string) => restoreThread.mutateAsync(threadId),
    restoringThreadId: restoreThread.isPending ? restoreThread.variables : undefined,
  };
}
