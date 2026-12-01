"use client";

import { useQuery } from "@tanstack/react-query";

import { api } from "@/shared/api";
import { createQueryKeyStructure } from "@/shared/query-keys";

import { SlackLinkListSchema, type SlackLink } from "../schemas";

export const slackLinksKey = createQueryKeyStructure("slack-links");

export function slackLinksPath(organizationId: string) {
  return `/api/v1/organizations/${organizationId}/slack-links`;
}

/** The signed-in Member's own Slack links in one Organization. */
export function useSlackLinks(organizationId: string | null) {
  const query = useQuery({
    queryKey: slackLinksKey.list({ organizationId }),
    queryFn: async () =>
      (await api.get<SlackLink[]>(slackLinksPath(organizationId ?? ""), { schema: SlackLinkListSchema })).data,
    enabled: Boolean(organizationId),
  });
  return {
    slackLinks: query.data,
    isLoadingSlackLinks: query.isPending,
    error: query.error,
    refetch: query.refetch,
  };
}
