import { QueryClientProvider } from "@tanstack/react-query";
import { createRouter } from "@tanstack/react-router";

import { PAGE_SCROLL_SELECTOR } from "@/features/navigation/page-scroll";
import { queryClient } from "@/shared/query-client";

import { routeTree } from "./routeTree.gen";

/**
 * The address keeps plain text: `?thread=123&page=2&bots=a,b`. The router's default writes
 * JSON, which would quote ids that look like numbers and rewrite links people already hold.
 * Each route's `validateSearch` turns the text into typed values (see `shared/search.ts`).
 */
function parseSearch(searchStr: string): Record<string, string> {
  const search: Record<string, string> = {};
  // A key given more than once keeps its first value: lists are one comma-joined value.
  for (const [key, value] of new URLSearchParams(searchStr)) search[key] ??= value;
  return search;
}

function stringifySearch(search: Record<string, unknown>): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(search)) {
    if (value === undefined || value === null || value === "") continue;
    if (Array.isArray(value)) {
      if (value.length > 0) params.set(key, value.join(","));
    } else params.set(key, typeof value === "string" ? value : JSON.stringify(value));
  }
  const query = params.toString();
  return query ? `?${query}` : "";
}

/** The routes that render a page: those with no routes beneath them. Filled once the router exists. */
const pageRouteIds = new Set<string>();

export const router = createRouter({
  routeTree,
  // Loaders and guards read and fill the same cache the components subscribe to.
  context: { queryClient },
  Wrap: ({ children }) => <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>,
  parseSearch,
  stringifySearch,
  // Hovering or touching a link loads the route's code before the click.
  defaultPreload: "intent",
  // Server data belongs to TanStack Query, which decides its own freshness.
  defaultPreloadStaleTime: 0,
  scrollRestoration: true,
  // On desktop the page column scrolls, not the window; a new page starts at its top.
  scrollToTopSelectors: [PAGE_SCROLL_SELECTOR],
  // A page starts fresh when its address names another thing (another Agent, another
  // skill): pages keep per-thing state in component state. Layouts, such as the
  // dashboard shell, stay mounted.
  defaultRemountDeps: ({ routeId, params }) => (pageRouteIds.has(routeId) ? params : undefined),
});

for (const route of Object.values(router.routesById)) {
  if (!route.children) pageRouteIds.add(route.id);
}

declare module "@tanstack/react-router" {
  interface Register {
    router: typeof router;
  }
}
