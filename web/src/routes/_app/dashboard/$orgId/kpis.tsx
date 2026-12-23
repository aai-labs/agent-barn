import { createFileRoute } from "@tanstack/react-router";
import { z } from "zod";

import { text } from "@/shared/search";

import { KpisPage } from "@/features/business-value/components/kpis-page";

function OrganizationKpisPage() {
  return <KpisPage />;
}

export const Route = createFileRoute("/_app/dashboard/$orgId/kpis")({
  validateSearch: z.object({ from: text, to: text }),
  component: OrganizationKpisPage,
  head: () => ({ meta: [{ title: "KPIs | Agent Barn" }] }),
});
