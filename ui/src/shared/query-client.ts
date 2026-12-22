import { QueryClient, type FetchQueryOptions, type QueryKey } from "@tanstack/react-query";

/** The app's one query cache: read by components through the provider, and by route loaders. */
export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      refetchOnWindowFocus: false,
    },
  },
});

/** How long a read counts as fresh, so a page mounting right after its route warmed it does not ask again. */
export const WARM_STALE_MS = 5_000;

/**
 * Starts a route's reads before its page renders: on a link's hover, and alongside the
 * page's code on a navigation or a reload. Never waited on, and never an error: the page's
 * own hook reads the same key and reports what happened.
 */
export function warm<TData, TKey extends QueryKey>(query: FetchQueryOptions<TData, Error, TData, TKey>): void {
  void queryClient.prefetchQuery({ ...query, staleTime: WARM_STALE_MS });
}
