import { createFileRoute } from "@tanstack/react-router";
import { Suspense } from "react";
import { PlatformAdminOnly } from "@/auth/components/platform-admin-only";
import { PlatformStatsPanel } from "@/features/platform-stats/components/platform-stats-panel";

// The rail lists Platform's pages, so the overview carries only the numbers, headed by
// the stats panel.
function PlatformPage() {
  return (
    <PlatformAdminOnly>
      <div>
        <Suspense fallback={null}>
          <PlatformStatsPanel />
        </Suspense>
      </div>
    </PlatformAdminOnly>
  );
}

export const Route = createFileRoute("/_app/dashboard/platform/")({
  component: PlatformPage,
});
