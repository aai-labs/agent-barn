import { createFileRoute } from "@tanstack/react-router";

import { PlatformAdminOnly } from "@/auth/components/platform-admin-only";
import { PlatformSettings } from "@/features/platform-settings/components/platform-settings";

function PlatformSettingsRoute() {
  return (
    <PlatformAdminOnly>
      <PlatformSettings />
    </PlatformAdminOnly>
  );
}

export const Route = createFileRoute("/_app/dashboard/platform/settings")({
  component: PlatformSettingsRoute,
  head: () => ({ meta: [{ title: "Platform Settings | Agent Barn" }] }),
});
