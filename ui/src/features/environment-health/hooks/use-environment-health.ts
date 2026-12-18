"use client";

import { useQuery } from "@tanstack/react-query";
import type { z } from "zod";

import { api } from "@/shared/api";

import {
  AgentsHealthSchema,
  EnvironmentHealthSchema,
  StorageHealthSchema,
  WorkloadsHealthSchema,
  type HealthSection,
} from "../schemas";
import { ENVIRONMENT_HEALTH_REFETCH_MS, environmentHealthKey } from "../utils";

const URL = "/api/v1/platform/environment-health";

/** One part of the page, from its own endpoint, so it waits for nothing the others show. */
function useHealthPart<T>(part: HealthSection | "overview", schema: z.ZodType<T>) {
  const query = useQuery({
    queryKey: environmentHealthKey.section(part),
    queryFn: async () => {
      const response = await api.get<T>(part === "overview" ? URL : `${URL}/${part}`, { schema });
      return response.data;
    },
    refetchInterval: ENVIRONMENT_HEALTH_REFETCH_MS,
  });

  return {
    health: query.data ?? null,
    isLoadingHealth: query.isPending,
    isFetching: query.isFetching,
    error: query.error,
    refetch: query.refetch,
  };
}

/** The health and capacity of the namespace the platform runs in. Platform Administrators only. */
export const useEnvironmentHealth = () => useHealthPart("overview", EnvironmentHealthSchema);
export const useAgentsHealth = () => useHealthPart("agents", AgentsHealthSchema);
export const useWorkloadsHealth = () => useHealthPart("workloads", WorkloadsHealthSchema);
export const useStorageHealth = () => useHealthPart("storage", StorageHealthSchema);
