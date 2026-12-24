import { getRouteApi } from "@tanstack/react-router";
import { useCallback } from "react";

const agentPage = getRouteApi("/_app/dashboard/$orgId/agents/$id/");

/**
 * The Agent page's address (see the route's `validateSearch`), and a way for a section to
 * change its part of it in place. A change replaces the history entry unless it asks to
 * push one, and never moves the scroll position.
 */
export function useAgentPageSearch() {
  const search = agentPage.useSearch();
  const navigate = agentPage.useNavigate();
  const setSearch = useCallback(
    (patch: Partial<typeof search>, options?: { push?: boolean }) =>
      void navigate({
        search: (prev) => ({ ...prev, ...patch }),
        replace: !options?.push,
        resetScroll: false,
      }),
    [navigate],
  );
  return [search, setSearch] as const;
}
