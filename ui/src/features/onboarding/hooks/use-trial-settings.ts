"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "@/shared/api";
import { createQueryKeyStructure } from "@/shared/query-keys";

import { TrialSettingsSchema, type SignupDomainMode, type TrialSettings } from "../schemas";

const BASE = "/api/v1/platform/settings/trial";
const KEY = createQueryKeyStructure("platform-trial-settings").detail("settings");

export type TrialSettingsChanges = Partial<{
  selfSignupEnabled: boolean;
  creditUsd: number;
  agentLimit: number;
  maxActiveTrials: number | null;
  signupDomainMode: SignupDomainMode;
  blockedDomains: string[];
  allowedDomains: string[];
  refusedDomainsMaySubscribe: boolean;
}>;

export function useTrialSettings() {
  const client = useQueryClient();
  const settings = useQuery({
    queryKey: KEY,
    queryFn: async () => (await api.get<TrialSettings>(BASE, { schema: TrialSettingsSchema })).data,
  });
  const save = useMutation({
    // Settings left out stay as they are.
    mutationFn: async (settings: TrialSettingsChanges) =>
      (await api.put<TrialSettings>(BASE, settings, { schema: TrialSettingsSchema })).data,
    onSuccess: (data) => client.setQueryData(KEY, data),
  });
  return {
    trialSettings: settings.data,
    isLoadingTrialSettings: settings.isPending,
    trialSettingsError: settings.error,
    reloadTrialSettings: settings.refetch,
    saveSettings: save.mutateAsync,
    isSaving: save.isPending,
    saveError: save.error,
    resetSave: save.reset,
  };
}
