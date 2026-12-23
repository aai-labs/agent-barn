import { createFileRoute } from "@tanstack/react-router";
import { PlatformAdminOnly } from "@/auth/components/platform-admin-only";
import { OrganizationsGrid } from "@/features/organizations/components/organizations-grid";

function PlatformOrganizationsPage() {
  return (
    <PlatformAdminOnly>
      <OrganizationsGrid />
    </PlatformAdminOnly>
  );
}

export const Route = createFileRoute("/_app/dashboard/platform/organizations/")({
  component: PlatformOrganizationsPage,
});
