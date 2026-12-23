import type { QueryClient } from "@tanstack/react-query";
import { createRootRouteWithContext, HeadContent, Outlet } from "@tanstack/react-router";
import { lazy, Suspense, useEffect } from "react";
import { NuqsAdapter } from "nuqs/adapters/tanstack-router";

import { NotFound } from "@/components/not-found";
import { RouteErrorState } from "@/components/route-error-state";
import { Toaster } from "@/components/ui/sonner";
import { TooltipProvider } from "@/components/ui/tooltip";
import { initStoreSync } from "@/features/organizations/stores/init-store-sync";

/** What every route can reach in `beforeLoad` and `loader`. */
export interface RouterContext {
  queryClient: QueryClient;
}

// Development only: neither panel is part of a production build.
const Devtools = import.meta.env.DEV
  ? lazy(async () => {
      const [{ TanStackRouterDevtools }, { ReactQueryDevtools }] = await Promise.all([
        import("@tanstack/react-router-devtools"),
        import("@tanstack/react-query-devtools"),
      ]);
      return {
        default: () => (
          <>
            <TanStackRouterDevtools position="bottom-right" />
            <ReactQueryDevtools buttonPosition="bottom-left" />
          </>
        ),
      };
    })
  : null;

function RootLayout() {
  useEffect(() => {
    initStoreSync();
  }, []);

  return (
    <>
      <HeadContent />
      <NuqsAdapter>
        <TooltipProvider>
          <Outlet />
          <Toaster />
        </TooltipProvider>
      </NuqsAdapter>
      {Devtools && (
        <Suspense>
          <Devtools />
        </Suspense>
      )}
    </>
  );
}

export const Route = createRootRouteWithContext<RouterContext>()({
  head: () => ({ meta: [{ title: "Agent Barn" }] }),
  component: RootLayout,
  notFoundComponent: NotFound,
  errorComponent: ({ error, reset }) => (
    <RouteErrorState
      error={error instanceof Error ? error : new Error(String(error))}
      reset={reset}
      title="We couldn't load this page"
      description="A page-level request failed before the app could finish rendering."
      className="min-h-svh"
    />
  ),
});
