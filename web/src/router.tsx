import { QueryClientProvider } from "@tanstack/react-query";
import { createRouter } from "@tanstack/react-router";

import { queryClient } from "@/shared/query-client";

import { routeTree } from "./routeTree.gen";

/**
 * Search params stay plain strings, as the pages and nuqs read them. The router's default
 * JSON-parses each value, which would turn `?thread=123` into a number and rewrite ids
 * and quoted values in the address.
 */
function parseSearch(searchStr: string): Record<string, string | string[]> {
  const search: Record<string, string | string[]> = {};
  for (const [key, value] of new URLSearchParams(searchStr)) {
    const current = search[key];
    if (current === undefined) search[key] = value;
    else if (Array.isArray(current)) current.push(value);
    else search[key] = [current, value];
  }
  return search;
}

function stringifySearch(search: Record<string, unknown>): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(search)) {
    if (value === undefined || value === null) continue;
    for (const item of Array.isArray(value) ? value : [value]) {
      params.append(key, typeof item === "string" ? item : JSON.stringify(item));
    }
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
