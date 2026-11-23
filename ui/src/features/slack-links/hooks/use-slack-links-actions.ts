"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";

import { api } from "@/shared/api";

import { SlackLinkCodeSchema, type SlackLinkCode } from "../schemas";
import { slackLinksKey, slackLinksPath } from "./use-slack-links-query";

export function useSlackLinksActions(organizationId: string | null) {
  const queryClient = useQueryClient();

  // A new code makes the Member's previous unused one stop working; the links stay as they are.
  const issueCode = useMutation({
    mutationFn: async () =>
      (
        await api.post<SlackLinkCode>(`${slackLinksPath(organizationId ?? "")}/codes`, undefined, {
          schema: SlackLinkCodeSchema,
        })
      ).data,
  });

  const unlink = useMutation({
    mutationFn: async (linkId: string) => {
      await api.delete(`${slackLinksPath(organizationId ?? "")}/${linkId}`);
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: slackLinksKey.lists() }),
  });

  return { issueCode, unlink };
}
