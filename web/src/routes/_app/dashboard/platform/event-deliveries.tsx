import { createFileRoute, stripSearchParams } from "@tanstack/react-router";
import { z } from "zod";

import { PlatformAdminOnly } from "@/auth/components/platform-admin-only";
import { EventDeliverySortDirectionSchema, EventDeliveryStatusSchema } from "@/features/event-deliveries/schemas";
import { oneOf, oneOfOr, text } from "@/shared/search";
import { EventDeliveryMonitorPage } from "@/features/event-deliveries/components/event-delivery-monitor-page";

function PlatformEventDeliveriesPage() {
  return (
    <PlatformAdminOnly>
      <EventDeliveryMonitorPage />
    </PlatformAdminOnly>
  );
}

export const Route = createFileRoute("/_app/dashboard/platform/event-deliveries")({
  validateSearch: z.object({
    q: text,
    status: oneOf(EventDeliveryStatusSchema.options),
    // `orgName` rides with `orgId` so the picker can name the Organization before its list loads.
    orgId: text,
    orgName: text,
    eventName: text,
    from: text,
    to: text,
    sort: oneOfOr(EventDeliverySortDirectionSchema.options, "NEWEST_FIRST"),
  }),
  search: { middlewares: [stripSearchParams({ sort: "NEWEST_FIRST" })] },
  component: PlatformEventDeliveriesPage,
});
