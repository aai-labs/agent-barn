"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";

import { api } from "@/shared/api";

import { type PlatformOrganization, PlatformOrganizationSchema } from "../schemas";
import { platformOrganizationsKey } from "../utils";

/** Sets how many bots each of an organization's agents may hold; null returns it to its tier's or the default. */
export function useSetBotLimit(organizationId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (botLimit: number | null) =>
      (
        await api.put<PlatformOrganization>(
          `/api/v1/platform/organizations/${organizationId}/bot-limit`,
          { botLimit },
          { schema: PlatformOrganizationSchema },
        )
      ).data,
    onSuccess: (organization) => {
      queryClient.setQueryData(platformOrganizationsKey.detail(organizationId), organization);
    },
  });
}
