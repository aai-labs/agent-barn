"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "@/shared/api";
import { useOrganizationApiBase } from "@/features/organizations/hooks/use-organization-api-base";

import {
  SharedTranscriptCreatedSchema,
  SharedTranscriptPageSchema,
  SharedTranscriptPreviewSchema,
  SharedTranscriptSchema,
  type ShareSelection,
  type SharedTranscriptPage,
  type SharedTranscript,
  type SharedTranscriptCreated,
} from "../schemas";

export const sharedTranscriptsKey = {
  all: (orgApiBase: string) => ["shared-transcripts", orgApiBase] as const,
  list: (orgApiBase: string, page: number) => ["shared-transcripts", orgApiBase, "list", page] as const,
  preview: (orgApiBase: string, agentId: string, threadId: string) =>
    ["shared-transcripts", orgApiBase, "preview", agentId, threadId] as const,
};

export const SHARED_TRANSCRIPTS_PAGE_SIZE = 25;

/** The Organization's shares for an Owner or Admin; the caller's own for a Member. */
export function useSharedTranscripts(page: number) {
  const orgApiBase = useOrganizationApiBase();
  return useQuery({
    queryKey: sharedTranscriptsKey.list(orgApiBase, page),
    queryFn: async () => {
      const response = await api.get<SharedTranscriptPage>(`${orgApiBase}/shared-transcripts`, {
        params: { page, page_size: SHARED_TRANSCRIPTS_PAGE_SIZE },
        schema: SharedTranscriptPageSchema,
      });
      return response.data;
    },
    enabled: !!orgApiBase,
    placeholderData: keepPreviousData,
  });
}

/** The thread as it would be shared, read fresh each time the Share dialog opens. */
export function useSharePreview(agentId: string, threadId: string, enabled: boolean) {
  const orgApiBase = useOrganizationApiBase();
  return useQuery({
    queryKey: sharedTranscriptsKey.preview(orgApiBase, agentId, threadId),
    queryFn: async () => {
      const response = await api.get(`${orgApiBase}/agents/${agentId}/shared-transcripts/preview`, {
        params: { thread_id: threadId },
        schema: SharedTranscriptPreviewSchema,
      });
      return response.data;
    },
    enabled: enabled && !!orgApiBase,
    staleTime: 0,
    gcTime: 0,
  });
}

export function useShareWebChatThread(agentId: string) {
  const orgApiBase = useOrganizationApiBase();
  const queryClient = useQueryClient();
  return useMutation({
    onSuccess: () => queryClient.invalidateQueries({ queryKey: sharedTranscriptsKey.all(orgApiBase) }),
    mutationFn: async ({ threadId, title, ...selection }: ShareSelection) => {
      const response = await api.post<SharedTranscriptCreated>(
        `${orgApiBase}/agents/${agentId}/shared-transcripts`,
        { source: { kind: "WEB_CHAT_THREAD", threadId }, ...selection, ...(title ? { title } : {}) },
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
    onSuccess: () => queryClient.invalidateQueries({ queryKey: sharedTranscriptsKey.all(orgApiBase) }),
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
    onSuccess: () => queryClient.invalidateQueries({ queryKey: sharedTranscriptsKey.all(orgApiBase) }),
    mutationFn: async (sharedTranscriptId: string) => {
      await api.delete(`${orgApiBase}/shared-transcripts/${sharedTranscriptId}`);
    },
  });
}
