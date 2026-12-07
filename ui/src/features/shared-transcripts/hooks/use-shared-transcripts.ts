"use client";

import { keepPreviousData, useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "@/shared/api";
import { useOrganizationApiBase } from "@/features/organizations/hooks/use-organization-api-base";

import { isRetryable } from "../request-errors";
import {
  SharedTranscriptCreatedSchema,
  SharedTranscriptPageSchema,
  SharedTranscriptPreviewSchema,
  SharedTranscriptSchema,
  SharedTranscriptTakenDownSchema,
  type ShareSelection,
  type ShareSource,
  type SharedTranscriptPage,
  type SharedTranscriptPreviewCursor,
  type SharedTranscript,
  type SharedTranscriptCreated,
  type SharedTranscriptTab,
  type SharedTranscriptTakenDown,
} from "../schemas";

export const sharedTranscriptsKey = {
  // Every page of the Settings list; a change refreshes these, never an open preview.
  lists: (orgApiBase: string) => ["shared-transcripts", orgApiBase, "list"] as const,
  list: (orgApiBase: string, page: number, agentId: string | undefined, tab: SharedTranscriptTab, query: string) =>
    ["shared-transcripts", orgApiBase, "list", agentId ?? "organization", tab, query, page] as const,
  preview: (orgApiBase: string, agentId: string, source: ShareSource) =>
    ["shared-transcripts", orgApiBase, "preview", agentId, source] as const,
  // Creating a link, so the dialog can tell one is in flight.
  create: ["shared-transcripts", "create"] as const,
};

export const SHARED_TRANSCRIPTS_PAGE_SIZE = 25;

/**
 * The Organization's shares for an Owner or Admin, the caller's own for a Member; or,
 * given an Agent, every share of that Agent for its Agent Owners.
 */
export function useSharedTranscripts(
  page: number,
  agentId: string | undefined,
  { tab, query }: { tab: SharedTranscriptTab; query: string },
) {
  const orgApiBase = useOrganizationApiBase();
  return useQuery({
    queryKey: sharedTranscriptsKey.list(orgApiBase, page, agentId, tab, query),
    queryFn: async () => {
      const path = agentId ? `${orgApiBase}/agents/${agentId}/shared-transcripts` : `${orgApiBase}/shared-transcripts`;
      const response = await api.get<SharedTranscriptPage>(path, {
        params: { page, page_size: SHARED_TRANSCRIPTS_PAGE_SIZE, status: tab, ...(query ? { q: query } : {}) },
        schema: SharedTranscriptPageSchema,
      });
      return response.data;
    },
    enabled: !!orgApiBase,
    placeholderData: keepPreviousData,
  });
}

/**
 * The messages as they would be shared, read fresh each time the Share dialog opens. A
 * Conversation comes a page at a time, latest first; `fetchNextPage` loads the page
 * before the earliest one loaded. A Web Chat thread comes whole.
 */
export function useSharePreview(agentId: string, source: ShareSource, enabled: boolean) {
  const orgApiBase = useOrganizationApiBase();
  return useInfiniteQuery({
    queryKey: sharedTranscriptsKey.preview(orgApiBase, agentId, source),
    initialPageParam: null as SharedTranscriptPreviewCursor | null,
    // Closing the dialog drops the query, which aborts a request still on its way.
    queryFn: async ({ pageParam, signal }) => {
      // Query params are not decamelized by the API client, so they are written in snake_case.
      const response =
        source.kind === "WEB_CHAT_THREAD"
          ? await api.get(`${orgApiBase}/agents/${agentId}/shared-transcripts/preview`, {
              params: { thread_id: source.threadId },
              schema: SharedTranscriptPreviewSchema,
              signal,
            })
          : await api.get(`${orgApiBase}/agents/${agentId}/shared-transcripts/conversation-preview`, {
              params: {
                connection_id: source.connectionId,
                channel_id: source.channelId,
                ...(source.threadRootId ? { thread_root_id: source.threadRootId } : {}),
                ...(pageParam
                  ? { before_occurred_at: pageParam.beforeOccurredAt, before_id: pageParam.beforeId }
                  : {}),
              },
              schema: SharedTranscriptPreviewSchema,
              signal,
            });
      return response.data;
    },
    getNextPageParam: (page) => page.nextCursor ?? null,
    enabled: enabled && !!orgApiBase,
    staleTime: 0,
    gcTime: 0,
    // A refetch would reload every page and could reset the sharer's choice.
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    // Once more after a lost connection or a server error, never after a refusal.
    retry: (failures, error) => failures < 1 && isRetryable(error),
  });
}

/** Stops loading the preview's next page, keeping the pages already loaded. */
export function useStopSharePreview(agentId: string, source: ShareSource) {
  const orgApiBase = useOrganizationApiBase();
  const queryClient = useQueryClient();
  return () => queryClient.cancelQueries({ queryKey: sharedTranscriptsKey.preview(orgApiBase, agentId, source) });
}

export function useShareTranscript(agentId: string) {
  const orgApiBase = useOrganizationApiBase();
  const queryClient = useQueryClient();
  return useMutation({
    mutationKey: sharedTranscriptsKey.create,
    // Settled, not only on success: a link may have been made though no answer came back.
    onSettled: () => queryClient.invalidateQueries({ queryKey: sharedTranscriptsKey.lists(orgApiBase) }),
    mutationFn: async ({ title, ...selection }: ShareSelection) => {
      const response = await api.post<SharedTranscriptCreated>(
        `${orgApiBase}/agents/${agentId}/shared-transcripts`,
        { ...selection, ...(title ? { title } : {}) },
        { schema: SharedTranscriptCreatedSchema },
      );
      return response.data;
    },
  });
}

export function useRenameSharedTranscript() {
  const orgApiBase = useOrganizationApiBase();
  const queryClient = useQueryClient();
  return useMutation({
    onSuccess: () => queryClient.invalidateQueries({ queryKey: sharedTranscriptsKey.lists(orgApiBase) }),
    mutationFn: async ({ id, title }: { id: string; title: string }): Promise<SharedTranscript> => {
      const response = await api.patch<SharedTranscript>(
        `${orgApiBase}/shared-transcripts/${id}`,
        { title },
        { schema: SharedTranscriptSchema },
      );
      return response.data;
    },
  });
}

export function useRevokeSharedTranscript() {
  const orgApiBase = useOrganizationApiBase();
  const queryClient = useQueryClient();
  return useMutation({
    onSuccess: () => queryClient.invalidateQueries({ queryKey: sharedTranscriptsKey.lists(orgApiBase) }),
    mutationFn: async (sharedTranscriptId: string) => {
      await api.delete(`${orgApiBase}/shared-transcripts/${sharedTranscriptId}`);
    },
  });
}

/** Reopens a revoked share's same Share Link. A takedown or a deleted Agent's share is refused. */
export function useRestoreSharedTranscript() {
  const orgApiBase = useOrganizationApiBase();
  const queryClient = useQueryClient();
  return useMutation({
    onSuccess: () => queryClient.invalidateQueries({ queryKey: sharedTranscriptsKey.lists(orgApiBase) }),
    mutationFn: async (sharedTranscriptId: string) => {
      await api.post(`${orgApiBase}/shared-transcripts/${sharedTranscriptId}/restore`);
    },
  });
}

/** Platform Administrators only: revoke a Shared Transcript in any Organization from its Share Link. */
export function useTakeDownSharedTranscript() {
  return useMutation({
    mutationFn: async (link: string) => {
      const response = await api.post<SharedTranscriptTakenDown>(
        "/api/v1/platform/shared-transcripts/takedowns",
        { link },
        { schema: SharedTranscriptTakenDownSchema },
      );
      return response.data;
    },
  });
}
