import { CatchBoundary, createFileRoute, Outlet, useLocation, type ErrorComponentProps } from "@tanstack/react-router";

import { RouteErrorState } from "@/components/route-error-state";
import { AppShell } from "@/features/navigation/components/app-shell";

function PageError({ error, reset }: ErrorComponentProps) {
  return (
    <RouteErrorState
      error={error instanceof Error ? error : new Error(String(error))}
      reset={reset}
      title="We couldn't load this dashboard page"
      description="A page-level request failed before the dashboard content could load."
      className="min-h-[calc(100svh-4rem)]"
    />
  );
}

function DashboardLayout() {
  const pathname = useLocation({ select: (location) => location.pathname });
  return (
    <AppShell>
      {/* A page that fails is replaced inside the shell, so the way out stays on screen.
          The route's own errorComponent only catches a failure of the shell itself. */}
      <CatchBoundary getResetKey={() => pathname} errorComponent={PageError}>
        <Outlet />
      </CatchBoundary>
    </AppShell>
  );
}

export const Route = createFileRoute("/_app/dashboard")({
  component: DashboardLayout,
  errorComponent: PageError,
});
