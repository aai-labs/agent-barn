import { createFileRoute, stripSearchParams } from "@tanstack/react-router";
import { z } from "zod";

import { PlatformAdminOnly } from "@/auth/components/platform-admin-only";
import { AgentPlatformSchema, MessageDirectionSchema } from "@/features/platform-stats/schemas";
import { oneOf, oneOfOr, text } from "@/shared/search";
import { PlatformStatsPanel } from "@/features/platform-stats/components/platform-stats-panel";

// The rail lists Platform's pages, so the overview carries only the numbers, headed by
// the stats panel.
function PlatformPage() {
  return (
    <PlatformAdminOnly>
      <div>
        <PlatformStatsPanel />
      </div>
    </PlatformAdminOnly>
  );
}

export const Route = createFileRoute("/_app/dashboard/platform/")({
  // The stats panel's window and filters. The panel writes the window it shows into the
  // address, so a copied link reproduces it.
  validateSearch: z.object({
    from: text,
    to: text,
    org: text,
    app: oneOf(AgentPlatformSchema.options),
    direction: oneOfOr(MessageDirectionSchema.options, "all"),
  }),
  search: { middlewares: [stripSearchParams({ direction: "all" })] },
  component: PlatformPage,
});
