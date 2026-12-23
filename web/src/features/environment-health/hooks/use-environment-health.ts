import { useIsFetching, useQuery, useQueryClient } from "@tanstack/react-query";
import type { z } from "zod";

import { api } from "@/shared/api";

import {
  AgentsHealthSchema,
  EnvironmentHealthSchema,
  EnvironmentStatusSchema,
  StorageHealthSchema,
  WorkloadsHealthSchema,
} from "../schemas";
import { ENVIRONMENT_HEALTH_REFETCH_MS, environmentHealthKey, type HealthPart } from "../utils";

const URL = "/api/v1/platform/environment-health";

/** One part of the page, from its own endpoint, so it waits for nothing the others show. */
function useHealthPart<T>(part: HealthPart, schema: z.ZodType<T>) {
  // eslint-disable-next-line @tanstack/query/exhaustive-deps -- each part has one schema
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
    error: query.error,
    refetch: query.refetch,
  };
}

/** The capacity, services and alerts of the namespace the platform runs in. Platform Administrators only. */
export const useEnvironmentHealth = () => useHealthPart("overview", EnvironmentHealthSchema);
/** The overall level and the parts that need a look: the slowest request, so the overview never waits for it. */
export const useEnvironmentStatus = () => useHealthPart("status", EnvironmentStatusSchema);
export const useAgentsHealth = () => useHealthPart("agents", AgentsHealthSchema);
export const useWorkloadsHealth = () => useHealthPart("workloads", WorkloadsHealthSchema);
export const useStorageHealth = () => useHealthPart("storage", StorageHealthSchema);

/** Reloads every part on screen, the level included, and says whether any is still loading. */
export function useRefreshEnvironmentHealth() {
  const queryClient = useQueryClient();
  const fetching = useIsFetching({ queryKey: environmentHealthKey.all });
  return {
    isFetching: fetching > 0,
    // Only the parts on screen are asked again; the others are marked stale for their next visit.
    refresh: () => queryClient.invalidateQueries({ queryKey: environmentHealthKey.all }),
  };
}
