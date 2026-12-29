import { useQuery } from "@tanstack/react-query";
import { z } from "zod";

import { api } from "@/shared/api";

import { SharedCredentialBriefSchema, type SharedCredentialBrief } from "../schemas";
import { sharedCredentialsKey } from "../utils";
import { organizationApiBase } from "@/features/organizations/api-base";
import { useActiveOrganizationId } from "@/features/organizations/hooks/use-active-organization-id";

const BriefsArraySchema = z.array(SharedCredentialBriefSchema);

export function useSharedCredentialBriefs() {
  const organizationId = useActiveOrganizationId();
  const query = useQuery({
    queryKey: sharedCredentialsKey.list({ organizationId, scope: { type: "briefs" } }),
    queryFn: async () => {
      const response = await api.get<SharedCredentialBrief[]>(
        `${organizationApiBase(organizationId)}/shared-credentials/briefs`,
        {
          schema: BriefsArraySchema,
        },
      );
      return response.data;
    },
  });

  return {
    briefs: query.data ?? [],
    isLoading: query.isPending,
    error: query.error,
  };
}
