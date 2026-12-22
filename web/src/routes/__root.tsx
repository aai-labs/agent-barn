import { createRootRoute, HeadContent, Outlet } from "@tanstack/react-router";
import { NuqsAdapter } from "nuqs/adapters/tanstack-router";

import { NotFound } from "@/components/not-found";
import { RouteErrorState } from "@/components/route-error-state";
import { Toaster } from "@/components/ui/sonner";
import { TooltipProvider } from "@/components/ui/tooltip";
import { AppProvider } from "@/shared/providers/app-provider";
import { QueryProvider } from "@/shared/providers/query-provider";

function RootLayout() {
  return (
    <>
      <HeadContent />
      <NuqsAdapter>
        <QueryProvider>
          <TooltipProvider>
            <AppProvider>
              <Outlet />
            </AppProvider>
            <Toaster />
          </TooltipProvider>
        </QueryProvider>
      </NuqsAdapter>
    </>
  );
}

export const Route = createRootRoute({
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
