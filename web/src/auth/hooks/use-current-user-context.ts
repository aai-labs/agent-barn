import { queryOptions, useQuery } from "@tanstack/react-query";

import { api } from "@/shared/api";
import { ApiError } from "@/shared/api/error/errors";
import { isServerUnavailable } from "@/shared/api/error/server-unavailable";
import { WARM_STALE_MS } from "@/shared/query-client";
import { CurrentUserContext, CurrentUserContextSchema } from "../schemas";
import { currentUserContextKey } from "../utils";

/** The refresh got no answer, or "try later": an outage, which says nothing about the session. */
const isOutage = (error: unknown) => error instanceof ApiError && isServerUnavailable(error.status);

/**
 * The session, before the account is asked for. On a slow link a read the server would
 * refuse can instead wait out the client's timeout, so each failure is reported as it is:
 * an outage as the refresh's own error, a refused session as a 401 that sends the visitor
 * to log in. A refusal is tried once more first: a refresh sent while another tab's
 * rotates the shared cookie is refused though the session is fine, and the next one
 * carries the cookie that tab left.
 */
async function settleSession(): Promise<void> {
  try {
    await api.settleSession();
    return;
  } catch (error) {
    if (isOutage(error)) throw error;
  }
  try {
    // The refusal ended the session and dropped its tokens, so this refreshes again.
    await api.settleSession();
  } catch (error) {
    throw isOutage(error) ? error : ApiError.unauthorizedError("Session ended");
  }
}

/** The signed-in account and its Organizations. One definition for the route guards and the hook. */
export const currentUserContextQuery = queryOptions({
  queryKey: currentUserContextKey.details(),
  queryFn: async () => {
    await settleSession();
    return api.get<CurrentUserContext>("/api/v1/auth/me", {
      schema: CurrentUserContextSchema,
    });
  },
  retry: false,
  // `_app.tsx` reads it before the page renders; without this, the layout's own hook
  // mounting a moment later finds it stale and reads it again on every page load.
  staleTime: WARM_STALE_MS,
});

export function useCurrentUserContext() {
  return useQuery(currentUserContextQuery);
}
