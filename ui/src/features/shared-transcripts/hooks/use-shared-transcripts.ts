"use client";

import { useMutation, useQuery } from "@tanstack/react-query";

import { api } from "@/shared/api";
import { useOrganizationApiBase } from "@/features/organizations/hooks/use-organization-api-base";

import {
  SharedTranscriptAvailabilitySchema,
  SharedTranscriptCreatedSchema,
  type SharedTranscriptCreated,
} from "../schemas";

export const sharedTranscriptsKey = {
  availability: (orgApiBase: string) => ["shared-transcripts", orgApiBase, "availability"] as const,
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

export function useShareWebChatThread(agentId: string) {
  const orgApiBase = useOrganizationApiBase();
  return useMutation({
    mutationFn: async ({ threadId, title }: { threadId: string; title?: string }) => {
      const response = await api.post<SharedTranscriptCreated>(
        `${orgApiBase}/agents/${agentId}/shared-transcripts`,
        { source: { kind: "WEB_CHAT_THREAD", threadId }, ...(title ? { title } : {}) },
        { schema: SharedTranscriptCreatedSchema },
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
