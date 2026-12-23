import { createFileRoute } from "@tanstack/react-router";
import { PlatformAdminOnly } from "@/auth/components/platform-admin-only";
import { PlatformTemplatesPage } from "@/features/templates/components/platform-templates-page";

function PlatformTemplatesRoute() {
  return (
    <PlatformAdminOnly>
      <PlatformTemplatesPage />
    </PlatformAdminOnly>
  );
}

export const Route = createFileRoute("/_app/dashboard/platform/templates/")({
  component: PlatformTemplatesRoute,
});
