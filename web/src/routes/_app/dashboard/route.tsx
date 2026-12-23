import { createFileRoute, Outlet } from "@tanstack/react-router";

import { RouteErrorState } from "@/components/route-error-state";
import { AppShell } from "@/features/navigation/components/app-shell";

function DashboardLayout() {
  return (
    <AppShell>
      <Outlet />
    </AppShell>
  );
}

export const Route = createFileRoute("/_app/dashboard")({
  component: DashboardLayout,
  errorComponent: ({ error, reset }) => (
    <RouteErrorState
      error={error instanceof Error ? error : new Error(String(error))}
      reset={reset}
      title="We couldn't load this dashboard page"
      description="A page-level request failed before the dashboard content could load."
      className="min-h-[calc(100svh-4rem)]"
    />
  ),
});
