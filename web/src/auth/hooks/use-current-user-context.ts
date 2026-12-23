import { queryOptions, useQuery } from "@tanstack/react-query";

import { useAuthStore } from "@/auth/providers/auth-store";
import { api } from "@/shared/api";
import { ApiError } from "@/shared/api/error/errors";
import { CurrentUserContext, CurrentUserContextSchema } from "../schemas";
import { currentUserContextKey } from "../utils";

/** The signed-in account and its Organizations. One definition for the route guards and the hook. */
export const currentUserContextQuery = queryOptions({
  queryKey: currentUserContextKey.details(),
  queryFn: async () => {
    // The session first. When the server refuses the refresh nobody is signed in, and the
    // account read would only be refused too: on a slow link it can instead wait out the
    // client's timeout and look like an outage.
    await api.getAuthHeaders();
    if (useAuthStore.getState().isSessionExpired) throw ApiError.unauthorizedError("Session ended");
    return api.get<CurrentUserContext>("/api/v1/auth/me", {
      schema: CurrentUserContextSchema,
    });
  },
  retry: false,
});

export function useCurrentUserContext() {
  return useQuery(currentUserContextQuery);
}
