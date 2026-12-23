import { queryOptions, useQuery } from "@tanstack/react-query";

import { api } from "@/shared/api";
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
});

export function useCurrentUserContext() {
  return useQuery(currentUserContextQuery);
}
