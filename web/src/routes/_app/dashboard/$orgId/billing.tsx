import { createFileRoute } from "@tanstack/react-router";
import { z } from "zod";
import { text } from "@/shared/search";

import { BillingPage } from "@/features/billing/components/billing-page";

function OrganizationBillingPage() {
  return <BillingPage />;
}

export const Route = createFileRoute("/_app/dashboard/$orgId/billing")({
  // How a payment or a subscription checkout went, on the way back from the payment provider.
  validateSearch: z.object({ checkout: text, subscription: text }),
  component: OrganizationBillingPage,
  head: () => ({ meta: [{ title: "Billing | Agent Barn" }] }),
});
