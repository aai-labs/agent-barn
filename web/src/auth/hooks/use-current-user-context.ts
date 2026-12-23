import { queryOptions, useQuery } from "@tanstack/react-query";

import { api } from "@/shared/api";
import { WARM_STALE_MS } from "@/shared/query-client";
import { CurrentUserContext, CurrentUserContextSchema } from "../schemas";
import { currentUserContextKey } from "../utils";

/** The signed-in account and its Organizations. One definition for the route guards and the hook. */
export const currentUserContextQuery = queryOptions({
  queryKey: currentUserContextKey.details(),
  queryFn: () =>
    api.get<CurrentUserContext>("/api/v1/auth/me", {
      schema: CurrentUserContextSchema,
    }),
  retry: false,
  // `_app.tsx` reads it before the page renders; without this, the layout's own hook
  // mounting a moment later finds it stale and reads it again on every page load.
  staleTime: WARM_STALE_MS,
});

export function useCurrentUserContext() {
  return useQuery(currentUserContextQuery);
}
