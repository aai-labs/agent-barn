"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { agentsKey } from "@/features/agents/utils";
import { api } from "@/shared/api";

import {
  PlatformDefaultModelOptionsSchema,
  PlatformDefaultModelSchema,
  type PlatformDefaultModel,
  type PlatformDefaultModelOptions,
} from "../schemas";
import { agentSettingsKey } from "../utils";

const BASE = "/api/v1/platform/settings/default-model";

export function usePlatformDefaultModel() {
  const client = useQueryClient();
  const setting = useQuery({
    queryKey: agentSettingsKey.platformDefaultModel(),
    queryFn: async () =>
      (await api.get<PlatformDefaultModel>(BASE, { schema: PlatformDefaultModelSchema })).data,
  });
  const models = useQuery({
    queryKey: agentSettingsKey.platformModels(),
    queryFn: async () =>
      (await api.get<PlatformDefaultModelOptions>(`${BASE}/models`, { schema: PlatformDefaultModelOptionsSchema }))
        .data,
  });
  const save = useMutation({
    mutationFn: async (model: string) =>
      (await api.put<PlatformDefaultModel>(BASE, { model }, { schema: PlatformDefaultModelSchema })).data,
    onSuccess: async (data) => {
      client.setQueryData(agentSettingsKey.platformDefaultModel(), data);
      await Promise.all([
        client.invalidateQueries({ queryKey: agentSettingsKey.all }),
        client.invalidateQueries({ queryKey: agentsKey.models() }),
      ]);
    },
  });
  return {
    setting: setting.data,
    isLoadingSetting: setting.isPending,
    settingError: setting.error,
    reloadSetting: setting.refetch,
    availableModels: models.data ?? [],
    isLoadingModels: models.isPending,
    modelsError: models.error,
    reloadModels: models.refetch,
    saveModel: save.mutateAsync,
    isSavingModel: save.isPending,
    saveError: save.error,
    resetSave: save.reset,
  };
}
