import { createFileRoute } from "@tanstack/react-router";
import { PlatformAdminOnly } from "@/auth/components/platform-admin-only";
import { PlatformCreditHistory } from "@/features/billing/components/platform-credit-history";

function PlatformBillingPage() {
  return (
    <PlatformAdminOnly>
      <PlatformCreditHistory />
    </PlatformAdminOnly>
  );
}

export const Route = createFileRoute("/_app/dashboard/platform/billing")({
  component: PlatformBillingPage,
});
