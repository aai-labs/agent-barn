import { queryOptions, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "@/shared/api";
import { createQueryKeyStructure } from "@/shared/query-keys";

import { OnboardingSchema, type Onboarding } from "../schemas";

const BASE = "/api/v1/onboarding";
// Account-scoped: onboarding belongs to the signed-in user, not the active organization.
const keys = createQueryKeyStructure("onboarding");
const KEY = keys.detail("current");

/** Where the signed-in user is in onboarding. One definition for the route guards and the hook. */
export const onboardingQuery = queryOptions({
  queryKey: KEY,
  queryFn: async () => (await api.get<Onboarding>(BASE, { schema: OnboardingSchema })).data,
});

export function useOnboarding({ enabled = true }: { enabled?: boolean } = {}) {
  const query = useQuery({ ...onboardingQuery, enabled });
  return {
    onboarding: query.data,
    isLoadingOnboarding: query.isPending && enabled,
    onboardingError: query.error,
    reloadOnboarding: query.refetch,
  };
}

export function useOnboardingActions() {
  const client = useQueryClient();
  const setUpAgent = useMutation({
    mutationFn: async () => (await api.post<Onboarding>(`${BASE}/agent`, undefined, { schema: OnboardingSchema })).data,
    onSuccess: (data) => client.setQueryData(KEY, data),
    // Setup can fail after creating the Agent. Recover its ID for Web Chat and deferral.
    onError: () => client.invalidateQueries({ queryKey: KEY }),
  });
  const complete = useMutation({
    mutationFn: async () => {
      await api.post(`${BASE}/complete`);
    },
    onSuccess: () => client.invalidateQueries({ queryKey: KEY }),
  });
  return { setUpAgent, complete };
}
