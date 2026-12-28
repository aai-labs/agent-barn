import { createFileRoute } from "@tanstack/react-router";
import { PlatformCreditHistory } from "@/features/billing/components/platform-credit-history";

function PlatformBillingPage() {
  return <PlatformCreditHistory />;
}

export const Route = createFileRoute("/_app/dashboard/platform/billing")({
  component: PlatformBillingPage,
});
