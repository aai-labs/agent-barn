"use client";

import { useMemo } from "react";
import {
  useInfiniteQuery,
  useMutation,
  useQueryClient,
  type InfiniteData,
} from "@tanstack/react-query";
import { z } from "zod";

import { api } from "@/shared/api";
import { useOrganizationApiBase } from "@/features/organizations/hooks/use-organization-api-base";

import { WebChatThreadSchema, type WebChatThread } from "../schemas";
import { agentsKey } from "../utils";

export const WEB_CHAT_THREAD_PAGE_SIZE = 100;

const ThreadsListSchema = z.array(WebChatThreadSchema);

type ThreadPages = InfiniteData<WebChatThread[], string | null>;

export function useWebChatThreads(agentId: string, enabled: boolean) {
  const orgApiBase = useOrganizationApiBase();
  const queryClient = useQueryClient();
  const queryKey = agentsKey.webChatThreads(agentId);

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
