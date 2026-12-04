"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";

import { api } from "@/shared/api";

import { SlackLinkRequestSchema, SlackLinkSchema, type SlackLink, type SlackLinkRequest } from "../schemas";
import { slackLinksKey, slackLinksPath } from "./use-slack-links-query";

export function useSlackLinksActions(organizationId: string | null) {
  const queryClient = useQueryClient();
  const path = slackLinksPath(organizationId ?? "");

  // The link's secret goes in the body, never in a URL.
  const lookup = useMutation({
    mutationFn: async (token: string) =>
      (await api.post<SlackLinkRequest>(`${path}/requests/lookup`, { token }, { schema: SlackLinkRequestSchema }))
        .data,
  });

  const confirm = useMutation({
    mutationFn: async (token: string) => (await api.post<SlackLink>(path, { token }, { schema: SlackLinkSchema })).data,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: slackLinksKey.lists() }),
  });

  const unlink = useMutation({
    mutationFn: async (linkId: string) => {
      await api.delete(`${path}/${linkId}`);
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: slackLinksKey.lists() }),
  });

  return { lookup, confirm, unlink };
}
