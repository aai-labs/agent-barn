"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "@/shared/api";
import { ApiError } from "@/shared/api/error/errors";
import { useOrganizationApiBase } from "@/features/organizations/hooks/use-organization-api-base";
import { useOrganizationContext } from "@/features/organizations/providers/organization-provider";

import {
  AnomalyDetectionSettingsSchema,
  type AnomalyDetectionChange,
  type AnomalyDetectionSettings,
} from "../schemas";
import { anomaliesKey } from "../utils";

/** The API answers 404 while unusual activity checks are off for the platform. */
function isUnavailable(error: unknown): boolean {
  return error instanceof ApiError && error.status === 404;
}

/**
 * Whether the active Organization checks its Agents for unusual activity, and emails what
 * is flagged. `unavailable` while the checks are off for the platform, which is not an error.
 */
export function useAnomalyDetection({ enabled = true }: { enabled?: boolean } = {}) {
  const { selectedOrganization } = useOrganizationContext();
  const organizationId = selectedOrganization?.id ?? "";
  // Not `useOrganizationApiBase`, which throws without an Organization: the rail asks on
  // every page, including those with none, where the query below stays off.
  const orgApiBase = `/api/v1/organizations/${organizationId}`;

  const query = useQuery({
    queryKey: anomaliesKey.detection(organizationId),
    queryFn: async () => {
      const response = await api.get<AnomalyDetectionSettings>(`${orgApiBase}/anomaly-detection`, {
        schema: AnomalyDetectionSettingsSchema,
      });
      return response.data;
    },
    enabled: enabled && Boolean(organizationId),
    retry: (failures, error) => !isUnavailable(error) && failures < 3,
  });
  const unavailable = isUnavailable(query.error);

  return {
    settings: query.data,
    unavailable,
    isLoading: query.isPending,
    error: unavailable ? null : query.error,
    refetch: query.refetch,
  };
}

export function useUpdateAnomalyDetection() {
  const orgApiBase = useOrganizationApiBase();
  const { selectedOrganization } = useOrganizationContext();
  const queryClient = useQueryClient();
  const organizationId = selectedOrganization?.id ?? "";

  return useMutation({
    mutationFn: async (change: AnomalyDetectionChange) => {
      const response = await api.put<AnomalyDetectionSettings>(
        `${orgApiBase}/anomaly-detection`,
        change,
        { schema: AnomalyDetectionSettingsSchema },
      );
      return response.data;
    },
    onSuccess: (settings) => {
      queryClient.setQueryData(anomaliesKey.detection(organizationId), settings);
      // Each Agent's Unusual activity tab says whether checks are on.
      void queryClient.invalidateQueries({ queryKey: anomaliesKey.all });
    },
  });
}
