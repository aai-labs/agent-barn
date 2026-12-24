import {
  QueryClient,
  type FetchInfiniteQueryOptions,
  type FetchQueryOptions,
  type QueryKey,
} from "@tanstack/react-query";

/** The app's one query cache: the router carries it in its context for loaders and guards, and provides it to components. */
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
export function warm<TData, TKey extends QueryKey>(
  client: QueryClient,
  query: FetchQueryOptions<TData, Error, TData, TKey>,
): void {
  void client.prefetchQuery({ ...query, staleTime: WARM_STALE_MS });
}

/** `warm` for a paged read: its first page. A read that sets its own `staleTime` keeps it. */
export function warmPaged<TData, TKey extends QueryKey, TPageParam>(
  client: QueryClient,
  query: FetchInfiniteQueryOptions<TData, Error, TData, TKey, TPageParam>,
): void {
  void client.prefetchInfiniteQuery({ staleTime: WARM_STALE_MS, ...query });
}
