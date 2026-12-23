import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { RouterProvider } from "@tanstack/react-router";

import "@fontsource-variable/geist";
import "@fontsource-variable/geist-mono";

import "./globals.css";
import { router } from "./router";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <RouterProvider router={router} />
  </StrictMode>,
);

/**
 * The pages people go to most, fetched once the first page has settled: the click that
 * opens one then never waits for its code. On the login page this runs while the person
 * types, so the dashboard's code is there when they arrive.
 */
const EAGER_ROUTES = [
  "/_app/dashboard",
  "/_app/dashboard/$orgId",
  "/_app/dashboard/$orgId/",
  "/_app/dashboard/$orgId/agents/",
  "/_app/dashboard/$orgId/agents/$id/",
  "/_app/dashboard/$orgId/agents/$id/configuration",
  "/_app/dashboard/$orgId/workflows",
  "/_app/dashboard/$orgId/tasks",
  "/_app/dashboard/$orgId/activity",
  "/_app/dashboard/$orgId/costs",
  "/_app/dashboard/$orgId/settings/",
] as const;

const whenIdle = window.requestIdleCallback ?? ((run: () => void) => window.setTimeout(run, 1_500));

// Settled means the router has drawn a page and is not on its way to another: a page that
// sends the visitor on at once (an ended session to log in) waits for where they land.
// Started any earlier, on a slow link these downloads hold up that page's own code.
let warming = false;
const stopWaiting = router.subscribe("onResolved", () =>
  whenIdle(() => {
    if (warming || router.state.status !== "idle") return;
    warming = true;
    stopWaiting();
    for (const id of EAGER_ROUTES) void router.loadRouteChunk(router.routesById[id])?.catch(() => {});
  }),
);
