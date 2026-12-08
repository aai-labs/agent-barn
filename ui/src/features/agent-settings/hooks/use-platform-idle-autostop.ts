"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "@/shared/api";

import { PlatformIdleAutostopSchema, type PlatformIdleAutostop } from "../schemas";
import { agentSettingsKey } from "../utils";

const PATH = "/api/v1/platform/settings/idle-autostop";

/** Idle autostop for every organization, for Platform Administrators. */
export function usePlatformIdleAutostop() {
  const client = useQueryClient();
  const query = useQuery({
    queryKey: agentSettingsKey.platformIdleAutostop(),
    queryFn: async () => (await api.get<PlatformIdleAutostop>(PATH, { schema: PlatformIdleAutostopSchema })).data,
  });
  const save = useMutation({
    mutationFn: async (data: { enabled: boolean; maxIdleDays: number }) =>
      (await api.put<PlatformIdleAutostop>(PATH, data, { schema: PlatformIdleAutostopSchema })).data,
    onSuccess: async (data) => {
      client.setQueryData(agentSettingsKey.platformIdleAutostop(), data);
      // Every organization's effective policy moves with it.
      await client.invalidateQueries({ queryKey: agentSettingsKey.all });
    },
  });
  return {
    settings: query.data,
    isLoading: query.isPending,
    error: query.error,
    refetch: query.refetch,
    save: save.mutateAsync,
    isSaving: save.isPending,
    saveError: save.error,
    resetSave: save.reset,
  };
}
