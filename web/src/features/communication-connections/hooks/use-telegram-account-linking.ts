import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";

import { useOrganizationApiBase } from "@/features/organizations/hooks/use-organization-api-base";
import { useOrganizationContext } from "@/features/organizations/providers/organization-provider";
import { api } from "@/shared/api";
import { createQueryKeyStructure } from "@/shared/query-keys";

import {
  TelegramLinkedAccountSchema,
  TelegramLinkTokenSchema,
  type TelegramLinkedAccount,
  type TelegramLinkToken,
} from "../schemas";
import { organizationApiBase } from "@/features/organizations/api-base";

export const telegramLinkedAccountsKey = createQueryKeyStructure("telegram-linked-accounts");
export const telegramLinkTokenKey = createQueryKeyStructure("telegram-link-token");

// How often to check whether someone pressed Start while a link is open.
const LINK_STATUS_INTERVAL_MS = 2000;

function connectionPath(orgApiBase: string, agentId: string, connectionId: string) {
  return `${orgApiBase}/agents/${agentId}/connections/${connectionId}`;
}

/** The status of one link token. Shared with whoever drops it once the link has run out. */
export const telegramLinkStatusKey = (organizationId: string, agentId: string, connectionId: string, tokenId: string) =>
  telegramLinkTokenKey.detail(`${organizationId}:${agentId}:${connectionId}:${tokenId}`);

export function useTelegramLinkedAccounts(
  agentId: string,
  connectionId: string,
  { whileLinking = false, stopWhenLinked = false }: { whileLinking?: boolean; stopWhenLinked?: boolean } = {},
) {
  const { selectedOrganization } = useOrganizationContext();
  const organizationId = selectedOrganization?.id ?? "";
  const query = useQuery({
    queryKey: telegramLinkedAccountsKey.list({ organizationId, agentId, connectionId }),
    queryFn: async () => {
      const response = await api.get<TelegramLinkedAccount[]>(
        `${connectionPath(organizationApiBase(organizationId), agentId, connectionId)}/telegram-links`,
        { schema: z.array(TelegramLinkedAccountSchema) },
      );
      return response.data;
    },
    enabled: Boolean(organizationId && agentId && connectionId),
    // A pending link lands in this list the moment someone presses Start.
    // Onboarding finishes at the first account; Connection settings can link more.
    refetchInterval: (current) =>
      whileLinking && !(stopWhenLinked && current.state.data?.length) ? LINK_STATUS_INTERVAL_MS : false,
  });
  return { linkedAccounts: query.data ?? [], isLoadingLinkedAccounts: query.isLoading, error: query.error };
}

export function useTelegramLinkStatus(agentId: string, connectionId: string, tokenId: string | null) {
  const { selectedOrganization } = useOrganizationContext();
  const organizationId = selectedOrganization?.id ?? "";
  const queryClient = useQueryClient();
  const query = useQuery({
    queryKey: telegramLinkStatusKey(organizationId, agentId, connectionId, tokenId ?? ""),
    queryFn: async () => {
      const response = await api.get<TelegramLinkToken>(
        `${connectionPath(organizationApiBase(organizationId), agentId, connectionId)}/telegram-link-tokens/${tokenId}`,
        { schema: TelegramLinkTokenSchema },
      );
      if (response.data.status === "linked") {
        // Polling stops at "linked", so refresh the account list exactly once here.
        void queryClient.invalidateQueries({
          queryKey: telegramLinkedAccountsKey.list({ organizationId, agentId, connectionId }),
        });
      }
      return response.data;
    },
    enabled: Boolean(organizationId && agentId && connectionId && tokenId),
    refetchInterval: (current) =>
      current.state.data === undefined || current.state.data.status === "waiting" ? LINK_STATUS_INTERVAL_MS : false,
  });
  return { linkStatus: query.data };
}

export function useTelegramAccountLinkingActions(agentId: string, connectionId: string) {
  const orgApiBase = useOrganizationApiBase();
  const { selectedOrganization } = useOrganizationContext();
  const organizationId = selectedOrganization?.id ?? "";
  const queryClient = useQueryClient();

  const createLink = useMutation({
    mutationFn: async () => {
      const response = await api.post<TelegramLinkToken>(
        `${connectionPath(orgApiBase, agentId, connectionId)}/telegram-link-tokens`,
        undefined,
        { schema: TelegramLinkTokenSchema },
      );
      return response.data;
    },
  });

  const unlink = useMutation({
    mutationFn: async (linkId: string) => {
      await api.delete(`${connectionPath(orgApiBase, agentId, connectionId)}/telegram-links/${linkId}`);
    },
    onSuccess: () =>
      queryClient.invalidateQueries({
        queryKey: telegramLinkedAccountsKey.list({ organizationId, agentId, connectionId }),
      }),
  });

  return { createLink, unlink };
}
