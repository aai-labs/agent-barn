import { createFileRoute } from "@tanstack/react-router";
import { z } from "zod";

import { text } from "@/shared/search";

import { KpisPage } from "@/features/business-value/components/kpis-page";
import { requireOrganizationManager } from "@/features/organizations/access";

function OrganizationKpisPage() {
  return <KpisPage />;
}

export const Route = createFileRoute("/_app/dashboard/$orgId/kpis")({
  validateSearch: z.object({ from: text, to: text }),
  beforeLoad: requireOrganizationManager,
  component: OrganizationKpisPage,
  head: () => ({ meta: [{ title: "KPIs | Agent Barn" }] }),
});
