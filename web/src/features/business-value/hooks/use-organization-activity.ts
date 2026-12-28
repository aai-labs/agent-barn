import { useQuery } from "@tanstack/react-query";

import { useOrganizationContext } from "@/features/organizations/providers/organization-provider";
import { api } from "@/shared/api";

import { OrganizationActivitySchema, type OrganizationActivity } from "../schemas";
import { organizationActivityKey, windowQuery, type KpiWindow } from "../utils";
import { organizationApiBase } from "@/features/organizations/api-base";

export function useOrganizationActivity(range: KpiWindow) {
  const { selectedOrganization } = useOrganizationContext();
  const organizationId = selectedOrganization?.id ?? "";

  const query = useQuery({
    queryKey: organizationActivityKey.list({ scope: { organizationId }, filters: range }),
    queryFn: async () => {
      const response = await api.get<OrganizationActivity>(
        `${organizationApiBase(organizationId)}/value/activity${windowQuery(range)}`,
        {
          schema: OrganizationActivitySchema,
        },
      );
      return response.data;
    },
    enabled: Boolean(organizationId),
  });

  return {
    activity: query.data ?? null,
    isLoadingActivity: query.isPending,
    activityError: query.error,
    refetchActivity: query.refetch,
  };
}
