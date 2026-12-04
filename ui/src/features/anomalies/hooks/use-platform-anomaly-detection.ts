"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "@/shared/api";

import { PlatformAnomalySettingsSchema, type PlatformAnomalySettings } from "../schemas";
import { anomaliesKey } from "../utils";

const PATH = "/api/v1/platform/settings/anomaly-detection";

/** Whether unusual activity checks are on for the platform, for Platform Administrators. */
export function usePlatformAnomalyDetection() {
  const queryClient = useQueryClient();
  const query = useQuery({
    queryKey: anomaliesKey.platform(),
    queryFn: async () => {
      const response = await api.get<PlatformAnomalySettings>(PATH, { schema: PlatformAnomalySettingsSchema });
      return response.data;
    },
  });
  const update = useMutation({
    mutationFn: async (enabled: boolean) => {
      const response = await api.put<PlatformAnomalySettings>(
        PATH,
        { enabled },
        { schema: PlatformAnomalySettingsSchema },
      );
      return response.data;
    },
    onSuccess: (settings) => {
      queryClient.setQueryData(anomaliesKey.platform(), settings);
      // Every Organization's unusual activity appears or goes with it.
      void queryClient.invalidateQueries({ queryKey: anomaliesKey.all });
    },
  });

  return {
    settings: query.data,
    isLoading: query.isPending,
    error: query.error,
    refetch: query.refetch,
    setEnabled: update.mutate,
    isSaving: update.isPending,
    pendingEnabled: update.isPending ? update.variables : undefined,
    saveError: update.error,
  };
}
