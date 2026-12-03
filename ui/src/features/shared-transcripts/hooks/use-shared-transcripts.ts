"use client";

import { useMutation, useQuery } from "@tanstack/react-query";

import { api } from "@/shared/api";
import { useOrganizationApiBase } from "@/features/organizations/hooks/use-organization-api-base";

import {
  SharedTranscriptAvailabilitySchema,
  SharedTranscriptCreatedSchema,
  SharedTranscriptPreviewSchema,
  SharedTranscriptSchema,
  type ShareSelection,
  type SharedTranscript,
  type SharedTranscriptCreated,
} from "../schemas";

export const sharedTranscriptsKey = {
  availability: (orgApiBase: string) => ["shared-transcripts", orgApiBase, "availability"] as const,
  preview: (orgApiBase: string, agentId: string, threadId: string) =>
    ["shared-transcripts", orgApiBase, "preview", agentId, threadId] as const,
};

/** Whether this Installation lets the current Organization share at all. */
export function useSharedTranscriptAvailability() {
  const orgApiBase = useOrganizationApiBase();
  const query = useQuery({
    queryKey: sharedTranscriptsKey.availability(orgApiBase),
    queryFn: async () => {
      const response = await api.get(`${orgApiBase}/shared-transcripts/availability`, {
        schema: SharedTranscriptAvailabilitySchema,
      });
      return response.data.available;
    },
    enabled: !!orgApiBase,
    staleTime: 5 * 60 * 1000,
  });
  return { isSharingAvailable: query.data ?? false };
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
  return useMutation({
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
  return useMutation({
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
  return useMutation({
    mutationFn: async (sharedTranscriptId: string) => {
      await api.delete(`${orgApiBase}/shared-transcripts/${sharedTranscriptId}`);
    },
  });
}
