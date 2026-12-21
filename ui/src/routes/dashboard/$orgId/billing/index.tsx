import { createFileRoute } from "@tanstack/react-router";
import { Suspense } from "react";

import { BillingPage } from "@/features/billing/components/billing-page";

function OrganizationBillingPage() {
  // The page reads ?checkout= to say how a payment went.
  return (
    <Suspense>
      <BillingPage />
    </Suspense>
  );
}

export const Route = createFileRoute("/dashboard/$orgId/billing/")({
  component: OrganizationBillingPage,
  head: () => ({ meta: [{ title: "Billing | Agent Barn" }] }),
});
