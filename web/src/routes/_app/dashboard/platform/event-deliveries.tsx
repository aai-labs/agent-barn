import { createFileRoute } from "@tanstack/react-router";
import { PlatformAdminOnly } from "@/auth/components/platform-admin-only";
import { EventDeliveryMonitorPage } from "@/features/event-deliveries/components/event-delivery-monitor-page";

function PlatformEventDeliveriesPage() {
  return (
    <PlatformAdminOnly>
      <EventDeliveryMonitorPage />
    </PlatformAdminOnly>
  );
}

export const Route = createFileRoute("/_app/dashboard/platform/event-deliveries")({
  component: PlatformEventDeliveriesPage,
});
